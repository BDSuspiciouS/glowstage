"""Color-blind friendly signals (Setup → App; off until you switch it on).

Glowstage picks some colors itself to *mean* something: "you can get up" is green, a muted microphone
is red, the revs of a racing game run from green to red. About 1 in 12 men can't tell red from green
(or amber from green) well, so for them those colors say nothing. With "Color-blind friendly signals"
on, the signals that depend on telling red from green use orange and blue instead (the Okabe-Ito
palette that people with red-green color blindness can tell apart), adjusted so that it still looks
right on LEDs: a LED's blue is very strong, so a calm blue for a bedside lamp is dim.

This is the one place that says which color a signal has in each of the two ways. A module asks
`rgb("go", m)` (or `hex_color`, or `pick` when it has the flag already) at the moment it needs the
color, so switching the setting on or off takes effect without a restart.

What never changes: a color you picked yourself, the colors of a program (Discord's blurple, Spotify's
green), and the looks (rainbow, fire, Matrix ...): this is only about colors that carry a meaning.
Signals that don't depend on red against green (an amber sleep timer, a gold kill, a blue limiter)
are left as they are.
"""

from __future__ import annotations

from .colors import RGB, rgb_to_hex

SETTING = "colorblind_signals"

# name -> (the usual color, the color for the setting). RGB as the lights get it, not as a screen shows it.
SIGNALS: dict[str, tuple[RGB, RGB]] = {
    # OK to wake (oktowake.py): "you can get up". The blue is calm, and the lamp shows it dimmer (oktowake.BLUE_BRIGHT).
    "go": ((60, 200, 100), (40, 130, 230)),
    # The focus timer's break (focus.py, timerkeys.py): "not a work light" next to the warm white of work.
    "break": ((0x4f, 0xd1, 0xa5), (0x56, 0xb4, 0xe9)),
    # Stop: a muted microphone (micmute.py) and a muted volume row (volume.py).
    "stop": ((255, 0, 0), (255, 105, 0)),
    # Offline: the one light that warns when the PC has no internet (netwatch.py). Orange-red, shown dim.
    "offline": ((255, 40, 0), (255, 105, 0)),
    # "I'm busy" (busy.py): the one light by the door or on the desk. A steady red at the light's own brightness; for the
    # color-blind setting the vermillion of the Okabe-Ito palette, which stays well apart from the blue of "free". "I'm free" is
    # a soft green (shown dim), and blue with the setting, so the two also differ in brightness.
    "busy": ((255, 20, 0), (213, 94, 0)),
    "free": ((40, 210, 90), (40, 130, 230)),
    # Rain on the way (rainwatch.py): a soft calm blue, shown dim. Blue needs no color-blind variant.
    "rain": ((70, 130, 255), (70, 130, 255)),
    # Poor air outside (airwatch.py): soft colors that get warmer with the band, shown dim.
    # Only the red one changes with the color-blind setting (to the vermillion of busy); amber, orange and magenta are the same for everyone.
    "air_moderate": ((255, 205, 70), (255, 205, 70)),
    "air_poor": ((255, 150, 0), (255, 150, 0)),
    "air_very_poor": ((255, 30, 20), (213, 94, 0)),
    "air_extreme": ((170, 0, 120), (170, 0, 120)),
    # Low battery (battery.py): the one PC light that warns the laptop is running out. A dim amber, neither green nor red,
    # so it is the same with the color-blind setting.
    "battery": ((255, 150, 0), (255, 150, 0)),
    # Rev lights of the racing games (effects.Racing): low, middle and top of the bar.
    "rev_low": ((0, 255, 40), (0, 110, 255)),
    "rev_mid": ((255, 205, 0), (255, 205, 0)),
    "rev_high": ((255, 15, 10), (255, 80, 0)),
    # DRS open (effects.Racing): an edge on both ends of the bar. Ice white, so it stands out on the blue of the low revs.
    "drs": ((0, 255, 80), (200, 235, 255)),
    # Dota 2's two sides (effects.Dota2): Radiant is green, Dire red.
    "side_radiant": ((40, 225, 70), (60, 170, 255)),
    "side_dire": ((255, 35, 25), (255, 110, 10)),
    # War Thunder's bar (effects.WarThunder): from the calm low end to the red edge near the top.
    "wt_low": ((95, 120, 30), (30, 90, 220)),
    "wt_mid": ((195, 172, 70), (150, 200, 235)),
    "wt_high": ((255, 30, 15), (255, 80, 0)),
    # Sound alerts (sound_alerts.py): the phone is green, which sits among the reds and ambers of the other kinds.
    "sound_phone": ((0x25, 0xd3, 0x66), (0x00, 0xbe, 0x8c)),
}


def active(source=None) -> bool:
    """Is the setting on? `source` is the manager (or anything with .config), the settings dict, or None (off).
    Never raises: a setting that can't be read is off."""
    try:
        settings = source.config["settings"] if hasattr(source, "config") else source
        return bool(settings.get(SETTING)) if isinstance(settings, dict) else False
    except Exception:
        return False


def pick(name: str, on: bool) -> RGB:
    """The color of a signal: the usual one, or the color-blind friendly one when `on`."""
    usual, friendly = SIGNALS[name]
    return friendly if on else usual


def rgb(name: str, source=None) -> RGB:
    """The color of a signal under the setting that `source` holds (see active())."""
    return pick(name, active(source))


def hex_color(name: str, source=None) -> str:
    """The same, as #rrggbb."""
    return rgb_to_hex(rgb(name, source))


def announce(source) -> None:
    """Say that a signal's state changed (busy, internet, rain, the microphone, the battery), so whatever
    listens (Home Assistant, through the manager) can look at it now instead of waiting. The signal
    modules know nothing about who listens. Never raises: `source` may be a manager without the hook."""
    try:
        fn = getattr(source, "signal_changed", None)
        if fn is not None:
            fn()
    except Exception:
        pass
