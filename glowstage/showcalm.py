"""Calmer at night (Light show page): while quiet hours (quiet.py) are on and it is inside their
hours, the light show plays as if "Soften flashes" were on (no strobes, every beat a swell instead of a
flash) and at a lower intensity: the Intensity slider counts for 60% of what it says (100% plays as
60%, 50% as 30%). The slider itself doesn't move, and the night limit's brightness ceiling is a separate
thing that still applies.

Why on by default: the light show is started by you, so quiet hours never held it back. But quiet hours
only exist when you switched them on, and that already says "I want calm at night"; with quiet hours
off this switch does nothing at all. Switch it off to keep the show as lively at night as by day.

Smoothly: the calm level glides between 0 and 1 over RAMP seconds when the hours start or end while the
show runs, and the intensity follows it, so nothing jumps. The strobes stay out and the swells stay on
until the level is back at 0 (a show that started in the middle of the night is calm from its first
frame: there is nothing to glide from)."""

from __future__ import annotations

FACTOR = 0.6        # the intensity at night, as a share of the slider
RAMP = 20.0         # seconds the show takes to go from lively to calm, or back
GAP = 2.0           # not asked for this long (no show was running): start at the target, not by gliding
KEY = "show_calmer_night"


class ShowCalm:
    def __init__(self, manager):
        self.manager = manager
        self.level = 0.0                  # 0 = as the slider says .. 1 = fully calm
        self._at: float | None = None     # the last time `update` ran

    def wanted(self) -> bool:
        """The setting is on and quiet hours are on and inside their hours."""
        quiet = getattr(self.manager, "quiet", None)
        return bool(self.manager.config["settings"].get(KEY, True)) and quiet is not None and quiet.active()

    def update(self, now: float) -> float:
        """The calm level for this frame (asked once per frame, only while a show runs)."""
        goal = 1.0 if self.wanted() else 0.0
        if self._at is None or not 0 <= now - self._at <= GAP:
            self.level = goal
        else:
            step = (now - self._at) / RAMP
            self.level += max(-step, min(step, goal - self.level))
        self._at = now
        return self.level

    @staticmethod
    def intensity(slider: float, level: float) -> float:
        """The slider's intensity (0..1) at this calm level."""
        return slider * (1.0 - (1.0 - FACTOR) * level)

    def describe(self) -> dict:
        """For the Light show page: whether it follows quiet hours, whether it is in effect, and until when."""
        quiet = getattr(self.manager, "quiet", None)
        on = bool(self.manager.config["settings"].get(KEY, True))
        quiet_on = bool(quiet is not None and quiet.settings["on"])
        active = on and quiet_on and quiet.active()
        return {"on": on, "quietOn": quiet_on, "active": active, "until": f"{quiet.until():%H:%M}" if active else ""}
