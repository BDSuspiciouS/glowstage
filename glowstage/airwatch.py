"""One light that takes a soft color while the air outside is poor (Setup → Automatic: "Show poor air outside on a light").

For someone with a sensitive chest, or who decides whether to open a window or go for a run: a glance at the light
tells you. Off until you switch it on and pick a light.

  - The air comes from Open-Meteo's air quality service (https://open-meteo.com, free, no key), asked for the same
    place as the "Weather outside" look and the rain watch (weather.py): the middle of your country from Windows'
    region, or the town you picked there. Only that place's two coordinates, rounded to 2 decimals (about a
    kilometer), are sent: nothing else about you. Glowstage is offline unless you ask for something, so this is
    opt-in: it asks only while the switch is on and a light is chosen, and never otherwise.
  - How often: when it starts, then every 30 minutes (the air changes slowly), on a thread of its own with a short
    timeout. A request that fails keeps the last answer for up to an hour; after that the light goes back to its
    own look and the setting says "Can't tell right now". After a failure the next try waits longer (30, 60 minutes,
    at most 2 hours) so a network that is down isn't hammered, and the first good answer brings back the 30 minutes.
    An answer that is no number, or an absurd one, counts as a failure: the light is never changed on a guess.
  - The number is the European air quality index (AQI). Bands: below 20 good, 20 to 40 fair, 40 to 60 moderate,
    60 to 80 poor, 80 to 100 very poor, above 100 extremely poor. You choose from which band the light speaks:
    moderate, poor (the usual) or very poor. Below that band the light is left alone: this never lights up
    to say that all is well.
  - The color is steady (no pulse, nothing flashes) and soft, never above 30% of the light and never above the
    light's own brightness (signals.py "air_*"): a soft amber for moderate, orange for poor, red for very poor and
    a deep magenta for extremely poor. With "Color-blind friendly signals" on, only the red changes (to the vermillion
    busy uses): amber, orange and magenta are fine for every kind of color blindness. When the air gets worse or better but
    stays above the chosen band, the light moves to the color of the new band.
  - "Why did my lights change?" gets two entries, marked as signals with no Undo step: "Poor air outside: showing it
    on <light>" when the light takes the color and "The air outside is better" when it drops below the band (not
    one for every change of band, and none when no light could show it).

The rules of a light that is held are those of rainwatch.py (and netwatch.py and micmute.py before it): the light's
worker is handed a plain color and, afterwards, the light's real state again (nothing is saved: the look simply
continues); while the light is ours, manager.stream_targets skips it and the night limit applies to it (the
manager asks effective()); a light that is off stays off, one that is off line waits, a light you leave alone
is not used; a change made to the light meanwhile is its real state and shows at once (the color lets go and
doesn't come back until the air has been better and is poor again); only the start of the light show is taken
back over. Quiet hours do not hold it back: this is a steady color on a light that is already on.

Five overlays can want one light: the muted microphone (micmute.py), "I'm busy" (busy.py), no internet
(netwatch.py), rain on the way (rainwatch.py) and this. The order is mute, then busy, then no internet, then rain, then
this: the one in front keeps the light and the others wait behind it without sending anything. This one stays
"painted" while covered, so when the one in front lets go, the light goes to the air color (the manager's
effective() chain asks micmute, then busy, then netwatch, then rainwatch, then this), never to its own look in between.

It can't get stuck: switching the setting off, choosing another light, the app stopping, an answer that
turns good or is no longer known all give the light back at once (switching and choosing don't wait).
"""

from __future__ import annotations

import logging
import math
import threading
import time

from . import signals
from .colors import RGB, rgb_to_hex
from .netwatch import DIM, DIM_LEAST, clean_light

log = logging.getLogger(__name__)

AIR = "https://air-quality-api.open-meteo.com/v1/air-quality"
EVERY = 30 * 60         # seconds between two questions, at the most
STALE = 60 * 60         # seconds an answer is still trusted when the next ones fail
BACKOFF_MAX = 2 * 60 * 60   # the longest wait after failures
TICK = 5.0              # seconds between two looks at what is known (no question is asked for that)
MAX_AQI = 500.0         # (anything above is no measurement)

# The bands of the European AQI: (name as the window says it, first value of the band). Index 0 is good.
BANDS = (("good", 0.0), ("fair", 20.0), ("moderate", 40.0), ("poor", 60.0), ("very poor", 80.0), ("extremely poor", 100.0))   # (above 100)
FROM = {"moderate": 2, "poor": 3, "very_poor": 4}      # the setting -> the first band that shows
SIGNAL = {2: "air_moderate", 3: "air_poor", 4: "air_very_poor", 5: "air_extreme"}   # band -> signals.py name
COLOR_WORD = {2: "amber", 3: "orange", 4: "red", 5: "magenta"}


def retry_after(failures: int) -> float:
    """Seconds to wait after this many failed questions in a row: 30 minutes, then 60, at most 2 hours."""
    return EVERY if failures <= 1 else min(EVERY * 2 ** (failures - 1), BACKOFF_MAX)


def clean_from(value) -> str:
    """"moderate", "poor" or "very_poor" (anything else is the usual: poor)."""
    return value if isinstance(value, str) and value in FROM else "poor"


def url(lat: float, lon: float) -> str:
    """The question: the air quality index now. Only the rounded place is sent."""
    return f"{AIR}?latitude={lat:.2f}&longitude={lon:.2f}&current=european_aqi"


def parse(answer) -> float | None:
    """The index Open-Meteo's answer says, or None when it isn't an answer we can use (no number, not finite,
    below 0 or above any real measurement)."""
    if not isinstance(answer, dict):
        return None
    cur = answer.get("current")
    value = cur.get("european_aqi") if isinstance(cur, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value) if 0 <= value <= MAX_AQI else None


def band(aqi: float) -> int:
    """0 good, 1 fair, 2 moderate, 3 poor, 4 very poor, 5 extremely poor."""
    if aqi > 100:
        return 5
    out = 0
    for i, (_, first) in enumerate(BANDS[:5]):
        if aqi >= first:
            out = i
    return out


def band_name(aqi: float) -> str:
    return BANDS[band(aqi)][0]


def shown_band(aqi: float, threshold: int) -> int:
    """The band the light shows for this index, or 0 when the air is below the chosen band."""
    b = band(aqi)
    return b if b >= threshold else 0


class AirWatch:
    def __init__(self, manager, fetch=None, place=None, clock=None, threaded: bool = True):
        self.m = manager
        self._fetch = fetch                    # url -> dict; injectable, so tests never touch the network
        self._place = place                    # () -> (latitude, longitude); weather.py's by default
        self._clock = clock or time.monotonic  # pacing
        self._threaded = threaded
        self._state = "off"                    # off | checking | clear | show | unknown
        self.painted: str | None = None        # the light that shows it now (its id)
        self.asked = 0                         # questions started (for the tests)
        self._seen = None                      # the state that light had when we took it
        self._shown = 0                        # the band the light shows now (0: none)
        self._sent: RGB | None = None          # the color it was sent (the color-blind setting can change it)
        self._aqi: float | None = None         # the last answer ...
        self._got: float = 0.0                 # ... when it arrived (clock)
        self._for: tuple[float, float] | None = None   # the place the answer is about
        self._next: float = 0.0                # the earliest time of the next question
        self._fails = 0                        # questions failed in a row
        self._yielded = False                  # the light was changed meanwhile: not taken back until the air is better ...
        self._yielded_on = ""                  # ... that light (choosing another one gives the air a light you haven't touched)
        self._said = False                     # "Poor air outside" is in the log
        self._told: list[str] = []             # the light "Why did my lights change?" was told shows it
        self._thread: threading.Thread | None = None
        self._guard = threading.Lock()
        self._lock = threading.RLock()
        self._stop = threading.Event()

    # ---- the settings ---------------------------------------------------------------------

    @property
    def state(self) -> str:
        return self._state

    @state.setter
    def state(self, value: str) -> None:
        before, self._state = self._state, value
        if before != value:
            signals.announce(self.m)

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def enabled(self) -> bool:
        return bool(self.settings.get("air_watch"))

    def light_id(self) -> str:
        light = clean_light(self.settings.get("air_watch_light"))
        return light if light in self.m.devices else ""

    def threshold(self) -> int:
        return FROM[clean_from(self.settings.get("air_watch_from"))]

    def wanted(self) -> bool:
        return self.enabled() and bool(self.light_id())

    def color(self, which: int | None = None) -> RGB:
        return signals.rgb(SIGNAL[which or self._shown or self.threshold()], self.m)

    def place(self) -> tuple[float, float]:
        if self._place is not None:
            return self._place()
        _, lat, lon, _ = self.m.engine.weather.place()
        return lat, lon

    def _ask(self, link: str) -> dict:
        return self._fetch(link) if self._fetch is not None else self.m.engine.weather.fetch(link)

    # ---- the thread -----------------------------------------------------------------------

    def start(self) -> None:
        self.sync()

    def sync(self) -> None:
        """Start the watcher when it's wanted. Cheap: called whenever the lights or the settings change."""
        if self._stop.is_set() or not self._threaded or not self.wanted():
            return
        with self._guard:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="airwatch", daemon=True)
                self._thread.start()

    def changed(self) -> None:
        """A setting changed: start or stop watching, and move the light now (no question to Open-Meteo)."""
        self.sync()
        with self._lock:
            if self._stop.is_set():
                return
            if not self.wanted():
                self._reset()
            else:
                if self.state == "off":
                    self.state = "checking"
                self._look(self._clock())

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._reset()

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._guard:
                if not self.wanted():
                    self._thread = None
                    break
            try:
                self.poll()
            except Exception:
                log.exception("air display: a look failed")
            self._stop.wait(TICK)
        with self._lock:
            if not self.wanted():
                self._reset()

    # ---- the look -------------------------------------------------------------------------

    def poll(self, now: float | None = None) -> str:
        """Ask Open-Meteo when it is time (never when off or without a light); show what is known. Returns the state."""
        with self._lock:
            if self._stop.is_set() or not self.wanted():
                self._reset()
                return self.state
            now = self._clock() if now is None else now
            try:
                here = self.place()
            except Exception:
                here = None
            if here is not None and self._for != here:          # (another place: the old answer isn't its air)
                self._aqi, self._for, self._next, self._fails = None, here, 0.0, 0
            due = here is not None and now >= self._next
            if due:
                self._next = now + EVERY           # (a question in flight is not asked twice)
                self.asked += 1
        if due:
            try:
                got = parse(self._ask(url(*here)))
                if got is None:
                    raise ValueError("no usable air quality in the answer")
                error = None
            except Exception as e:                  # (no network, no answer, nonsense: keep the last answer)
                got, error = None, e
            with self._lock:
                if self._stop.is_set() or not self.wanted() or self._for != here:
                    return self.state
                if got is not None:
                    self._aqi, self._got, self._fails = got, now, 0
                    self._next = now + EVERY
                else:
                    self._fails += 1
                    self._next = now + retry_after(self._fails)
                    log.info("No air quality: %s", error)
        with self._lock:
            if self._stop.is_set() or not self.wanted():
                self._reset()
                return self.state
            self._look(now)
            return self.state

    def _look(self, now: float) -> None:
        """What the last answer says now, and the light to match."""
        aqi = self._aqi
        if aqi is None or now - self._got > STALE:
            if aqi is not None:
                self._aqi = None                    # (too old to trust: let go, and say so)
            state = "unknown" if (self._fails or aqi is not None) else "checking"
        else:
            state = "show" if band(aqi) >= self.threshold() else "clear"
        if state == "clear" and self.state == "show" and self._told:
            self.m.note("The air outside is better", "Air watch", self._told, "signal")
            log.info("The air outside is better")
            self._told = []
        if state in ("clear", "unknown", "checking"):
            self._said = False
        if state == "clear":
            self._yielded = False                   # (the next poor air is shown again)
        if state in ("unknown", "checking", "off"):
            self._told = []
        self.state = state
        self._settle()

    def _reset(self) -> None:
        self._give_back()
        self.state, self._said, self._yielded, self._told = "off", False, False, []
        self._aqi, self._for, self._next, self._fails = None, None, 0.0, 0      # (nothing is kept while it is off)

    def _band_now(self) -> int:
        return shown_band(self._aqi, self.threshold()) if self._aqi is not None else 0

    def _settle(self) -> None:
        """Make the light match what is known: the color of the band while the air is at or above the chosen band, its own look otherwise."""
        if self._yielded and self._yielded_on != self.light_id():
            self._yielded = False                   # (another light was chosen: that one hasn't been changed by you)
        want = self._band_now() if self.state == "show" else 0
        target = self.light_id() if want and not self._yielded and self.wanted() else ""
        if self.painted and self.painted != target:
            self._give_back()
        if not target:
            return
        m = self.m
        if self.painted == target:
            st = m.states.get(target)
            if st is not self._seen:
                if st is not None and st.on and st.mode == "effect" and st.effect == "music_show":
                    self._seen = st                 # (the light show started: the color stays on top)
                    self._show(target, want)
                else:
                    self.painted, self._yielded, self._yielded_on, self._shown, self._sent = None, True, target, 0, None     # (changed meanwhile: that is what shows)
            elif want != self._shown or self.color(want) != self._sent:
                self._show(target, want)            # (the air got worse or better and is still above the band, or the color-blind setting changed: the new color)
            return
        if self._takeable(target):
            if self._show(target, want):
                self.painted = target
                self._seen = m.states.get(target)
                dev = m.devices.get(target)
                name = getattr(dev, "name", target)
                log.info("Poor air outside: showing it on %s", name)
                self._told = [target]
                m.note(f"Poor air outside: showing it on {name}", "Air watch", [target], "signal")
                self._said = True
                return
            self._shown, self._sent = 0, None
        if not self._said:
            log.info("Poor air outside (no light can show it right now)")
            self._said = True

    def _show(self, target: str, want: int) -> bool:
        self._shown, self._sent = want, self.color(want)
        return self._send(target, self._sent)

    def _takeable(self, dev_id: str) -> bool:
        """May this light take the color now: there, on and left to us. (When the mute, busy, no internet or rain has it,
        this takes it all the same and waits behind: sending nothing, but ready the moment the one in front lets go.)"""
        m = self.m
        dev, st = m.devices.get(dev_id), m.states.get(dev_id)
        if dev is None or st is None or not dev.online or not st.on:
            return False
        return dev_id not in m.left_alone_ids() and dev_id not in m._identifying

    def _covered(self, dev_id: str) -> bool:
        """Does something in front of this overlay hold the light (the mute, busy, no internet or rain)?"""
        m = self.m
        net, busy, rain = getattr(m, "netwatch", None), getattr(m, "busy", None), getattr(m, "rainwatch", None)
        return (dev_id == m.micmute.painted or (busy is not None and dev_id == busy.painted)
                or (net is not None and dev_id == net.painted) or (rain is not None and dev_id == rain.painted))

    def _give_back(self) -> None:
        dev_id, self.painted, self._seen, self._shown, self._sent = self.painted, None, None, 0, None
        if dev_id:
            self._send(dev_id, None)

    # ---- showing it -----------------------------------------------------------------------

    def _send(self, dev_id: str, color: RGB | None) -> bool:
        """The color on the light (a plain, soft one), or with None its real state again."""
        m = self.m
        with m.lock:
            worker, st = m.workers.get(dev_id), m.states.get(dev_id)
            if worker is None or st is None:
                return False
            if self._covered(dev_id):
                return True                         # (the one in front has the light: it keeps it, and gives back what's right itself)
            if dev_id not in getattr(m, "_white", {}):      # (its Balance window is open: the color comes when it closes)
                low = getattr(m, "battery", None)       # (the light also shows the low battery: it goes to the amber, not to its own look)
                back = (low.held(dev_id, st) if low is not None else None) or st
                worker.submit(back if color is None else self._tint(st, color), instant=True)
        return True

    def _tint(self, st, color: RGB):
        """The state the light shows while it shows this: a plain, soft color of its own."""
        return st.patched({"on": True, "mode": "color", "color": rgb_to_hex(color), "pulse": 0,
                           "brightness": max(DIM_LEAST, min(st.brightness, DIM))})

    def held(self, dev_id: str, st):
        """The air's state when this light is the light that shows it and nothing has changed it, else None.
        (rainwatch.py, netwatch.py and micmute.py ask: when they let go of a shared light it goes to this, not to its own look.)"""
        if st is not None and dev_id == self.painted and st is self._seen:
            return self._tint(st, self.color())
        return None

    def effective(self, dev_id: str, st):
        """What this light shows now: the air's color while it is the light that shows it, else what the next holder of
        a light makes of it (battery.py). The key overlays send a light "its state again" when their keys change, and the
        night limit sends it again under a new ceiling: for this light that has to be the air's color."""
        if not self._covered(dev_id):
            tint = self.held(dev_id, st)
            if tint is not None:
                return tint
        low = getattr(self.m, "battery", None)             # (the next in line: battery.py, which asks attention next)
        if low is not None:
            return low.effective(dev_id, st)
        attention = getattr(self.m, "attention", None)
        return attention.effective(dev_id, st) if attention is not None else st

    def repaint(self, dev_id: str) -> None:
        """The light that shows it came back (it was off line) and got its state: the color again, over it.
        Takes no lock of ours: the manager calls it with its own lock held."""
        if dev_id == self.painted:
            self._send(dev_id, self.color())

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        with self._lock:
            state = self.state if self.wanted() else "off"
            text = ""
            if state == "unknown":
                text = "Can't tell right now"
            elif state in ("clear", "show") and self._aqi is not None:
                text = f"Air is {band_name(self._aqi)} (AQI {round(self._aqi)})"
                if state == "show" and self.painted:
                    dev = self.m.devices.get(self.painted)
                    text += f": {getattr(dev, 'name', self.painted)} is {COLOR_WORD.get(self._shown or band(self._aqi), 'lit')}"
            return {"on": self.enabled(), "light": self.light_id(), "from": clean_from(self.settings.get("air_watch_from")),
                    "state": state, "text": text, "shown": bool(self.painted)}

    def summary(self) -> str:
        if not self.enabled():
            return "off"
        if not self.light_id():
            return "on (no light chosen)"
        return f"on (light {self.light_id()}; {self.state}" + ("; shown" if self.painted else "") + ")"
