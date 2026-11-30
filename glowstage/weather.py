"""The weather outside, for the "Weather outside" look: only while a light shows it.

The weather comes from Open-Meteo (https://open-meteo.com, free, no key). Glowstage is offline
unless you ask for something, so this is opt-in by choosing the look, and it sends nothing but a
place's two coordinates (rounded to 2 decimals, about a kilometre): never anything else about you.

Where: the middle of the country from Windows' region setting (sun.py works that out), or a
town you type in the look's options: it is looked up once with Open-Meteo's geocoding, you pick
one of the matches, and the chosen place (name, latitude, longitude) is saved.

How often: when the look starts (if the last answer is over 15 minutes old), then at most once
every 15 minutes while some light shows it, and never otherwise. The answer is fetched on a thread
of its own with a short timeout; the render loop only ever reads what is there. No answer: the
last weather stays for up to 3 hours, after that the look is a calm soft warm white and says so.
"""

from __future__ import annotations

import http.client
import json
import logging
import math
import re
import threading
import time
import urllib.parse
import urllib.request

from .sun import SUN

log = logging.getLogger(__name__)

FORECAST = "https://api.open-meteo.com/v1/forecast"
GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
FIELDS = "weather_code,temperature_2m,is_day,cloud_cover,precipitation,wind_speed_10m"
RAIN_STEPS = 8          # 15-minute steps of the rain forecast to ask for (two hours: rainwatch.py only needs the next half hour)
EVERY = 15 * 60        # seconds between two questions, at the most
STALE = 3 * 3600        # seconds after which an old answer is no longer shown
TIMEOUT = 6             # seconds to wait for Open-Meteo
DEADLINE = 20           # seconds for a whole answer, however slowly it trickles in
MAX_BYTES = 200_000     # a longer answer isn't one of ours
MATCHES = 5

KINDS = ("sunny", "clouds", "overcast", "rain", "snow", "storm", "fog")

# WMO weather codes (https://open-meteo.com/en/docs): the kind of look, and the words for it.
WMO = {
    0: ("sunny", "Clear sky"), 1: ("sunny", "Mostly clear"), 2: ("clouds", "Partly cloudy"), 3: ("overcast", "Overcast"),
    45: ("fog", "Fog"), 48: ("fog", "Freezing fog"),
    51: ("rain", "Light drizzle"), 53: ("rain", "Drizzle"), 55: ("rain", "Heavy drizzle"),
    56: ("rain", "Freezing drizzle"), 57: ("rain", "Freezing drizzle"),
    61: ("rain", "Light rain"), 63: ("rain", "Rain"), 65: ("rain", "Heavy rain"),
    66: ("rain", "Freezing rain"), 67: ("rain", "Freezing rain"),
    71: ("snow", "Light snow"), 73: ("snow", "Snow"), 75: ("snow", "Heavy snow"), 77: ("snow", "Snow grains"),
    80: ("rain", "Light showers"), 81: ("rain", "Showers"), 82: ("rain", "Heavy showers"),
    85: ("snow", "Snow showers"), 86: ("snow", "Heavy snow showers"),
    95: ("storm", "Thunderstorm"), 96: ("storm", "Thunderstorm with hail"), 99: ("storm", "Thunderstorm with hail"),
}


def classify(code, cloud=None) -> tuple[str, str]:
    """(kind, words) for a WMO weather code. A code we don't know is told by the cloud cover instead."""
    try:
        got = WMO.get(int(code))
    except (TypeError, ValueError, OverflowError):      # (NaN and infinity are no code)
        got = None
    if got:
        return got
    try:
        c = float(cloud)
    except (TypeError, ValueError):
        return "overcast", "Cloudy"
    return ("sunny", "Clear sky") if c < 25 else ("clouds", "Partly cloudy") if c < 70 else ("overcast", "Overcast")


def parse(answer) -> dict | None:
    """What Open-Meteo's forecast answer says now: {kind, words, temp, day, cloud, rain, wind}, or None
    when it isn't an answer we can use. Numbers out of any sane range are dropped, not trusted."""
    cur = answer.get("current") if isinstance(answer, dict) else None
    if not isinstance(cur, dict):
        return None

    def num(key, lo, hi):
        v = cur.get(key)
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi else None

    code = cur.get("weather_code")
    if not isinstance(code, (int, float)) or isinstance(code, bool) or not math.isfinite(code):
        return None
    cloud = num("cloud_cover", 0, 100)
    kind, text = classify(code, cloud)
    day = cur.get("is_day")
    return {"kind": kind, "words": text, "temp": num("temperature_2m", -90, 70),
            "day": bool(day) if day is not None else True, "cloud": cloud,
            "rain": num("precipitation", 0, 1000), "wind": num("wind_speed_10m", 0, 500)}


def words(w: dict | None) -> str:
    """"Light rain, 7 °C" (what the look's options show), or "" when there is no weather."""
    if not w:
        return ""
    return f"{w['words']}, {round(w['temp'])} °C" if w.get("temp") is not None else w["words"]


def _line(text, limit: int) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(text or ""))).strip()[:limit].strip()


def clean_query(text) -> str:
    """The town as typed, tidied: one line, single spaces, 60 characters at most ("" when it is too short)."""
    q = _line(text, 60)
    return q if len(q) >= 2 else ""


def clean_place(value) -> dict:
    """A place as saved: {name, lat, lon} with the coordinates at 2 decimals, or {} (the middle of your country)."""
    if not isinstance(value, dict):
        return {}
    name = _line(value.get("name"), 80)
    try:
        lat, lon = float(value.get("lat")), float(value.get("lon"))
    except (TypeError, ValueError):
        return {}
    if not name or not (-90 <= lat <= 90 and -180 <= lon <= 180):     # (NaN fails both)
        return {}
    return {"name": name, "lat": round(lat, 2), "lon": round(lon, 2)}


def matches(answer) -> list[dict]:
    """The towns in a geocoding answer, to pick from: {label, name, region, country, lat, lon}. Entries without
    a name or usable coordinates are left out, the same town twice shows once, and there are at most 5."""
    out, seen = [], set()
    for r in (answer.get("results") if isinstance(answer, dict) else None) or []:
        if not isinstance(r, dict):
            continue
        place = clean_place({"name": r.get("name"), "lat": r.get("latitude"), "lon": r.get("longitude")})
        if not place:
            continue
        region, country = _line(r.get("admin1"), 60), _line(r.get("country"), 60)
        key = (place["name"].lower(), region.lower(), country.lower())
        if key in seen:
            continue
        seen.add(key)
        label = ", ".join(p for p in (place["name"], region if region.lower() != place["name"].lower() else "", country) if p)
        out.append({**place, "region": region, "country": country, "label": label})
        if len(out) == MATCHES:
            break
    return out


def fetch_json(url: str) -> dict:
    """One small GET and its JSON. Raises on any trouble; the callers keep going without it."""
    req = urllib.request.Request(url, headers={"User-Agent": "Glowstage", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        body, end = b"", time.monotonic() + DEADLINE
        while len(body) < MAX_BYTES:        # (a little at a time: an answer that trickles in must not hold the thread for ever)
            chunk = resp.read1(min(8192, MAX_BYTES - len(body)))
            if not chunk:
                break
            body += chunk
            if time.monotonic() > end:
                raise TimeoutError("Open-Meteo answered too slowly")
        return json.loads(body.decode("utf-8"))


def search(text, fetch=fetch_json) -> list[dict]:
    """Look a town up with Open-Meteo's geocoding (the name typed is all that is sent). [] when nothing matches."""
    q = clean_query(text)
    if not q:
        raise ValueError("Type the name of a town")
    url = f"{GEOCODING}?{urllib.parse.urlencode({'name': q, 'count': MATCHES, 'language': 'en'})}"
    try:
        return matches(fetch(url))
    except (OSError, ValueError, http.client.HTTPException) as e:      # (an answer cut off half way is an HTTPException)
        log.info("Town search failed: %s", e)
        raise ValueError("Couldn't reach Open-Meteo. Check your connection and try again") from e


class Weather:
    def __init__(self, settings, fetch=fetch_json, region=None):
        self._settings = settings                  # () -> the settings dict (weather_place is in it)
        self._fetch = fetch                        # url -> dict; injectable, so tests never touch the network
        self._region = region or SUN.place         # () -> (name, lat, lon): the middle of your country
        self._lock = threading.Lock()
        self._data: dict | None = None
        self._at = 0.0                             # when _data arrived
        self._tried: float | None = None           # when the last question was started
        self._for: tuple[float, float] | None = None   # the place _data and _tried are about
        self._thread: threading.Thread | None = None
        self.asked = 0                             # questions started (for the tests)

    def place(self) -> tuple[str, float, float, bool]:
        """(name, latitude, longitude, chosen by you)."""
        p = clean_place((self._settings() or {}).get("weather_place"))
        if p:
            return p["name"], p["lat"], p["lon"], True
        name, lat, lon = self._region()
        return name, round(lat, 2), round(lon, 2), False

    def url(self, lat: float, lon: float) -> str:
        return f"{FORECAST}?latitude={lat:.2f}&longitude={lon:.2f}&current={FIELDS}"

    def rain_url(self, lat: float, lon: float) -> str:
        """The question for "Show when rain is on the way" (rainwatch.py): the rain now and in 15-minute steps,
        with times as plain seconds so no time zone has to be guessed. Only the rounded place is sent."""
        return (f"{FORECAST}?latitude={lat:.2f}&longitude={lon:.2f}&current=precipitation"
                f"&minutely_15=precipitation&forecast_minutely_15={RAIN_STEPS}&timeformat=unixtime&timezone=auto")

    def fetch(self, url: str) -> dict:
        """One question through the same fetch function the look uses (so one place to stub, and one timeout)."""
        return self._fetch(url)

    def request(self, now: float):
        """The weather to show (dict from parse(), or None: "unknown"). Called by the engine each frame
        while a light shows the look, which is the only thing that ever makes it ask Open-Meteo, and
        then at most once every 15 minutes (and at once when the place changes)."""
        _, lat, lon, _ = self.place()
        with self._lock:
            if self._for != (lat, lon):
                self._data, self._tried, self._for = None, None, (lat, lon)    # (another place: the old weather isn't its weather)
            running = self._thread is not None and self._thread.is_alive()
            if not running and (self._tried is None or now - self._tried >= EVERY):
                self._tried = now
                self.asked += 1
                self._thread = threading.Thread(target=self._ask, args=(now, lat, lon), name="weather", daemon=True)
                self._thread.start()
            return self._data if self._data is not None and now - self._at <= STALE else None

    def _ask(self, now: float, lat: float, lon: float) -> None:
        try:
            got = parse(self._fetch(self.url(lat, lon)))
        except Exception as e:      # (no network, no answer, nonsense: keep the last weather)
            log.info("No weather: %s", e)
            return
        with self._lock:
            if got and self._for == (lat, lon):
                self._data, self._at = got, now

    def wait(self, timeout: float = 5.0) -> None:
        """Until the question in flight has been answered (for the tests)."""
        t = self._thread
        if t is not None:
            t.join(timeout)

    def describe(self, now: float | None = None) -> dict:
        """What the look's options show: where, whether you chose it, and the weather now in words."""
        name, lat, lon, chosen = self.place()
        now = time.monotonic() if now is None else now
        with self._lock:
            w = self._data if self._for == (lat, lon) and now - self._at <= STALE else None
        return {"place": name, "chosen": chosen, "text": words(w), "kind": w["kind"] if w else ""}
