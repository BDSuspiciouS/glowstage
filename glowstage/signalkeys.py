"""Signals on your keyboard's keys (Setup → Keyboard; off until you switch it on).

Glowstage already shows some signals on a whole light: red while you are busy, a dim warning when
the internet is down, a soft blue when rain is on the way, amber when the laptop battery is low.
With "Show signals on keys of my keyboard" on, a per-key keyboard shows the same signals on one key
each, in the same signal colors (signals.py, so the color-blind setting applies), on top of any look:
  - busy (busy.py): red (orange-red with the color-blind setting) while you are busy; the soft green
    (blue) for "free" when that option of busy is on;
  - internet down (netwatch.py), rain on the way (rainwatch.py), battery low (battery.py).
A program that wants you (attention.py) isn't one of them: its glow is a short pulse of one light, not
a state that stays, so there is nothing steady for a key to show.

Which key is up to you, from a short list of keys that nothing else lights by default (the lock keys,
the microphone's mute key, the number row, F1 to F12 and the game keys stay out of it), or "No key".
No key can be used for two signals. A key shows its signal steadily, never blinking, at the brightness
of the keyboard (the night limit holds, like for the lock keys).

Does a key count as using the signal? Yes, for signals that have no switch of their own besides their
light: busy needs only a light *or* a key, so someone with just a keyboard can use it. For the others the
signal's own switch still has to be on ("Show when the internet is down", "Show when rain is on the way",
"Warn when the battery is low"): a key is where it shows, not whether Glowstage looks at all, so nothing
asks the network, the forecast or the battery until you asked for that signal. Those need no light, though.

When two things want the same key: the lock keys and the microphone's mute key win, then the signals,
then the rest (game keys, the volume, the timers, the hotkey keys): see manager.overlay.

The keys are found the way lockkeys.py finds Caps Lock (the same keyboards: MCHOSE GX87, Razer, OpenRGB
keyboards that name their keys), and drawn the same way: engine._frame puts them into each frame, and a
light that shows a plain color gets one frame with the color and the lit keys (Device.show_plain). The
watchers (busy, internet, rain, battery) say when their signal changes (SignalKeys.refresh); nothing here
runs a thread of its own.
"""

from __future__ import annotations

import logging

from . import signals
from .colors import RGB, scale
from .lockkeys import find_leds

log = logging.getLogger(__name__)

# key -> (what the window says, virtual key, OpenRGB names, Razer grid spot (row, column))
KEYS = {
    "pause": ("Pause", 0x13, ("Pause/Break", "Pause"), (0, 17)),
    "insert": ("Insert", 0x2D, ("Insert", "Ins"), (1, 15)),
    "home": ("Home", 0x24, ("Home",), (1, 16)),
    "pageup": ("Page Up", 0x21, ("Page Up", "PgUp"), (1, 17)),
    "pagedown": ("Page Down", 0x22, ("Page Down", "PgDn"), (2, 17)),
    "delete": ("Delete", 0x2E, ("Delete", "Del"), (2, 15)),
    "end": ("End", 0x23, ("End",), (2, 16)),
    "printscreen": ("Print Screen", 0x2C, ("Print Screen", "PrtSc"), (0, 15)),
    "esc": ("Esc", 0x1B, ("Escape", "Esc"), (0, 1)),
}
LABELS = {k: v[0] for k, v in KEYS.items()}
VKS = {k: v[1] for k, v in KEYS.items()}
NAMES = {k: v[2] for k, v in KEYS.items()}
SPOTS = {k: v[3] for k, v in KEYS.items()}

# signal -> (its setting, what the window calls it, the key it has until you choose another)
SIGNALS = {
    "busy": ("signal_keys_busy", "Busy", "insert"),
    "net": ("signal_keys_net", "Internet down", "home"),
    "rain": ("signal_keys_rain", "Rain on the way", "pageup"),
    "battery": ("signal_keys_battery", "Battery low", "pagedown"),
}
SETTINGS = {name: v[0] for name, v in SIGNALS.items()}
TITLES = {name: v[1] for name, v in SIGNALS.items()}
DEFAULTS = {v[0]: v[2] for v in SIGNALS.values()}
SWITCH = "signal_keys"
ORDER = tuple(SIGNALS)


def clean_key(value) -> str:
    """"" (no key) or one of the keys above."""
    value = str(value or "").strip()
    if value and value not in KEYS:
        raise ValueError("Choose a key from the list")
    return value


def check(setting: str, value, settings: dict) -> str:
    """The key to save for one signal's setting: refused when it isn't on the list or another signal has it."""
    value = clean_key(value)
    if value:
        for name, (other, title, _) in SIGNALS.items():
            if other != setting and _held(settings, other) == value:
                raise ValueError(f"{LABELS[value]} already shows {title.lower()}: choose another key or No key there first")
    return value


def _held(settings: dict, setting: str) -> str:
    """The key a setting holds (its default when it was never saved; "" when what is saved isn't a key)."""
    value = settings.get(setting)
    value = DEFAULTS[setting] if value is None else value
    try:
        return clean_key(value)
    except ValueError:
        return ""


def key_leds(dev) -> dict[str, int]:
    """Which pixel of this light is each key a signal can use: {"insert": 53, ...}."""
    return find_leds(dev, VKS, NAMES, SPOTS)


class SignalKeys:
    def __init__(self, manager):
        self.m = manager
        self._on: tuple = ()                    # what shows now: ((signal, color name), ...)
        self._blind = False                     # the color-blind setting as the last look found it
        self._known: dict[str, tuple] = {}      # light id -> (what it was made of, its keys)

    # ---- the settings ---------------------------------------------------------------------

    @property
    def settings(self) -> dict:
        return self.m.config["settings"]

    def enabled(self) -> bool:
        return bool(self.settings.get(SWITCH))

    def key_of(self, signal: str) -> str:
        """The key this signal has now ("" for none, or while the whole thing is off)."""
        return _held(self.settings, SETTINGS[signal]) if self.enabled() else ""

    def chosen(self) -> dict[str, str]:
        """signal -> key, for the signals that have one (and only once, whatever the file says)."""
        out: dict[str, str] = {}
        taken: set[str] = set()
        for name in ORDER:
            key = self.key_of(name)
            if key and key not in taken:
                out[name] = key
                taken.add(key)
        return out

    def uses(self, signal: str) -> bool:
        """Does this signal show on a key now? The watchers ask, to know a key counts as somewhere to show."""
        return signal in self.chosen()

    # ---- which lights ---------------------------------------------------------------------

    def leds(self, dev) -> dict[str, int]:
        """key_leds, remembered until the light is made of something else (it is asked every frame)."""
        made = (id(getattr(dev, "_dev", None)), dev.pixel_count, id(getattr(dev, "fixture", None)))
        hit = self._known.get(dev.id)
        if hit is None or hit[0] != made:
            hit = self._known[dev.id] = (made, key_leds(dev))
        return hit[1]

    def keyboards(self, online: bool = True) -> list:
        """The lights that have at least one of the chosen keys."""
        keys = set(self.chosen().values())
        if not keys:
            return []
        return [d for d in list(self.m.devices.values()) if (d.online or not online) and keys & set(self.leds(d))]

    def capable(self) -> list:
        """The lights that have at least one key a signal can use, whichever is chosen."""
        return [d for d in list(self.m.devices.values()) if d.online and self.leds(d)]

    # ---- what is true now -----------------------------------------------------------------

    def current(self) -> tuple:
        """((signal, color name), ...) for the signals to show now, in the usual order."""
        if not self.enabled():
            return ()
        chosen = self.chosen()
        if not chosen:
            return ()
        m, out = self.m, []
        for name in ORDER:
            if name not in chosen:
                continue
            try:
                color = self._asked(name, m)
            except Exception:
                log.exception("signal keys: asking %s failed", name)
                color = ""
            if color:
                out.append((name, color))
        return tuple(out)

    @staticmethod
    def _asked(name: str, m) -> str:
        """The color name (signals.py) the signal shows, "" when it isn't to be shown."""
        if name == "busy":
            return {"busy": "busy", "free": "free"}.get(m.busy.lit, "")
        if name == "net":
            return "offline" if m.netwatch.key_signal() else ""
        if name == "rain":
            return "rain" if m.rainwatch.key_signal() else ""
        if name == "battery":
            return "battery" if m.battery.key_signal() else ""
        return ""

    # ---- what a frame gets ----------------------------------------------------------------

    def overlay(self, dev, level: int) -> dict[int, RGB] | None:
        """The pixels of this light to light for the signals that show, at this brightness (percent);
        None when nothing is to be shown (nearly always: one look at a tuple)."""
        on = self._on
        if not on:
            return None
        leds = self.leds(dev)
        if not leds:
            return None
        chosen = self.chosen()
        blind = signals.active(self.m)
        out: dict[int, RGB] = {}
        for name, color in on:
            at = leds.get(chosen.get(name, ""))
            if at is not None:
                out[at] = scale(signals.pick(color, blind), level / 100)
        return out or None

    # ---- telling it changed ---------------------------------------------------------------

    def refresh(self, force: bool = False) -> None:
        """Look at what the signals say now and show the change, if there is one. Cheap: the watchers
        call it at every look of theirs, and again when a setting changes."""
        now = self.current()
        blind = signals.active(self.m)
        if now != self._on or blind != self._blind or force:
            self._on, self._blind = now, blind
            self.reapply()

    def changed(self) -> None:
        """A setting changed: the watchers look again (a key can be a reason for them to run) and the keys follow."""
        for name in ("busy", "netwatch", "rainwatch", "battery"):
            part = getattr(self.m, name, None)
            if part is not None:
                try:
                    part.changed()
                except Exception:
                    log.exception("signal keys: %s didn't take the change", name)
        self.refresh(force=True)

    def sync(self) -> None:
        """Called whenever the lights or the settings change: a keyboard that came or went gets its keys."""
        self.refresh()

    def stop(self) -> None:
        self._on = ()

    def reapply(self) -> None:
        """Lights that show a plain color aren't redrawn by themselves: send them their color again
        (the effects are drawn every frame anyway). Not the ones Glowstage hasn't driven this session,
        or that run the keyboard's own lighting: they aren't ours to draw on. Every keyboard that has a key a signal can
        use, not only those with a key chosen now: a key just taken away (the switch off, "No key", another key) is still
        lit on a plain color until that color is sent again."""
        m = self.m
        with m.lock:
            for dev in self.capable():
                st = m.micmute.effective(dev.id, m.states.get(dev.id))      # (red, while this light shows the mute: micmute.py)
                worker = m.workers.get(dev.id)
                if worker and st and st.on and st.mode == "color" and dev.id in m._applied:
                    worker.submit(st, instant=True)

    # ---- for the window and the report ----------------------------------------------------

    def describe(self) -> dict:
        found = [{"id": d.id, "name": d.name, "keys": [LABELS[k] for k in KEYS if k in self.leds(d)]}
                 for d in self.capable()]
        return {"on": self.enabled(), "keys": [{"id": k, "label": LABELS[k]} for k in KEYS],
                "signals": [{"id": n, "label": TITLES[n], "setting": SETTINGS[n], "key": _held(self.settings, SETTINGS[n])}
                            for n in ORDER],
                "showing": [n for n, _ in self._on], "keyboards": found}

    def summary(self) -> str:
        if not self.enabled():
            return "off"
        chosen = self.chosen()
        names = ", ".join(f"{TITLES[n]} on {LABELS[k]}" for n, k in chosen.items()) or "no key chosen"
        boards = ", ".join(d.name for d in self.keyboards()) or "no keyboard it knows the keys of"
        showing = ", ".join(TITLES[n] for n, _ in self._on)
        return f"on ({names}; {boards}" + (f"; showing {showing}" if showing else "") + ")"
