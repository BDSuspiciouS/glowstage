"""Schedule entries for a date (Setup -> Schedule -> "Date"), next to the weekday entries.

An entry in config["schedules"] with a "date" runs on that day; an entry without one is a weekday
entry, exactly as before (old files have none). The date is plain text:
  "12-24"        every year, on 24 December
  "2026-12-24"   once, on 24 December 2026 (the entry stays, marked "ran": "2026-12-24", and never
                 runs again; the mark is saved with the settings, so a restart doesn't repeat it)
Time of day, sunrise and sunset (with their offset), the wake-ups, the actions, pausing an entry,
the local clock and "a time missed by more than two minutes is skipped, not run late" all work as for
a weekday entry (manager.due_schedules). A date entry has no weekdays: its "days" are every day.

Rules:
- 29 February every year runs on 28 February in a year that isn't a leap year.
- When a date entry and a weekday entry are due in the same round, the date entry runs last, so
  its action is what the lights end up with: it is the more specific one. (Two entries at the same
  moment always both run, in the list's order; this only puts date entries after weekday ones.)
- A "once" entry for a day that has passed is refused when it is saved. One already in the list
  that was missed (the PC was off) is kept as it is, shown as not run, until you remove it.
- This module is the one place that checks a date; the window, the API and the file go through it.
"""
from __future__ import annotations

import calendar
import datetime
import re

FIRST_YEAR = 2000
LAST_YEAR = 2100

_EVERY_YEAR = re.compile(r"(\d\d)-(\d\d)")
_ONCE = re.compile(r"(\d{4})-(\d\d)-(\d\d)")


def clean_date(value) -> str:
    """The date as text ("12-24" or "2026-12-24"), or ValueError with a plain message."""
    text = value.strip() if isinstance(value, str) else ""
    m = _ONCE.fullmatch(text)
    if m:
        year, month, day = int(m[1]), int(m[2]), int(m[3])
        if not FIRST_YEAR <= year <= LAST_YEAR:
            raise ValueError(f"The year must be between {FIRST_YEAR} and {LAST_YEAR}")
    else:
        m = _EVERY_YEAR.fullmatch(text)
        if not m:
            raise ValueError("A date is a day and a month (like 24 December), with a year when it happens once")
        year, month, day = None, int(m[1]), int(m[2])
    if not 1 <= month <= 12:
        raise ValueError("The month must be between 1 and 12")
    longest = calendar.monthrange(year if year else 2000, month)[1]     # (2000 was a leap year: 29 February is fine every year)
    if not 1 <= day <= longest:
        name = datetime.date(2000, month, 1).strftime("%B")
        raise ValueError(f"{name} {year or ''} doesn't have a day {day}".replace("  ", " "))
    return f"{year:04d}-{month:02d}-{day:02d}" if year else f"{month:02d}-{day:02d}"


def once_day(date: str) -> datetime.date | None:
    """The day of a "once" date; None for an every-year date."""
    m = _ONCE.fullmatch(date)
    return datetime.date(int(m[1]), int(m[2]), int(m[3])) if m else None


def matches(date: str, day: datetime.date) -> bool:
    """Whether the entry's date falls on `day`. 29 February every year also falls on 28 February
    in a year without a 29 February."""
    once = once_day(date)
    if once:
        return once == day
    m = _EVERY_YEAR.fullmatch(date)
    month, d = int(m[1]), int(m[2])
    if (month, d) == (2, 29) and not calendar.isleap(day.year):
        return (day.month, day.day) == (2, 28)
    return (day.month, day.day) == (month, d)


def clean_entry_fields(s: dict, today: datetime.date, known_once: set[str]) -> dict:
    """What a date entry adds to the cleaned entry: {} for a weekday entry, else its "date" and,
    for a "once" entry that has run, "ran". `known_once` are the once dates already in the list
    (a missed one stays; a new one for a past day is refused)."""
    if s.get("date") is None or s["date"] == "":
        return {}
    date = clean_date(s["date"])
    out = {"date": date}
    once = once_day(date)
    if once:
        ran = s.get("ran")
        if ran == date:                 # (the mark belongs to this date: change the date and it is cleared)
            out["ran"] = date
        elif once < today and date not in known_once:
            raise ValueError("That date has already passed")
    return out
