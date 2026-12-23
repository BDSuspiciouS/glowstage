"""System tray icon: open the window, switch everything on/off, the light show, presets, the
timers, quit."""

from __future__ import annotations

import inspect
import logging
import threading
import time

import pystray
from pystray import Menu, MenuItem
from pystray._util import win32

from . import effects
from .breathe import PATTERNS
from .colors import hex_to_rgb
from .countdown import MAX_COUNTDOWNS
from .icon import icon_image
from .paths import APP_NAME
from .timer import CHOICES

log = logging.getLogger(__name__)

WARM_WHITE = (255, 236, 205)
ICON_STEP = 16           # colors closer than this look the same in the tray
ICON_INTERVAL = 1.0      # the icon changes at most once a second
# "Color & looks" in the menu: a few colors and looks a click away, for the lights that are on
QUICK_COLORS = (("Warm white", "#ffb46b"), ("Cool white", "#f2f5ff"), ("Red", "#ff1a1a"), ("Orange", "#ff7a00"),
                ("Green", "#00e05a"), ("Cyan", "#00d9ff"), ("Blue", "#1f4bff"), ("Purple", "#8a3cff"), ("Pink", "#ff3ca0"))
QUICK_LOOKS = (("Rainbow", "rainbow"), ("Candle", "candle"), ("Ocean", "ocean"), ("Aurora", "aurora"),
               ("Screen sync", "screen"))


YOURS_GROUP, MUSIC_GROUP, LIGHTING_GROUP = "Yours", "Moves to the music", "Lighting"
FLAT_PRESETS = 8        # this many presets or fewer: one flat list, no groups
SIDES = (("pc", "In your PC"), ("room", "In your room"))     # Home's two sections of lights (app.js)
SINGLE_LIGHTS = 16      # with more lights than this the Lights menu lists the groups only
UNDO_WORDS = 40         # "Undo ..." says this much of what it takes back


def preset_group(preview: dict) -> str:
    """The group the Presets page puts a preset in (app.js presetSections): yours when you made or changed it, else music
    when any of its effects is a music one."""
    if preview.get("yours"):
        return YOURS_GROUP
    return MUSIC_GROUP if any(e.startswith("music_") for e in preview.get("effects") or []) else LIGHTING_GROUP


def _quantize(rgb) -> tuple:
    return tuple(min(255, int(round(v / ICON_STEP)) * ICON_STEP) for v in rgb)


def _lit(states, ids):
    """The lights that really give light: switched on, not at 0 %, and not hidden/offline."""
    return [st for i, st in states.items() if (ids is None or i in ids) and st.on and st.brightness > 0]


def tray_look(states, ids=None):
    """What the tray icon should look like: "off", "rainbow" or an (r, g, b) tint.
    `states` maps light id -> LightState; `ids` limits it to the lights that count (shown + answering)."""
    lit = _lit(states, ids)
    if not lit:
        return "off"
    moving = sum(1 for st in lit if st.mode in ("effect", "native"))
    if moving * 2 > len(lit):
        return "rainbow"
    total = [0.0, 0.0, 0.0]
    weight = 0.0
    for st in lit:
        if st.mode != "color":
            continue
        try:
            rgb = hex_to_rgb(st.color)
        except Exception:
            continue
        for k in range(3):
            total[k] += rgb[k] * st.brightness
        weight += st.brightness
    if not weight:
        return "rainbow"
    avg = [v / weight for v in total]
    top = max(avg)
    if top <= 0:
        return "off"
    if top - min(avg) < 0.12 * top:       # white-ish: keep it a warm white
        return _quantize(WARM_WHITE)
    # bright enough to see: the strongest channel goes (almost) to full
    return _quantize(tuple(v * 245 / top for v in avg))


def tray_title(states, ids=None) -> str:
    lit = _lit(states, ids)
    if not lit:
        return f"{APP_NAME} \u2014 lights off"
    if sum(1 for st in lit if st.mode == "effect" and st.effect == "music_show") * 2 > len(lit):
        return f"{APP_NAME} \u2014 light show"
    total = len(states) if ids is None else len([i for i in states if i in ids])
    looks = {st.effect for st in lit if st.mode == "effect"}
    look = ""
    if len(looks) == 1 and all(st.mode == "effect" for st in lit):     # (one look on all of them: say which)
        found = effects.EFFECTS.get(next(iter(looks)))
        look = f"{found.name} \u00b7 " if found else ""
    return f"{APP_NAME} \u2014 {look}{len(lit)} of {total} lights on"


# What holds the lights to something right now, one short line each, under the first line of the
# tooltip. Clock times, not "12 min left": the tooltip is only drawn again when the lights change,
# so a countdown would go stale.
AUTO_LINES = {"scene": "Your OBS scene look", "live": "You're live: your on air look", "call": "In a call: your call look",
              "cs2": "CS2 look", "lol": "League of Legends look", "dota": "Dota 2 look",
              "rl": "Rocket League look", "racing": "Rev lights for your race", "elite": "Elite Dangerous look", "wt": "War Thunder look", "game": "Game look",
              "video": "Movie look", "music": "Music look"}
TIP_MAX = 127            # Windows cuts a tray tooltip at 127 characters (and pystray refuses longer)


def _clock(at: float) -> str:
    return time.strftime("%H:%M", time.localtime(at))


def tray_lines(m, ids=None) -> list[str]:
    """The lines under the first: an automatic look that's on (or paused), a focus or sleep timer,
    the night limit, a Windows prompt OpenRGB waits for, and lights that don't answer. `m` is the manager."""
    out = []
    active = m.automations.active or ""
    if active.startswith("app:"):
        out.append(f"Your look for {active[4:]}")
    elif active == "scene":
        name = getattr(getattr(m, "obs", None), "scene", lambda: "")()
        out.append(f"Your look for the OBS scene {name}" if isinstance(name, str) and name else AUTO_LINES[active])
    elif active in AUTO_LINES:
        out.append(AUTO_LINES[active])
    paused = m.automations.paused_until()
    if paused:
        out.append(f"Automatic looks paused until {_clock(paused)}")
    focus = m.focus.describe() if m.focus.active else None
    if focus:
        out.append(("Focus" if focus["phase"] == "work" else "Break") + f" until {_clock(focus['at'])}")
    for item in ((getattr(m, "countdown", None) and m.countdown.describe()) or {}).get("items", []):
        out.append(f"Countdown {item['name']} is done" if item["state"] == "ringing" else f"Countdown {item['name']} until {_clock(item['at'])}")
    breathe = getattr(m, "breathe", None)
    breathing = breathe.describe() if breathe is not None and breathe.active else None    # (it may have ended just now: then None)
    if breathing and breathing.get("at"):
        out.append(f"Breathing until {_clock(breathing['at'])}")
    if m.sleep.active:
        out.append(f"Sleep timer: lights off at {_clock(m.sleep.until)}")
    busy = getattr(m, "busy", None)
    if busy is not None and busy.wanted() and busy.state()[0] == "busy":
        out.append(busy.line())
    alerts = getattr(m, "soundalerts", None)
    if alerts is not None and alerts.enabled():
        out.append(alerts.tip())
    clapping = getattr(m, "clap", None)
    if clapping is not None and clapping.enabled():
        out.append(clapping.tip())
    quiet = getattr(m, "quiet", None)
    if quiet is not None and quiet.active():
        out.append(quiet.tip())
    if m.night.applied is not None:
        out.append(f"Night limit: at most {m.night.applied}%")
    easing = getattr(m, "battery", None)
    if easing is not None and easing.applied is not None:
        out.append("On battery: PC lights off" if easing.applied == 0 else f"On battery: PC lights at most {easing.applied}%")
    gone = [i for i in (m.visible_ids() if ids is None else ids) if i in m.devices and not m.devices[i].online]
    if getattr(getattr(m, "openrgb", None), "status", "") == "asking":
        out.append("PC lights wait for your Yes on a Windows prompt")
    if gone:
        out.append(f"{len(gone)} light{'s' if len(gone) > 1 else ''} not answering")
    return out


def _units(text: str) -> int:
    """How long Windows counts a text: in UTF-16 units (an emoji is two, so 127 characters can be too long)."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _cut(text: str, room: int) -> str:
    """The start of the text that fits in `room` units, never half an emoji."""
    out, used = [], 0
    for ch in text:
        width = 2 if ord(ch) > 0xFFFF else 1
        if used + width > room:
            break
        out.append(ch)
        used += width
    return "".join(out)


def _label(name: str) -> str:
    """A name as a menu entry: Windows reads a single & as the mark of a shortcut letter."""
    return name.replace("&", "&&")


def _step_text(verb: str, steps) -> str:
    """"Undo Preset Focus": the word and what the first of these steps was ("Undo" alone when there is
    no step, or it has no words of its own)."""
    what = steps[0]["what"] if steps else ""
    if not what or what == "A change":
        return verb
    if _units(what) > UNDO_WORDS:
        what = _cut(what, UNDO_WORDS - 1).rstrip() + "\u2026"
    return f"{verb} {_label(what)}"


def tooltip(title: str, lines) -> str:
    """The first line and as many of the others as fit in what Windows shows."""
    out = _cut(title, TIP_MAX)
    for line in lines:
        if _units(out) + 1 + _units(line) > TIP_MAX:
            break
        out += "\n" + line
    return out


class LookUpdater:
    """Keeps the tray icon in step with the lights, but only when the look really changes and at
    most once a second (a change that comes too soon is applied a moment later)."""

    def __init__(self, compute, apply, clock=time.monotonic, schedule=None, interval: float = ICON_INTERVAL):
        self.compute = compute        # () -> (look, title)
        self.apply = apply            # (look, title) -> None
        self.clock = clock
        self.schedule = schedule or self._timer
        self.interval = interval
        self.shown = None             # (look, title) on the icon now
        self.last = None              # when it last changed
        self.pending = False
        self.lock = threading.Lock()

    @staticmethod
    def _timer(delay, fn):
        t = threading.Timer(delay, fn)
        t.daemon = True
        t.start()

    def poke(self) -> None:
        """Call this on every change of the lights; it decides if the icon needs a new look."""
        try:
            now_look = self.compute()   # (outside our lock: it takes the manager's)
        except Exception:
            log.exception("tray icon: could not read the lights")
            return
        with self.lock:
            if now_look == self.shown:
                return
            wait = 0.0 if self.last is None else self.last + self.interval - self.clock()
            if wait > 0:
                if not self.pending:
                    self.pending = True
                    self.schedule(wait, self._later)
                return
            self._show(now_look)

    def _later(self) -> None:
        with self.lock:
            self.pending = False
        self.poke()

    def _show(self, look) -> None:
        self.shown = look
        self.last = self.clock()
        try:
            self.apply(*look)
        except Exception:
            log.exception("tray icon: could not draw the new icon")


class Tray:
    def __init__(self, app):
        self.app = app
        self.icon = pystray.Icon(APP_NAME, icon_image(64), APP_NAME, menu=Menu(self._items))
        self.looks = LookUpdater(self._current_look, self._set_look)
        self.looks.shown = ("rainbow", APP_NAME)   # (what the icon starts as)
        # The icon is worked out and drawn on its own thread: never on the one that just changed
        # the lights (a new color takes a moment to draw, and a slider drag mustn't wait for it).
        self._look_due = threading.Event()
        self._look_stop = threading.Event()
        self._menu_open = False                 # (the menu is on screen: nobody may build another one now)
        self._building = threading.Lock()       # (one thread at a time builds the menu)
        self._fresh_when_opened()

    def _fresh_when_opened(self) -> None:
        """pystray shows the menu it built last. Build it again just before it opens, so the ticks and
        times are those of now."""
        handlers = getattr(self.icon, "_message_handlers", {})
        notify = handlers.get(win32.WM_NOTIFY)
        if notify is None:                # (another pystray than the one this was made for: the menu refresh() built opens)
            log.warning("tray menu: can't build it when it opens")
            return

        def on_notify(wparam, lparam):
            if lparam != win32.WM_RBUTTONUP:
                return notify(wparam, lparam)
            self._rebuild()
            self._menu_open = True
            try:
                return notify(wparam, lparam)          # (comes back when the menu is closed)
            finally:
                self._menu_open = False
        handlers[win32.WM_NOTIFY] = on_notify

    def _rebuild(self) -> None:
        """This is the tray's thread, which never waits: while the manager is busy or refresh() is building, the menu
        that was built last opens. (What the menu reads takes no lock but the manager's.)"""
        lock = self.app.manager.lock
        if not self._building.acquire(blocking=False):
            return
        try:
            if not lock.acquire(blocking=False):
                return
            try:
                self.icon.update_menu()
            except Exception:                 # (the last menu is better than none)
                log.exception("tray menu: could not build it")
            finally:
                lock.release()
        finally:
            self._building.release()

    def _item(self, text, action=None, **kwargs):
        """A menu entry. What its click changes in the lights is logged as done from the tray."""
        if callable(action) and not isinstance(action, Menu):
            action = self._from_tray(action)
        return MenuItem(text, action, **kwargs)

    def _from_tray(self, action):
        """The same action, run as "Tray" for the log of changes (with as many arguments as pystray
        wants to give it: 0, 1 or 2)."""
        m = self.app.manager
        try:
            n = action.__code__.co_argcount - (1 if inspect.ismethod(action) else 0)
        except AttributeError:
            n = 0

        def run0():
            with m.cause("Tray"):
                return action()

        def run1(icon):
            with m.cause("Tray"):
                return action(icon)

        def run2(icon, item):
            with m.cause("Tray"):
                return action(icon, item)
        return run0 if n <= 0 else run1 if n == 1 else run2

    def _items(self):
        """A short menu: what runs now (each with its Stop) on top, the everyday things, then "More" for the rest."""
        m = self.app.manager
        yield self._item(f"Open {APP_NAME}", lambda: self.app.show_window_soon(), default=True)
        until = m.automations.paused_until()
        yield from self._running_items(until)
        yield Menu.SEPARATOR
        yield self._item("All lights on", lambda: (m.remember("All on"), m.set_power_all(True)))
        yield self._item("All lights off", lambda: (m.remember("All off"), m.set_power_all(False)))
        lights = list(self._light_items())
        if lights:
            yield self._item("Lights", Menu(*lights))
        presets = m.preset_names()
        if presets:
            yield self._item("Presets", Menu(*self._preset_items(presets)))
        yield self._item("Timers", Menu(*self._timer_items()))
        if not m.show_running():
            yield self._item("Start the light show", self._toggle_show)
        yield self._item("Brightness", Menu(*self._brightness_items()), enabled=lambda item: bool(m.brightness_on()))
        yield self._item("More", Menu(*self._more_items(until)))
        history = m.undo_history()
        yield self._item(_step_text("Undo", history["steps"]), lambda: m.undo(), enabled=lambda item: m.can_undo())
        yield self._item(_step_text("Redo", history["redo"]), lambda: m.redo(), visible=lambda item: m.can_redo())
        yield Menu.SEPARATOR
        yield self._item("Quit", lambda: self.app.quit())

    def _running_items(self, paused_until):
        """A Stop for each thing that runs now. A countdown that rings comes first."""
        m = self.app.manager
        countdowns = m.countdown.listed()
        for number, name, ringing, _ in countdowns:
            if ringing:
                yield self._item(f"Done with {_label(name)}", self._countdown_stop(number))
        if m.show_running():
            yield self._item("Stop the light show", self._toggle_show)
        if m.focus.active:
            yield self._item("Stop focus timer", lambda: m.focus.cancel())
        for number, name, ringing, at in countdowns:
            if not ringing:
                yield self._item(f"Stop {_label(name)} (until {_clock(at)})", self._countdown_stop(number))
        if m.breathe.active:
            yield self._item("Stop breathing exercise", lambda: m.breathe.cancel())
        if m.sleep.active:
            yield self._item(f"Stop sleep timer (off at {_clock(m.sleep.until)})", lambda: m.sleep.cancel())
        if m.cycle.active:
            yield self._item("Stop presets in turn", lambda: m.cycle.cancel())
        if m.wallpaper.active:
            yield self._item("Stop following my wallpaper", lambda: m.wallpaper.cancel())
        if paused_until:
            yield self._item(f"Automatic looks paused until {_clock(paused_until)}: resume",
                             lambda: m.automations.resume())

    def _light_items(self):
        """The Lights submenu: a line for each group and then each light, ticked when it is on; a click
        switches it over, as the same click on Home does."""
        m = self.app.manager
        groups = [g for g in m.groups_info() if g["lights"]]     # (one with no lights now has no entry)
        sides = len(m.groups_present()) == len(SIDES)
        if sides:       # (with one of the two, All lights on and off say it already)
            for side, label in SIDES:
                yield self._switch_item(label, m.group_any_on(side), self._side_action(side),
                                        bool(m.targets(self._side_ids(side))))
        for group in groups:                                     # your own groups
            name = group["name"]
            yield self._switch_item(_label(name), m.custom_any_on(name), self._my_group_action(name),
                                    bool(m.targets(m.group_lights(name))))
        shown = [m.devices[i] for i in m.visible_ids()]
        if not shown or len(shown) > SINGLE_LIGHTS:
            return
        if sides or groups:
            yield Menu.SEPARATOR
        for dev in sorted(shown, key=lambda d: d.name.casefold()):
            state = m.states.get(dev.id)
            reachable = dev.online and getattr(dev, "paired", True) is not False
            yield self._switch_item(_label(dev.name), bool(reachable and state and state.on),
                                    self._light_action(dev.id), bool(reachable and state))

    def _switch_item(self, text: str, on: bool, action, enabled: bool):
        return self._item(text, action, checked=lambda item: on, enabled=enabled)

    def _side_ids(self, side: str) -> list[str]:
        """The lights Home shows under "In your PC" ("pc") or "In your room" ("room")."""
        m = self.app.manager
        return [i for i in m.visible_ids() if (m.devices[i].group == "pc") == (side == "pc")]

    def _side_action(self, side: str):
        """Home's power button of that section: off when one of its lights is on, else on."""
        m = self.app.manager

        def run():
            on = not m.group_any_on(side)
            ids = self._side_ids(side)
            if not m.targets(ids):
                return                           # (they went away, or are left alone, since the menu was built)
            if len(ids) > 1:                     # (as api.update: one light's own switch is no step of Undo)
                m.remember(m.describe_change(ids, {"on": on}))
            m.set_power_group(side, on)
        return run

    def _my_group_action(self, name: str):
        m = self.app.manager

        def run():
            try:
                m.set_group_power(name, not m.custom_any_on(name))      # (remembers the lights first: Undo covers it)
            except ValueError:
                pass                             # the group went away or lost its lights since the menu was built
        return run

    def _light_action(self, dev_id: str):
        """One light on or off, as its own switch on Home does it (also a light you leave alone)."""
        m = self.app.manager

        def run():
            state = m.states.get(dev_id)
            if dev_id in m.devices and state:
                m.update([dev_id], {"on": not state.on}, by_hand=True)
        return run

    def _timer_items(self):
        """Home's Timers menu: the same four, in the same order. What runs has its Stop on top of the menu,
        so it isn't here (a second countdown can still be started)."""
        m = self.app.manager
        if not m.focus.active:
            yield self._item("Focus timer", self._focus_start)
        yield self._item("Countdown", Menu(*self._countdown_items()))
        if not m.breathe.active:
            yield self._item("Breathe", Menu(*self._breathe_items()))
        if not m.sleep.active:
            yield self._item("Sleep timer", Menu(*self._sleep_items()))

    def _preset_items(self, names: list[str]):
        """The Presets submenu: the (up to 6) presets you used last, then the rest by group (Yours, Lighting,
        Moves to the music) as submenus. Up to 8 presets, or all in one group: one flat list. The active one is checked wherever it shows."""
        m = self.app.manager
        active = m.config["settings"].get("active_preset", "")

        def entry(name):
            return self._item(_label(name), self._preset_action(name), radio=True,
                              checked=lambda item, n=name: n == active)
        previews = {p["name"]: p for p in m.preset_previews()}
        groups: dict[str, list[str]] = {}
        for name in names:
            groups.setdefault(preset_group(previews.get(name, {})), []).append(name)
        if len(names) <= FLAT_PRESETS or len(groups) < 2:
            yield from (entry(n) for n in names)
            return
        known = set(names)
        recent = list(dict.fromkeys(n for n in (m.config["settings"].get("recent_presets") or []) if n in known))
        recent = recent[:m.RECENT_PRESETS]
        if recent:
            yield from (entry(n) for n in recent)
            yield Menu.SEPARATOR
        for title in (YOURS_GROUP, LIGHTING_GROUP, MUSIC_GROUP):
            if groups.get(title):
                yield self._item(f"{title} ({len(groups[title])})", Menu(*(entry(n) for n in groups[title])))

    def _toggle_show(self) -> None:
        m = self.app.manager
        m.remember("Light show off" if m.show_running() else "Light show on")
        m.toggle_show()

    def _more_items(self, paused_until):
        """What is not for every day."""
        m = self.app.manager
        yield self._item("Color && looks", Menu(*self._quick_items()))
        if m.busy.wanted():                  # (only once a light or a key is chosen for it)
            yield self._item("Busy", Menu(*self._busy_items()))
        if not paused_until:
            yield self._item("Pause automatic looks", Menu(
                self._item("For an hour", lambda: m.automations.pause(60)),
                self._item("For 3 hours", lambda: m.automations.pause(180)),
                self._item("Until tomorrow", lambda: m.automations.pause("tomorrow"))))
        yield Menu.SEPARATOR
        yield self._item(f"Restart {APP_NAME}", lambda: self.app.restart())

    def _brightness_items(self):
        m = self.app.manager
        for value in (100, 75, 50, 25, 10):
            yield self._item(f"{value}%", self._brightness_action(value), radio=True,
                             checked=lambda item, v=value: m.brightness_on() == (v,))

    def _brightness_action(self, value: int):
        m = self.app.manager
        return lambda: (m.remember(f"Brightness {value}%"), m.set_brightness_on(value))

    def _sleep_items(self):
        for minutes in CHOICES:
            label = {60: "1 hour", 90: "1½ hours"}.get(minutes, f"{minutes} minutes")
            yield self._item(f"Fade out in {label}", self._sleep_action(minutes))

    def _sleep_action(self, minutes: int):
        def start():
            try:
                self.app.manager.sleep.start(minutes)
            except ValueError:
                pass   # no lights on: nothing to fade
        return start

    def _busy_items(self):
        """"I'm busy", for half an hour, for an hour, and while you are busy "I'm free" (busy.py)."""
        yield self._item("I'm busy", self._busy_action(None))
        yield self._item("Busy for 30 minutes", self._busy_action(30))
        yield self._item("Busy for an hour", self._busy_action(60))
        if self.app.manager.busy.state()[0] == "busy":
            yield self._item("I'm free", lambda: self._say_free())

    def _busy_action(self, minutes):
        def start():
            try:
                self.app.manager.busy.busy(minutes)
            except ValueError:
                pass   # no light chosen for it any more since the menu was built
        return start

    def _say_free(self) -> None:
        try:
            self.app.manager.busy.free()
        except ValueError:
            pass

    def _countdown_items(self):
        """A kitchen timer in light: 5, 10, 15 or 30 minutes (the lights pulse orange when it ends). The Stop
        of each one that exists is on top of the menu."""
        m = self.app.manager
        for minutes in (5, 10, 15, 30):
            yield self._item(f"{minutes} minutes", self._countdown_start(minutes),
                             enabled=lambda item: len(m.countdown.signature()) < MAX_COUNTDOWNS)

    def _countdown_stop(self, number: int):
        m = self.app.manager
        return lambda: m.countdown.cancel(number)

    def _countdown_start(self, minutes: int):
        def start():
            try:
                self.app.manager.countdown.start(minutes)
            except ValueError:
                pass   # three already run: the entries are greyed out, this is a click that came in between
        return start

    def _focus_start(self) -> None:
        """The focus timer with the choice you made last time."""
        m = self.app.manager
        try:
            with m.remembered("Focus timer"):
                m.focus.start_last()
        except ValueError:
            pass   # no lights on: nothing to show a break with

    def _breathe_items(self):
        """The three patterns, each for the length you chose last time (and its color and lights)."""
        last = self.app.manager.breathe.last()
        for key, pattern in PATTERNS.items():
            yield self._item(f"{pattern.name}, {last['minutes']} min", self._breathe_start(key))

    def _breathe_start(self, key: str):
        def start():
            m = self.app.manager
            c = m.breathe.last()
            try:
                with m.remembered("Breathing exercise"):
                    m.breathe.start(key, c["minutes"], c["color"], c["group"])
            except ValueError:
                pass   # no lights on: nothing to breathe with
        return start

    def _quick_items(self):
        for name, color in QUICK_COLORS:
            yield self._item(name, self._quick_action({"mode": "color", "color": color}, f"Color {name}"))
        yield Menu.SEPARATOR
        for name, effect in QUICK_LOOKS:
            yield self._item(name, self._quick_action({"mode": "effect", "effect": effect}, f"Look {name}"))

    def _quick_action(self, patch: dict, words: str = "A look"):
        m = self.app.manager
        return lambda: (m.remember(words), m.quick_look(patch))

    def _preset_action(self, name: str):
        m = self.app.manager
        return lambda: (m.remember(f"Preset {name}"), m.apply_preset(name))  # pystray wants 0-2 positional args

    def start(self) -> None:
        threading.Thread(target=self.icon.run, name="tray", daemon=True).start()
        threading.Thread(target=self._look_worker, name="tray-icon", daemon=True).start()

    def _look_worker(self) -> None:
        while not self._look_stop.is_set():
            self._look_due.wait()
            self._look_due.clear()
            if not self._look_stop.is_set():
                self.looks.poke()

    def _current_look(self):
        m = self.app.manager
        with m.lock:
            ids = {i for i in m.visible_ids() if m.devices[i].online}
            states = {i: m.states[i] for i in ids if i in m.states}
            look, title = tray_look(states), tray_title(states)
        try:
            lines = tray_lines(m)
        except Exception:                 # (a line less is better than no icon)
            log.exception("tray icon: could not read what's on")
            lines = []
        return look, tooltip(title, lines)

    def _set_look(self, look, title) -> None:
        if look == "off":
            image = icon_image(64, off=True)
        elif look == "rainbow":
            image = icon_image(64)
        else:
            image = icon_image(64, tint=look)
        self.icon.icon = image
        self.icon.title = title

    def refresh_look(self) -> None:
        self._look_due.set()          # (the tray-icon thread does the rest)

    def refresh(self) -> None:
        if self._menu_open:               # (building one takes the menu on screen away; the next time it opens it is new anyway)
            return
        with self._building:
            try:
                self.icon.update_menu()
            except Exception:
                pass

    def stop(self) -> None:
        self._look_stop.set()
        self._look_due.set()
        try:
            self.icon.stop()
        except Exception:
            pass
