"""Quiet hours (Setup → Schedule, next to the night limit): in a time window, what makes the lights
pulse or flash by itself stays dark. The night limit (night.py) is a ceiling on brightness and is
separate; this is about the lights lighting up at all while you sleep.

What stays dark in the window:
  - the pulse when a program flashes its taskbar button (attention.py): always;
  - sound alerts (sound_alerts.py): all of them except the smoke or fire alarm, which always shows,
    and the baby, which shows while "still show the baby crying" is ticked (it is, to begin with);
  - `--flash` on the command line and /do/flash links (scripts, Home Assistant): shown, unless
    "Also hold back flashes from scripts and Home Assistant" is ticked (it isn't, to begin with).
What always works: the phone's "Find me" (a person is asking now), the Test buttons in Setup, two claps
that switch the lights (clap.py: your own gesture, not something that happens by itself), and
everything else Glowstage does with the lights.

What was held back isn't shown later: the window ends and the lights are as they were.

The hours are the PC's local clock as plain times (night.in_window, so a window over midnight works).
With "Same hours as the night limit" ticked and the night limit on, the window is the night limit's;
with the night limit off it is the times set here.
"""

from __future__ import annotations

import datetime
import logging

from .night import TIME, in_window, next_end

log = logging.getLogger(__name__)

DEFAULT = {"on": False, "from": "23:00", "to": "07:00", "baby": True, "scripts": False, "same_as_night": False}
ALWAYS = ("alarm",)               # sound alerts that show in quiet hours whatever is ticked
PROGRAM, SCRIPT, SOUND = "program", "script", "sound:"     # the sources `holds` knows ("sound:<kind>")


def clean(raw) -> dict:
    """The setting as saved. The file can be edited by hand: anything that isn't right is the default."""
    s = {**DEFAULT, **raw} if isinstance(raw, dict) else dict(DEFAULT)
    for key in ("from", "to"):
        if not (isinstance(s[key], str) and TIME.fullmatch(s[key])):
            s[key] = DEFAULT[key]
    if s["from"] == s["to"]:
        s["from"], s["to"] = DEFAULT["from"], DEFAULT["to"]
    for key in ("on", "scripts", "same_as_night"):
        s[key] = s[key] is True
    s["baby"] = s["baby"] if isinstance(s["baby"], bool) else DEFAULT["baby"]
    return {key: s[key] for key in DEFAULT}


class QuietHours:
    def __init__(self, manager, clock=None):
        self.manager = manager
        self._clock = clock or datetime.datetime.now      # () -> naive local datetime

    # ---- the setting ---------------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return clean(self.manager.config["settings"].get("quiet_hours"))

    def configure(self, on, start, end, baby, scripts, same_as_night) -> None:
        """Save the setting (checked first)."""
        start, end = str(start or ""), str(end or "")
        if not TIME.fullmatch(start) or not TIME.fullmatch(end):
            raise ValueError("Times look like 23:00")
        if start == end:
            raise ValueError("Quiet hours have to start and end at different times")
        self.manager.config["settings"]["quiet_hours"] = clean(
            {"on": bool(on), "from": start, "to": end, "baby": bool(baby), "scripts": bool(scripts),
             "same_as_night": bool(same_as_night)})
        self.manager.config.save_soon()
        self.manager._changed()

    def hours(self) -> tuple[str, str]:
        """The window now: the night limit's when that is asked for and on, else the times set here."""
        s = self.settings
        if s["same_as_night"]:
            night = getattr(self.manager, "night", None)
            if night is not None and night.settings["on"]:
                return night.settings["from"], night.settings["to"]
        return s["from"], s["to"]

    # ---- now -----------------------------------------------------------------------------------

    def active(self, now: datetime.datetime | None = None) -> bool:
        """Quiet hours are on and it is inside the window."""
        if not self.settings["on"]:
            return False
        start, end = self.hours()
        return in_window(start, end, self._clock() if now is None else now)

    def holds(self, source: str, now: datetime.datetime | None = None) -> bool:
        """Whether a flash from `source` stays dark now. "" (the phone's Find me, anything else) never does."""
        if not source or not self.active(now):
            return False
        s = self.settings
        if source == PROGRAM:
            return True
        if source == SCRIPT:
            return s["scripts"]
        if source.startswith(SOUND):
            key = source[len(SOUND):]
            return not (key in ALWAYS or (key == "baby" and s["baby"]))
        return False

    def until(self, now: datetime.datetime | None = None) -> datetime.datetime:
        return next_end(self.hours()[1], self._clock() if now is None else now)

    # ---- for the window, the tray and the report -----------------------------------------------

    def describe(self) -> dict:
        night = self.manager.night.settings
        return {**self.settings, "hours": list(self.hours()), "active": self.active(),
                "nightOn": bool(night["on"]), "nightHours": [night["from"], night["to"]]}

    def summary(self) -> str:
        if not self.settings["on"]:
            return "off"
        start, end = self.hours()
        return f"on ({start}-{end}, {'quiet now' if self.active() else 'not now'})"

    def tip(self) -> str:
        """A line for the tray tooltip while the window is on and it is inside it."""
        return f"Quiet hours until {self.until():%H:%M}" if self.active() else ""
