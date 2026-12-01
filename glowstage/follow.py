"""A light that shows what another light shows, live: the look "Same as another light" (follow). The desk
lamp takes the keyboard's look, a bulb takes the TV backlight's screen sync.

What it takes from the other light is its LOOK, not what lands on top of it: the engine keeps the frame each
light's look drew (after "Pulse with the music", before the brightness, the night limit, the overlays of the
lock keys, the muted microphone, busy and the signals, and before Soften flashes). So a keyboard that shows
a red mute key, or a busy glow, does not paint those on the lamp. A light that shows a plain color (or its
own built-in effect, which has no frames the app can see) is followed by its color. Its brightness and on or
off come from its state: off is off (the follower goes dark), not a dim version of the look.

The frame is the one the other light drew in the pass before, so the follower is one frame behind (a thirtieth
of a second). A follower is drawn from what the engine finished, never from what it is drawing, which is also
why two lights that follow each other could never hang the engine; they are refused anyway (closes_cycle)
because they would only hold each other's last colors.
"""

from __future__ import annotations

import numpy as np

from .colors import RGB, hex_to_rgb, kelvin_to_rgb, scale_all

EFFECT = "follow"

# What the follower shows when it has nothing to follow (no light chosen, the light was removed, or a circle
# of lights that follow each other): the calm soft warm white that the weather look shows before it knows the weather.
CALM = tuple(int(v * 0.55) for v in kelvin_to_rgb(2700))


def chosen(st) -> str:
    """The light this light follows right now: its choice while it runs the look, else nothing."""
    return st.follow if st.mode == "effect" and st.effect == EFFECT else ""


def closes_cycle(states: dict, light_id: str, target_id: str) -> bool:
    """Would `light_id` following `target_id` end up back at itself (the target is the light, or follows it,
    straight or through other lights that follow)? Only lights that run the look count. A circle that
    doesn't include `light_id` ends the walk too (no light is visited twice), so this always finishes."""
    seen: set[str] = set()
    cur = target_id
    while cur and cur not in seen:
        if cur == light_id:
            return True
        seen.add(cur)
        other = states.get(cur)
        cur = chosen(other) if other is not None else ""
    return False


def fit(colors, n: int) -> list[RGB]:
    """A frame of any length as a frame of `n` pixels, along the light from its start to its end.
    One color fills the light. Fewer pixels than the source (a bulb, or a short strip following a keyboard):
    each pixel is the average of the stretch of the source it covers, so a bulb takes the average of the whole
    frame and no color of the look is skipped. More pixels than the source: the source is stretched, with a
    smooth blend between its pixels, so a bulb's color spreads over a strip without steps."""
    if n <= 0:
        return []
    m = len(colors)
    if m == 0:
        return [CALM] * n
    if m == 1:
        return [tuple(int(v) for v in colors[0][:3])] * n
    a = np.asarray([c[:3] for c in colors], float)
    if n == m:
        out = a
    elif n > m:
        x = (np.arange(n) + 0.5) * m / n - 0.5
        out = np.stack([np.interp(x, np.arange(m), a[:, k]) for k in range(3)], axis=1)
    else:
        total = np.vstack([np.zeros((1, 3)), np.cumsum(a, axis=0)])      # (the sum of the first i pixels, to take an exact slice)
        edges = np.arange(n + 1) * m / n
        whole = np.minimum(np.floor(edges).astype(int), m - 1)
        part = (edges - whole)[:, None]
        upto = total[whole] + part * a[whole]
        out = (upto[1:] - upto[:-1]) * n / m
    out = np.clip(np.rint(out), 0, 255).astype(int)
    return [(int(r), int(g), int(b)) for r, g, b in out]


def look_of(st, kept: tuple[str, list] | None, paused: bool = False) -> list[RGB]:
    """What the light with state `st` shows, for a light that follows it: its colors (one color, or the frame
    its look drew last) at its own brightness; dark when it is off. `kept`: (look id, frame) as the engine
    kept it, used only while the light still runs that look (a frame of an older look is not it).
    `paused`: the light only shows its plain color for now (moving looks pause on battery)."""
    if not st.on:
        return [(0, 0, 0)]
    colors = None
    if not paused and kept:
        if st.mode == "effect" and kept[0] == st.effect:
            colors = kept[1]
        elif st.mode == "color" and st.pulse > 0 and kept[0] == "plain_color":    # (a plain color that pulses with the music: the pulse is part of the look)
            colors = kept[1]
    if not colors:
        colors = [hex_to_rgb(st.color)]
    return scale_all(colors, st.brightness / 100)
