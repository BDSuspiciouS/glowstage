"""Pulse with the music: any look, or a plain color, breathes a little with the beat of what the PC
plays. The light swells to its normal brightness on each beat (a little with the bass too) and eases
down between beats, so a rainbow or a warm white moves with the music without becoming a light show.

It is only a brightness factor between 0.3 and 1 laid over what the look draws (engine.py), so it
never adds light, never makes the light go dark and never flashes: the rise takes about 100 ms and
the fall is slower. In silence the factor is 1: the light shows its own brightness, no slow drift to
dim. Night limit, balance, locks and "Soften flashes" come after it and work as they always do."""

from __future__ import annotations

import math

from .audio import beat_age

DEFAULT_STRENGTH = 40      # what the switch starts at
FLOOR = 0.3                # the dimmest the light ever gets, however strong
DEPTH_AT_DEFAULT = 0.35    # at strength 40 the light dips to 65% between beats
DEPTH_MAX = 0.7            # at strength 100: down to 30%

BEAT_HOLD = 0.1            # the beat keeps the light full this long, so that the rise (below) gets there
BEAT_DECAY = 0.25          # seconds: how fast the swell dies away after that
BASS_SHARE = 0.2           # the bass lifts the light between beats by this much of the dip, at most
NO_BEAT_AFTER = 1.5        # without a beat for this long (+1 s to settle) the music has no clear rhythm: ...
NO_BEAT_HOLD = 0.5         # ... the light then sits halfway, and only the bass moves it

RISE = 0.04                # time constants of the glide: 90% of a rise in ~90 ms
FALL = 0.12
SOFT_RISE = 0.09           # "Soften flashes": 90% of a rise takes ~200 ms, and the dip is shallower
SOFT_DEPTH = 0.7
SLOW_RISE, SLOW_FALL = 0.22, 0.35   # lights that update about ten times a second can't follow every beat
SLOW_DEPTH = 0.5
STALE = 1.0                # a light not drawn for this long starts again from its full brightness


def depth(strength: int) -> float:
    """How far the light dips between beats (0..0.7) for a strength of 1..100."""
    s = max(0, min(100, int(strength)))
    if s <= 40:
        return DEPTH_AT_DEFAULT * s / 40
    return DEPTH_AT_DEFAULT + (DEPTH_MAX - DEPTH_AT_DEFAULT) * (s - 40) / 60


def drive(audio: dict) -> float:
    """How "on the beat" the sound is right now, 0 (between beats) to 1 (on a beat)."""
    since = float(audio.get("since_beat", 99.0))
    swell = math.exp(-max(0.0, since - BEAT_HOLD) / BEAT_DECAY)
    # Ambient music or a pause in the rhythm: sit halfway instead of hanging dim.
    unclear = NO_BEAT_HOLD * max(0.0, min(1.0, (since - NO_BEAT_AFTER) / 1.0))
    bass = max(0.0, min(1.0, float(audio.get("bass", 0.0))))
    return min(1.0, max(swell, unclear) + BASS_SHARE * bass)


def target(audio: dict, strength: int, soft: bool = False, slow: bool = False) -> float:
    """The brightness factor the light is heading for: 1 in silence, down to 1 - depth between beats."""
    if audio.get("silent", True):
        return 1.0
    dip = depth(strength)
    if soft:
        dip *= SOFT_DEPTH
    if slow:
        dip *= SLOW_DEPTH
    return max(FLOOR, 1.0 - dip * (1.0 - drive(audio)))


def level(mem: dict, now: float, audio: dict, strength: int, soft: bool = False, slow: bool = False) -> float:
    """The brightness factor this light shows now: `target`, glided to so it rises quickly (not
    instantly) and falls slower. `mem` is the light's own memory between frames."""
    # (a second beat within 0.34 s of the one before is no new beat: never more than three swells a second)
    goal = target(dict(audio, since_beat=beat_age(mem.setdefault("beats", {}), audio, now)), strength, soft, slow)
    last, now_level = mem.get("at"), mem.get("level", 1.0)
    dt = now - last if last is not None else -1.0
    if not 0 <= dt <= STALE:       # new, or not drawn for a while: start from the light's full brightness
        now_level, dt = 1.0, 0.0
    if goal >= now_level:
        tau = SLOW_RISE if slow else SOFT_RISE if soft else RISE
    else:
        tau = SLOW_FALL if slow else FALL
    now_level += (goal - now_level) * (1 - math.exp(-dt / tau))
    mem["at"], mem["level"] = now, now_level
    return now_level
