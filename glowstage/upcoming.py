"""Coming up (Home): what will still change the lights in the next 24 hours, in one list, soonest first.
Glowstage has a lot that changes the lights at a set time (schedules, the night limit, a timer you
started), each set in a different place, and nothing said in one place what is planned. This is that
place: a card on Home shows the first few, each with a link to its setting.

An item is {"at": "2026-12-01T22:30:00" (local time), "when": "Today 22:30" or "Tomorrow 07:00",
"what": "Lights off", "source": "Schedule: 23:00", "kind": "schedule", "ref": where the window jumps to
(the same keys as What's switched on, overview.py), "canSkip": True}. A schedule's item also has "index"
and "entry" (what skip_next_schedule and unskip_schedule want) and, when its next time is skipped,
"skipped": True: it is listed once, as skipped, so the window can say so and offer to take it back.

What is in it, and how each knows its next moment (nothing is worked out twice: the parts' own functions
are asked):
- Schedules (manager.schedule_moments): sun times, a daily leeway's minute for that day, wake-ups (listed
  at their start, "ready at" their time), skipped ones. Switched-off entries, entries for a date that has
  run, and every schedule while Someone's home is on (they don't run then, manager.run_schedules) are left out.
  The wake-up light is a schedule action, so it is here too.
- The night limit and quiet hours: the moment they start and the moment they end (night.next_end). A night
  you said "Not tonight" to has no start, and no end for the night that is lifted.
- OK to wake: the lamp turning amber at bedtime and turning green (or blue) at the wake time.
- The sleep timer, the focus timer (the phase that is running ends) and the countdowns that run.
- Someone's home: its plan's evening, the lights coming on and going off.
- The new year countdown, on 31 December only, before 23:59:50.
Left out on purpose: what happens often or isn't about the lights (break reminders, pulses, signals).

It only reads, and it is asked when Home is shown and once a minute, so it stays cheap: each part looks at
most a day ahead (a schedule for one date looks further only until it finds its day). `now` is the
PC's local clock as a plain datetime, handed in, so a test never depends on the real time. A part that
can't be worked out (a hand-edited file) is left out, not the whole list."""
from __future__ import annotations

import datetime
import logging

from . import night, oktowake, schedule_dates, signals
from .newyear import COUNT as _NEWYEAR_COUNT, next_eve

log = logging.getLogger(__name__)

HOURS = 24


def _clock(text: str) -> datetime.timedelta:
    h, m = text.split(":")
    return datetime.timedelta(hours=int(h), minutes=int(m))


def _when(at: datetime.datetime, now: datetime.datetime) -> str:
    return ("Today " if at.date() == now.date() else "Tomorrow ") + f"{at:%H:%M}"


def _item(at: datetime.datetime, now: datetime.datetime, what: str, source: str, kind: str, ref: str, can_skip: bool = False) -> dict:
    return {"at": at.isoformat(timespec="seconds"), "when": _when(at, now), "what": what, "source": source,
            "kind": kind, "ref": ref, "canSkip": can_skip}


def _lights_words(manager, lights: str) -> str:
    """Which lights a schedule's on or off means, in words ("Lights", "PC lights", "Desk strip")."""
    if lights == "pc":
        return "PC lights"
    if lights == "room":
        return "Room lights"
    if lights.startswith("group:"):
        return f"{lights[6:]} lights"
    if lights.startswith("light:"):
        dev = manager.devices.get(lights[6:])
        return str(dev.name) if dev is not None else "A light"
    return "Lights"


def _schedule_what(manager, s: dict, at: datetime.datetime) -> str:
    action = str(s.get("action", ""))
    if action in ("on", "off"):
        return f"{_lights_words(manager, str(s.get('lights', 'all')))} {action}"
    if action.startswith("preset:"):
        over = s.get("over")
        return f"{action[7:]} preset" + (f", over {over} min" if isinstance(over, int) and not isinstance(over, bool) and over > 0 else "")
    if action.startswith("sleep:"):
        return f"Fade off over {action[6:]} min"
    if action.startswith("wake:"):
        then = s.get("then")
        if then not in manager.preset_names():     # (a preset that is gone: the wake-up just ends)
            then = None
        return f"Wake-up light, ready at {at:%H:%M}" + (f", then {then}" if isinstance(then, str) and then else "")
    return "Light show starts" if action == "show" else ""


def _schedule_name(s: dict) -> str:
    """"Schedule: 23:00" or "Schedule: sunset-30": the entry's own time (a wake-up says when it is ready, in its text)."""
    offset = s.get("offset", 0) if s.get("time") in ("sunrise", "sunset") else 0
    return f"Schedule: {s['time']}{offset:+d}" if offset else f"Schedule: {s['time']}"


def _schedules(manager, now: datetime.datetime, end: datetime.datetime) -> list[dict]:
    if manager.presence.active:     # (they don't run while Someone's home is on)
        return []
    out = []
    for index, s in enumerate(manager.config.data.get("schedules") or []):
        try:
            if not isinstance(s, dict) or s.get("enabled", True) is False:
                continue
            if manager.schedule_does_nothing(s):    # (its preset or group is gone: nothing will happen)
                continue
            what = None
            once = bool(schedule_dates.once_day(str(s.get("date") or "")))
            for day, start, at in manager.schedule_moments(s, now):
                if start > end:
                    break
                what = _schedule_what(manager, s, at)
                if not what:
                    break
                skipped = s.get("skip") == day.isoformat()
                got = _item(start, now, what, _schedule_name(s), "schedule", "schedules", not skipped and not once)
                got["index"], got["entry"] = index, dict(s)
                if skipped:
                    got["skipped"] = True
                out.append(got)
        except Exception:       # (one damaged entry: left out, like the scheduler does)
            log.warning("Coming up: a schedule can't be read: %r", s)
    return out


def _edges(now: datetime.datetime, end: datetime.datetime, skipped_until: float, kind: str, source: str, ref: str,
           start: str, stop: str, start_what: str, stop_what: str) -> list[dict]:
    """A window that begins and ends every day at a time (night limit, quiet hours): its next start and its next end."""
    out = []
    for time, what in ((start, start_what), (stop, stop_what)):
        at = night.next_end(time, now)
        if at <= end and at.timestamp() > skipped_until:
            out.append(_item(at, now, what, source, kind, ref))
    return out


def _night_limit(manager, now, end) -> list[dict]:
    s = manager.night.settings
    if not s["on"]:
        return []
    return _edges(now, end, manager.night.skipped_until(), "night_limit", "Night limit", "night-limit", s["from"], s["to"],
                  f"Night limit starts: lights stay under {s['max']}%", "Night limit ends")


def _quiet_hours(manager, now, end) -> list[dict]:
    if not manager.quiet.settings["on"]:
        return []
    start, stop = manager.quiet.hours()
    return _edges(now, end, 0.0, "quiet_hours", "Quiet hours", "quiet-hours", start, stop,
                  "Quiet hours start: nothing flashes by itself", "Quiet hours end")


def _ok_to_wake(manager, now, end) -> list[dict]:
    s = manager.oktowake.settings
    if not s["on"] or s["light"] not in manager.devices:
        return []
    out = []
    go = "blue" if signals.active(manager) else "green"
    length = oktowake.night_length(s["bed"], s["wake"])
    for back in (-1, 0, 1):             # (the night that begins before now, and the next ones)
        day = (now + datetime.timedelta(days=back)).replace(hour=0, minute=0, second=0, microsecond=0)
        if day.weekday() not in s["days"]:
            continue
        wake = day + _clock(s["wake"])
        for at, what in ((wake - datetime.timedelta(minutes=length), "Lamp turns amber: stay in bed"),
                         (wake, f"Lamp turns {go}: you can get up")):
            if now < at <= end:
                out.append(_item(at, now, what, "OK to wake", "ok_to_wake", "ok-to-wake"))
    return out


def _timers(manager, now, end, wall: float) -> list[dict]:
    out = []
    sleep = manager.sleep
    if sleep.active and wall < sleep.until:
        at = datetime.datetime.fromtimestamp(sleep.until)
        if at <= end:
            out.append(_item(at, now, "Lights fade out and switch off", "Sleep timer", "sleep", "home:#sleep-timer"))
    f = manager.focus.describe(wall)
    if f and wall < f["at"]:
        at = datetime.datetime.fromtimestamp(f["at"])
        if at <= end:
            what = ("Break starts: lights turn soft " + ("blue" if signals.active(manager) else "green")
                    if f["phase"] == "work" and f["round"] < f["rounds"]
                    else "Focus ends: lights go back" if f["phase"] == "work" else "Break ends: back to work")
            out.append(_item(at, now, what, "Focus timer", "focus", "home:#focus-timer"))
    cd = manager.countdown.describe(wall=wall)
    for it in (cd or {}).get("items") or []:
        if it.get("state") == "running" and it["at"] > wall:
            at = datetime.datetime.fromtimestamp(it["at"])
            if at <= end:
                out.append(_item(at, now, f"{it['name']} is done: lights pulse", "Countdown", "countdown", "home:#countdown"))
    return out


def _presence(manager, now, end) -> list[dict]:
    if not manager.presence.active or not manager.presence.lights():
        return []
    out = []
    for back in (-1, 0, 1):
        plan = manager.presence.plan(now.date() + datetime.timedelta(days=back))
        for at, what in ((plan.on, "Lights come on, as if someone's home"), (plan.off, "Lights go off")):
            if now < at <= end:
                out.append(_item(at, now, what, "While you're away", "presence", "presence"))
    return out


def _new_year(manager, now, end) -> list[dict]:
    if not manager.newyear.enabled or (now.month, now.day) != (12, 31):
        return []
    at = datetime.datetime.combine(next_eve(now), datetime.time(23, 59, 60 - _NEWYEAR_COUNT))
    if not now < at <= end:
        return []
    return [_item(at, now, "Countdown to the new year, then fireworks", "New year countdown", "newyear", "newyear")]


def upcoming(manager, now: datetime.datetime | None = None) -> list[dict]:
    """What the lights will still do in the next 24 hours after `now`, soonest first ([] when nothing is planned)."""
    now = (now or datetime.datetime.now()).replace(microsecond=0)
    end = now + datetime.timedelta(hours=HOURS)
    wall = now.timestamp()
    out = []
    for name, ask in (("schedules", _schedules), ("night limit", _night_limit), ("quiet hours", _quiet_hours),
                      ("OK to wake", _ok_to_wake), ("timers", lambda m, a, b: _timers(m, a, b, wall)),
                      ("Someone's home", _presence), ("new year", _new_year)):
        try:
            out.extend(ask(manager, now, end))
        except Exception:       # (one part that can't be worked out: left out, the rest still show)
            log.exception("Coming up: %s failed", name)
    return sorted(out, key=lambda i: i["at"])
