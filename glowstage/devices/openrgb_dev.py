"""PC components (motherboard, RAM, fan/AIO hubs, peripherals) through OpenRGB's SDK server.

The provider keeps one TCP connection to OpenRGB on 127.0.0.1:6742, starts the bundled
portable OpenRGB in headless server mode when nothing is listening, and reconnects if
OpenRGB restarts. All devices share the provider's lock because they share the socket.
"""

from __future__ import annotations

import ctypes
import errno
import logging
import os
import re
import socket
import subprocess
import threading
import time
import winreg
from collections import Counter
from pathlib import Path

from .. import lightsplan, servicelink, winutil
from ..colors import RGB, hex_to_rgb, rgb_to_hex, scale
from ..paths import APP_NAME, DATA_DIR, INSTALL_DIR, SETUP_INSTALLED
from . import openrgb_install as installer
from ..state import LightState
from . import commander_core
from .base import Device

log = logging.getLogger(__name__)

_OPENRGB_NAMES = ("OpenRGBClient", "ModeColors", "OpenRGBDisconnected", "RGBColor")


def _load_openrgb() -> None:
    """The OpenRGB library (about 45 ms to import) loads when a light or a connection first needs it, so
    a start without OpenRGB running skips it. Its names land here as module attributes (a patch that set
    one first keeps it)."""
    if all(name in globals() for name in _OPENRGB_NAMES):
        return
    import openrgb
    from openrgb import utils
    for name, source in (("OpenRGBClient", openrgb), ("ModeColors", utils),
                         ("OpenRGBDisconnected", utils), ("RGBColor", utils)):
        globals().setdefault(name, getattr(source, name))


def __getattr__(name: str):      # (module.OpenRGBClient and the rest, for whoever asks before anything loaded them)
    if name in _OPENRGB_NAMES:
        _load_openrgb()
        return globals()[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# OpenRGB next to the app (a source checkout's tools folder), or the copy the app downloaded.
BUNDLED_DIRS = [INSTALL_DIR / "tools" / "OpenRGB", DATA_DIR / "OpenRGB"]


def bundled_exe() -> Path | None:
    """The portable OpenRGB the app manages (looked up each time: it may have just been downloaded)."""
    for folder in BUNDLED_DIRS:
        found = sorted(folder.glob("**/OpenRGB.exe")) if folder.is_dir() else []
        if found:
            return found[0]
    return None


INSTALLED_EXE = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "OpenRGB" / "OpenRGB.exe"
FIND_EVERY = 60.0       # seconds the window's answer to "where is OpenRGB.exe" is kept (see OpenRGBProvider.found)
# Protocol 3 skips the plugin-list request, which OpenRGB 1.x never answers in --server mode.
PROTOCOL_VERSION = 3
CLIENT_NAME = APP_NAME
NON_EFFECT_MODES = {"direct", "custom", "off"}
COMMANDER_CORE = "Corsair Commander Core"     # OpenRGB's name for it (the XT is a different device)


DEFAULT_PORT = 6742
WSAEACCES, WSAEADDRINUSE = 10013, 10048
# Where to look when Windows keeps OpenRGB's port for itself: right next to it first, then far away
# (Windows keeps ports in blocks of about a hundred, so a neighbour may be gone as well).
SPARE_PORTS = tuple(range(1, 31)) + tuple(range(1000, 30001, 1000))

ASKING = ("Windows asks whether OpenRGB may start as administrator. Choose Yes on that prompt: "
          "if you don't see it, it waits behind a blinking shield on the taskbar.")
GETTING_READY = "Getting OpenRGB ready…"
DECLINED = ("OpenRGB didn't start: the Windows prompt got a No. Press Restart as administrator to be asked again, "
            "or Restart normally to start it without the RAM lighting.")


def port_state(port: int) -> str:
    """"free" (nothing has it: OpenRGB can open it), "taken" (another program listens on it) or
    "blocked" (Windows keeps it for itself: after a restart Hyper-V, WSL or Docker may reserve
    blocks of ports, see `netsh int ipv4 show excludedportrange protocol=tcp`, and then no program
    can open one). Opened for a moment and closed: only asked while OpenRGB isn't running."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", socket.SO_REUSEADDR), 1)
        s.bind(("127.0.0.1", int(port)))
        return "free"
    except OSError as e:
        return "taken" if getattr(e, "winerror", None) == WSAEADDRINUSE or e.errno == errno.EADDRINUSE else "blocked"
    finally:
        s.close()


def pick_port(home: int, state=port_state) -> int:
    """`home` when OpenRGB can open it, otherwise the first spare port that is free; `home` again
    when none is (then OpenRGB says why itself)."""
    if state(home) == "free":
        return home
    for step in SPARE_PORTS:
        port = home + step
        if port < 65536 and state(port) == "free":
            return port
    return home


def openrgb_running() -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq OpenRGB.exe", "/NH", "/FO", "CSV"],
                             capture_output=True, text=True, timeout=10,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
    except subprocess.TimeoutExpired:
        return False        # (tasklist doesn't answer: "don't know" counts as not running, and the thread goes on)
    return "openrgb.exe" in (out or "").lower()


def pawnio_installed() -> bool:
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services\PawnIO"))
        return True
    except OSError:
        return False


DESK_ITEMS = {"KEYBOARD", "MOUSEMAT", "MOUSE", "HEADSET_STAND", "HEADSET", "KEYPAD"}


class OpenRGBDevice(Device):
    kind = "openrgb"
    group = "pc"
    fades = True                 # local and quick: a new look glides in (manager.DeviceWorker)
    hardware_brightness = False
    # OpenRGB's Commander Core driver drops frames that arrive within 33 ms of the previous
    # one, so stay a little under 30 fps to keep effects smooth instead of stuttering.
    max_fps = 25

    def __init__(self, provider: "OpenRGBProvider", key: str, dev):
        _load_openrgb()
        # "Corsair Commander Core" -> "Commander Core": the vendor is noise on a fader label.
        vendor = (dev.metadata.vendor or "").strip()
        short = dev.name[len(vendor):].strip() if vendor and dev.name.lower().startswith(vendor.lower() + " ") else dev.name
        super().__init__(key, short)
        self.lock = provider.lock
        self.reported_name = short
        self.parent_key = key                       # the OpenRGB device this light belongs to
        self.detected: dict[str, int | None] = {}   # zone name -> LEDs the hardware reports (None = empty)
        self._last_colors: list[RGB] | None = None  # what this light was last sent, per LED (None: nothing yet, or a hardware effect)
        self.bind(dev)

    def _count(self, dev) -> int:
        return len(dev.leds)

    def bind(self, dev) -> None:
        self._dev = dev
        self.pixel_count = self._count(dev)
        self.online = True
        self.error = None
        self._direct = False

    def _ensure_direct(self) -> None:
        if not self._direct:
            self._dev.set_custom_mode()
            self._direct = True

    def _fill(self, rgb: RGB) -> None:
        self._ensure_direct()
        if self.pixel_count:
            self._dev.set_colors([RGBColor(*rgb)] * self.pixel_count, fast=True)
            self._last_colors = [rgb] * self.pixel_count

    def show_color(self, rgb: RGB, state: LightState) -> None:
        self._fill(scale(rgb, state.brightness / 100))

    def power_off(self) -> None:
        self._fill((0, 0, 0))

    def begin_stream(self, state: LightState) -> None:
        self._ensure_direct()

    def send_frame(self, colors: list[RGB]) -> None:
        if self.pixel_count and len(colors) == self.pixel_count:
            self._dev.set_colors([RGBColor(*c) for c in colors], fast=True)
            self._last_colors = list(colors)

    def show_native(self, state: LightState) -> None:
        mode = next((m for m in self._dev.modes if m.name == state.native), None)
        if mode is None:
            return self.show_color(self.balanced(hex_to_rgb(state.color)), state)   # (the mode is gone: a plain color, balanced)
        if mode.speed_min is not None and mode.speed_max is not None:
            mode.speed = round(mode.speed_min + (mode.speed_max - mode.speed_min) * state.speed / 100)
        if mode.color_mode == ModeColors.MODE_SPECIFIC and mode.colors_max:
            picks = [RGBColor(*hex_to_rgb(state.color)), RGBColor(*hex_to_rgb(state.color2))]
            mode.colors = (picks * mode.colors_max)[:max(mode.colors_min or 1, min(2, mode.colors_max))]
        self._dev.set_mode(mode)
        self._direct = False
        self._last_colors = None

    def native_effects(self) -> list[dict]:
        return [{"id": m.name, "name": m.name} for m in self._dev.modes if m.name.lower() not in NON_EFFECT_MODES]

    def desk_item(self) -> str:
        kind = getattr(getattr(self._dev, "type", None), "name", "")
        return kind if kind in DESK_ITEMS and not getattr(self, "zone_names", None) else ""

    def plan_key(self) -> str:
        """This light's controller as Glowstage Service knows it (lightsplan.plan_key): the same for every light on it."""
        return lightsplan.plan_key(self._dev.name, getattr(self._dev.metadata, "location", ""))

    def _own_leds(self) -> list[int]:
        """The positions in the controller's LED list that this light drives."""
        return list(range(len(self._dev.leds)))

    @staticmethod
    def controller_colors(lights: list["OpenRGBDevice"]) -> list[tuple[int, int, int]] | None:
        """The last colors, one per LED, of the controller these lights (all of one controller) drive between them.
        None when one of them has none to tell (never lit by Glowstage, or showing a hardware effect). An LED no
        light drives keeps what OpenRGB reported for it."""
        dev = lights[0]._dev
        out: list = [None] * len(dev.leds)
        for light in lights:
            own, last = light._own_leds(), light._last_colors
            if last is None or len(last) != len(own):
                return None
            for i, c in zip(own, last):
                if 0 <= i < len(out):
                    out[i] = (int(c[0]), int(c[1]), int(c[2]))
        known = list(getattr(dev, "colors", None) or [])
        return [c if c is not None else ((known[i].red, known[i].green, known[i].blue) if i < len(known) else (0, 0, 0))
                for i, c in enumerate(out)]

    def zones(self) -> list[dict]:
        return [
            {"index": i, "name": z.name, "leds": len(z.leds), "min": z.leds_min, "max": z.leds_max,
             "resizable": z.leds_min != z.leds_max,
             "detected": self.detected[z.name] if z.name in self.detected else -1}   # -1 = unknown
            for i, z in enumerate(self._dev.data.zones)
        ]

    def resize_zone(self, index: int, size: int) -> None:
        with self.lock:
            self._dev.zones[index].resize(size)
            self.pixel_count = self._count(self._dev)
            self._direct = False

    def read_state(self) -> dict | None:
        lit = [c for c in self._dev.colors if (c.red, c.green, c.blue) != (0, 0, 0)]
        if not self._dev.colors:
            return None
        if not lit:
            return {"on": False}
        return {"on": True, "color": rgb_to_hex((lit[0].red, lit[0].green, lit[0].blue))}

    def extra_info(self) -> dict:
        kind = self._dev.type.name.replace("_", " ").title()
        return {"label": f"{kind} · {self.pixel_count} LEDs", "deviceType": self._dev.type.name,
                "vendor": self._dev.metadata.vendor, "zones": self.zones()}


class OpenRGBZoneDevice(OpenRGBDevice):
    """Some zones of an OpenRGB device as a light of their own, e.g. one motherboard ARGB
    header with a fan chain on it, so the pump and each fan chain get their own fader."""

    def __init__(self, provider: "OpenRGBProvider", key: str, parent_key: str, dev, zone_names: list[str], name: str):
        self.zone_names = zone_names
        super().__init__(provider, key, dev)
        self.parent_key = parent_key
        self.name = self.reported_name = name

    def _own(self, dev=None) -> list:
        return [z for z in (dev or self._dev).zones if z.name in self.zone_names]

    @property
    def fixture(self) -> dict | None:
        """ARGB headers here drive chains of 8-LED fans (Corsair RS120) and the 8-LED pump: rings
        the light show can spin."""
        if (self.zone_names and all(z.upper().startswith("ARGB") for z in self.zone_names)
                and self.pixel_count and self.pixel_count % 8 == 0 and self.pixel_count <= 64):
            return {"ring": 8}
        return None

    def _count(self, dev) -> int:
        return sum(len(z.leds) for z in self._own(dev))

    def _own_leds(self) -> list[int]:
        return [led.id for z in self._own() for led in z.leds]

    def _fill(self, rgb: RGB) -> None:
        self._ensure_direct()
        for z in self._own():
            if z.leds:
                z.set_colors([RGBColor(*rgb)] * len(z.leds), fast=True)
        self._last_colors = [rgb] * self.pixel_count

    def send_frame(self, colors: list[RGB]) -> None:
        if len(colors) != self.pixel_count:
            return
        start = 0
        for z in self._own():
            n = len(z.leds)
            if n:
                z.set_colors([RGBColor(*c) for c in colors[start:start + n]], fast=True)
            start += n
        self._last_colors = list(colors)

    def native_effects(self) -> list[dict]:
        return []  # hardware modes run on the whole board, not on one header

    def zones(self) -> list[dict]:
        return [z for z in super().zones() if z["name"] in self.zone_names]

    def read_state(self) -> dict | None:
        colors = [c for z in self._own() for c in z.colors]
        if not colors:
            return None
        lit = [c for c in colors if (c.red, c.green, c.blue) != (0, 0, 0)]
        return {"on": True, "color": rgb_to_hex((lit[0].red, lit[0].green, lit[0].blue))} if lit else {"on": False}

    def extra_info(self) -> dict:
        info = super().extra_info()
        info["label"] = f"{', '.join(self.zone_names)} · {self.pixel_count} LEDs"
        return info


def split_plan(dev) -> list[tuple[str, str, list[str]]]:
    """Motherboards: each addressable (resizable) header becomes its own light and the fixed
    onboard LEDs share one. Other devices stay whole. Returns (key suffix, name, zone names)."""
    if dev.type.name != "MOTHERBOARD":
        return []
    zones = dev.data.zones
    headers = [z.name for z in zones if z.leds_min != z.leds_max]
    if not headers:
        return []
    parts = []
    for name in headers:
        number = re.search(r"(\d+)$", name)
        parts.append((name, f"ARGB header {number.group(1)}" if number else name, [name]))
    onboard = [z.name for z in zones if z.leds_min == z.leds_max]
    if onboard:
        parts.append(("onboard", "Motherboard", onboard))
    return parts


class OpenRGBProvider:
    def __init__(self, settings: dict, on_change, save=None):
        self.settings = settings            # live reference to config["openrgb"]
        self.on_change = on_change          # called with no args when the device list changes
        self.save = save or (lambda: None)  # writes the settings to disk soon (a port it moved to)
        self.lock = threading.RLock()
        self.client: OpenRGBClient | None = None
        self.devices: dict[str, OpenRGBDevice] = {}
        self.status = "starting"
        self.message = ""
        self.launched = False
        self.launched_elevated = False
        self._tries = 0                     # launches since the last connection (the back-off below)
        self._retry_at = 0.0                # when to start OpenRGB again if it still isn't connected (monotonic; 0 = never)
        self._prompted = False              # the last start needed a Windows prompt (then it isn't tried again by itself)
        self.port_note = ""                 # why OpenRGB uses another port than its own, when it does
        self._found: tuple[float, tuple, Path | None, bool] = (-1e9, (), None, False)   # (when, what it depended on, exe, bundled)
        self._finding = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = threading.Thread(target=self._run, name="openrgb", daemon=True)

    # ---- lifecycle ---------------------------------------------------------------

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        with self.lock:
            if self.client:
                try:
                    self.client.disconnect()
                except Exception:
                    pass

    def exe_path(self) -> Path | None:
        custom = self.settings.get("path")
        for candidate in (Path(custom) if custom else None, bundled_exe(), INSTALLED_EXE):
            if candidate and candidate.is_file():
                return candidate
        return self._service_exe()

    @staticmethod
    def _service_exe() -> Path | None:
        """Installed by the setup, with Glowstage Service running and no OpenRGB of its own: the one the service
        keeps in Program Files. It may not be there yet: the service gets it the first time it starts it."""
        if SETUP_INSTALLED and servicelink.available():
            return winutil.SECURE_OPENRGB_DIR / "OpenRGB.exe"
        return None

    @staticmethod
    def _services_copy(exe: Path) -> bool:
        try:
            return exe.parent.resolve() == winutil.SECURE_OPENRGB_DIR.resolve()
        except OSError:
            return False

    def found(self) -> tuple[Path | None, bool]:
        """Where OpenRGB.exe is and whether it's the app's own copy, for the window, which asks
        every second. Searching the folders each time made it wait for the disk: a folder on a
        disk that spun down, or one a virus scanner is busy with, can take seconds to answer. So
        the answer is kept, and looked up again in the background once a minute; right away when
        what it depends on changed (a path you set, a download that finished)."""
        key = (self.settings.get("path") or "", installer.describe().get("state"))
        at, was, exe, bundled = self._found
        if key != was:
            self._find(key)
        elif time.monotonic() - at > FIND_EVERY and not self._finding.locked():
            threading.Thread(target=self._find, args=(key,), name="find-openrgb", daemon=True).start()
        return self._found[2], self._found[3]

    def _find(self, key: tuple) -> None:
        with self._finding:
            exe = self.exe_path()
            self._found = (time.monotonic(), key, exe, exe is not None and exe == bundled_exe())

    @staticmethod
    def _args(exe: Path, port) -> list[str]:
        args = ["--server", "--server-port", str(port)]
        if exe == bundled_exe():
            args.append("--localconfig")
        return args

    def launch(self, elevated: bool = False) -> None:
        exe = self.exe_path()
        if not exe:
            raise FileNotFoundError("OpenRGB isn't installed yet. Press Get OpenRGB under Setup, PC lighting.")
        if not openrgb_running():
            self._choose_port()      # (an OpenRGB that runs already keeps the port it has)
            self._detect_fan_leds()  # only safe while OpenRGB isn't talking to the controller
        port = self.port
        args = self._args(exe, port)
        if self._services_copy(exe) and servicelink.available():
            elevated = True         # (the service's OpenRGB only ever runs through the service, as SYSTEM)
        self._prompted = False
        if elevated:
            self._launch_elevated(exe, args, port)
        else:
            subprocess.Popen(
                [str(exe), *args], cwd=str(exe.parent),
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        self.launched, self.launched_elevated = True, elevated
        if not getattr(self, "_prompted", False):
            # (an OpenRGB that started and went before we connected is started again later, but only the ways
            # that need no Windows prompt: the service, the scheduled task, a plain start. A prompt every few
            # minutes for an OpenRGB that keeps stopping would be worse than the lights staying off.)
            self._plan_retry(45)
        self.status, self.message = "launching", "Starting OpenRGB and detecting devices..."
        self._wake.set()

    RETRY_AFTER = (30, 60, 120, 300)        # seconds between launches that don't end in a connection; then every 5 minutes

    def _plan_retry(self, after: float = 0.0) -> None:
        """OpenRGB didn't start, or started and went again before we connected: try once more later, a bit
        slower each time. (Not for a UAC prompt that was cancelled: that one sets launched and no time.)"""
        wait = self.RETRY_AFTER[min(self._tries, len(self.RETRY_AFTER) - 1)]
        self._tries += 1
        self._retry_at = time.monotonic() + after + wait

    def _retry_due(self) -> bool:
        return bool(self._retry_at) and time.monotonic() >= self._retry_at

    def _choose_port(self) -> None:
        """Right before OpenRGB starts: can it open its port? After a restart Windows may keep a
        block of ports for itself (Hyper-V, WSL, Docker), and when OpenRGB's port is in it, OpenRGB
        stops at once and every PC light is gone. Then it gets a free port next to it instead, and
        back to its own when Windows lets go of that again (each start looks anew)."""
        home, was = self.home_port, self.port
        port = pick_port(home)
        self.port_note = ""
        if port == home:
            if self.settings.pop("moved_port", None) is not None:
                log.info("OpenRGB: back on its own port %d", home)
                self.save()
            return
        if port != was:
            log.info("OpenRGB: port %d can't be opened (Windows keeps it, or another program has it); using %d", home, port)
        self.settings["moved_port"] = {"from": home, "to": port}
        self.save()
        self.port_note = (f"Windows keeps port {home} for itself since it started, so OpenRGB uses port {port} for now."
                          if port_state(home) == "blocked" else
                          f"Another program uses port {home}, so OpenRGB uses port {port} for now.")

    TASK_ARGS = ["--server", "--server-port", winutil.PORT_ARG, "--localconfig"]

    def _launch_elevated(self, exe: Path, args: list[str], port: int) -> None:
        """Start OpenRGB as administrator through the scheduled task, registering it first if
        needed (the only time Windows asks). Falls back to a plain UAC prompt.

        The task runs a copy of this OpenRGB in Program Files, out of reach of other programs (see
        winutil.create_openrgb_task), with its settings next to it and the port filled in at each
        start. A task from before ran OpenRGB where any program could change it, and a copy older than
        the OpenRGB here is out of date: either is registered again, which is one prompt.

        With Glowstage Service (the setup installs it) the app's own OpenRGB is started by the service
        instead: no task, no prompt. Any trouble there goes on to the task and the prompt below."""
        if self._managed(exe) and servicelink.available() and self._start_by_service(port):
            return
        if self._services_copy(exe) and SETUP_INSTALLED:
            # (no task or prompt for the service's own copy: it may not even be there yet)
            raise OSError(f"Glowstage Service couldn't start OpenRGB: {servicelink.last_error() or 'it isn’t running'}")
        if winutil.openrgb_task_current(exe):
            if winutil.run_openrgb_task(port):
                return
        else:
            self._asking()
            made = winutil.create_openrgb_task(exe, self.TASK_ARGS)
            if made is None:
                raise PermissionError(DECLINED)    # (one "No" is enough: no second prompt right after it)
            if made and winutil.run_openrgb_task(port):
                return
        self._asking()
        params = winutil.task_arguments(args)
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", str(exe), params, str(exe.parent), 0)
        if rc <= 32:
            raise PermissionError(DECLINED)

    @staticmethod
    def _managed(exe: Path) -> bool:
        """The OpenRGB the app downloaded itself (the pinned one the service knows how to get), or the service's
        own copy; not one the user picked or installed: that one keeps the task and the prompt."""
        try:
            return (exe.resolve().is_relative_to(installer.TARGET.resolve())
                    or OpenRGBProvider._services_copy(exe))
        except OSError:
            return False

    def _start_by_service(self, port: int) -> bool:
        """Ask Glowstage Service to start OpenRGB with administrator rights. The first time it downloads
        OpenRGB into a folder of its own, which takes a while, so the window says what it waits for."""
        self.status, self.message = "launching", GETTING_READY
        self.on_change()
        if servicelink.openrgb_start(port) is not None:
            return True
        log.warning("OpenRGB: Glowstage Service couldn't start it (%s)", servicelink.last_error())
        return False

    def _asking(self) -> None:
        """A Windows prompt is about to open, and this thread waits until it is answered: maybe for
        hours, when it opened while nobody looked (a prompt from a program in the background waits
        behind a blinking shield on the taskbar). Say so, or the PC's lights just seem gone."""
        self._prompted = True       # (a start that needed a prompt is never tried again by itself: launch)
        self.status, self.message = "asking", ASKING
        self.on_change()

    def restart(self, elevated: bool) -> None:
        self.kill()
        time.sleep(1.0)
        self.launch(elevated)

    def kill(self) -> None:
        with self.lock:
            if self.client:
                try:
                    self.client.disconnect()
                except Exception:
                    pass
                self.client = None
            for dev in self.devices.values():
                dev.online = False
        if servicelink.available():
            servicelink.openrgb_stop()      # (the service started it as SYSTEM: a normal taskkill can't end that one)
        try:
            subprocess.run(["taskkill", "/IM", "OpenRGB.exe", "/F"], capture_output=True, timeout=10,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired:
            log.warning("OpenRGB: taskkill didn't answer in time")
        if openrgb_running() and winutil.openrgb_task_command() is not None:
            winutil.end_openrgb_task()  # started through our task: stopping it needs no prompt
            for _ in range(20):
                if not openrgb_running():
                    break
                time.sleep(0.25)
        if openrgb_running():
            # An OpenRGB started as administrator can only be stopped with administrator rights.
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "taskkill.exe", "/IM OpenRGB.exe /F", None, 0)
            if rc <= 32:
                self.status, self.message = "error", "OpenRGB runs as administrator; stopping it was cancelled."
                self.on_change()
                raise PermissionError(self.message)
            for _ in range(20):
                if not openrgb_running():
                    break
                time.sleep(0.25)
        self.status, self.message = "stopped", "OpenRGB stopped"
        self.on_change()

    def _detect_fan_leds(self) -> None:
        try:
            counts = commander_core.detect()
        except Exception as e:
            log.warning("Commander Core detection failed: %s", e)
            return
        if counts:
            log.info("Commander Core reports LEDs: %s", counts)
            self.settings["commander_core_leds"] = counts

    def _detected_sizes(self, dev: "OpenRGBDevice") -> dict[str, int | None]:
        """Zone name -> LED count reported by the hardware, for devices we can ask."""
        counts = self.settings.get("commander_core_leds")
        if dev._dev.name != COMMANDER_CORE or not counts:
            return {}
        return {f"Corsair Fan Header {i + 1}": n for i, n in enumerate(counts.get("ports", []))}

    @property
    def home_port(self) -> int:
        """The port OpenRGB is meant to use (yours to set in the settings file)."""
        try:
            return int(self.settings.get("port") or DEFAULT_PORT)
        except (TypeError, ValueError):
            return DEFAULT_PORT

    @property
    def port(self) -> int:
        """The port OpenRGB uses now: its own, or the one it moved to (_choose_port). Kept in the
        settings, so after Glowstage restarts it finds an OpenRGB that still runs on it."""
        moved = self.settings.get("moved_port")
        if isinstance(moved, dict) and moved.get("from") == self.home_port and isinstance(moved.get("to"), int):
            return moved["to"]
        return self.home_port

    # ---- connection loop -----------------------------------------------------------

    def _run(self) -> None:
        launch_deadline = 0.0
        while not self._stop.is_set():
            try:
                if self.client is None:
                    if self._try_connect():
                        launch_deadline = 0.0
                    elif (self.settings.get("auto_launch", True) and (not self.launched or self._retry_due())
                          and self.exe_path()):
                        self._retry_at = 0.0
                        try:
                            self.launch(bool(self.settings.get("elevated")))
                        except Exception as e:
                            self.status, self.message = "error", str(e)
                            self.launched = True  # don't retry a cancelled UAC prompt in a loop
                            if not isinstance(e, PermissionError):
                                self._plan_retry()      # (the service couldn't start it yet, say: later, slower each time)
                        launch_deadline = time.monotonic() + 45
                    elif not launch_deadline or time.monotonic() > launch_deadline:
                        if self.status != "error":
                            self.status = "offline"
                            self.message = ("OpenRGB isn't running." if self.exe_path()
                                            else "OpenRGB isn't installed yet.")
                else:
                    self._health_check()
            except Exception:
                # (anything unexpected, while building the devices or in the manager's callback: never the end
                # of this thread, which is what keeps the PC's lights connected. The next round tries again.)
                log.exception("OpenRGB: a round of the connection failed")
            # OpenRGB opens its server before detection finishes, so poll quickly until devices show up.
            self._wake.wait(2.0 if self.client is None else 1.0 if not self.devices else 5.0)
            self._wake.clear()

    def _try_connect(self) -> bool:
        # The port it moved to first, then its own: an OpenRGB you started yourself listens there.
        _load_openrgb()
        client = None
        for port in dict.fromkeys((self.port, self.home_port)):
            try:
                client = OpenRGBClient("127.0.0.1", port, CLIENT_NAME, protocol_version=PROTOCOL_VERSION)
                break
            except (OSError, OpenRGBDisconnected):
                continue
            except Exception as e:  # parsing errors from unexpected server data
                self.status, self.message = "error", f"OpenRGB error: {e}"
                return False
        if client is None:
            return False
        with self.lock:
            self.client = client
            self._sync_devices()
        self._tries, self._retry_at = 0, 0.0
        self.status = "connected"
        self.message = f"Connected · {len(self.devices)} devices" if self.devices else "Connected · detecting devices..."
        self.on_change()
        return True

    def _health_check(self) -> None:
        try:
            with self.lock:
                before = self._signature()
                self.client.comms.requestDeviceNum()  # also drains DEVICE_LIST_UPDATED notifications
                changed = self._signature() != before
                if changed:
                    self._sync_devices()
            if changed:
                self.message = f"Connected · {len(self.devices)} devices"
                self.on_change()
        except Exception:
            self.mark_disconnected()

    def mark_disconnected(self) -> None:
        with self.lock:
            if self.client:
                try:
                    self.client.disconnect()
                except Exception:
                    pass
            self.client = None
            for dev in self.devices.values():
                dev.online = False
                dev.streaming = False
        self.status, self.message = "offline", "Lost connection to OpenRGB, reconnecting..."
        self.launched = False  # allow an automatic relaunch
        self.on_change()

    def _signature(self) -> list:
        return [(id(d), d.name, d.metadata.location) if d else None for d in self.client.devices]

    def _sync_devices(self) -> None:
        devs = [d for d in self.client.devices if d is not None]
        counts = Counter(d.name for d in devs)
        seen = set()
        for d in devs:
            key = "openrgb:" + (d.name if counts[d.name] == 1 else f"{d.name}@{d.metadata.location}")
            parts = split_plan(d)
            for suffix, label, zone_names in parts or [(None, None, None)]:
                k = f"{key}#{suffix}" if suffix else key
                seen.add(k)
                if k in self.devices:
                    self.devices[k].bind(d)
                elif suffix:
                    self.devices[k] = OpenRGBZoneDevice(self, k, key, d, zone_names, label)
                else:
                    self.devices[k] = OpenRGBDevice(self, k, d)
                self._apply_saved_zone_sizes(self.devices[k])
        for key, dev in self.devices.items():
            if key not in seen:
                dev.online = False

    def _apply_saved_zone_sizes(self, dev: OpenRGBDevice) -> None:
        """Size resizable zones: a size set in Settings wins, otherwise what the hardware reports."""
        saved = self.settings.get("zone_sizes", {}).get(dev.parent_key, {})
        dev.detected = self._detected_sizes(dev)
        for zone in dev.zones():
            want = saved.get(zone["name"])
            if want is None and zone["name"] in dev.detected:
                want = dev.detected[zone["name"]] or 0
            if zone["resizable"] and want is not None and want != zone["leds"] and zone["min"] <= want <= zone["max"]:
                try:
                    dev.resize_zone(zone["index"], int(want))
                except Exception as e:
                    log.warning("Resizing %s/%s failed: %s", dev.name, zone["name"], e)

    def save_zone_size(self, dev_id: str, index: int, size: int) -> None:
        dev = self.devices[dev_id]
        zone = next((z for z in dev.zones() if z["index"] == index), None)
        if zone is None:
            raise ValueError("That light has no such zone")
        size = max(zone["min"], min(zone["max"], int(size)))
        dev.resize_zone(index, size)
        self.settings.setdefault("zone_sizes", {}).setdefault(dev.parent_key, {})[zone["name"]] = size

    def describe(self) -> dict:
        exe, bundled = self.found()
        return {
            "status": self.status,
            "message": self.message,
            "path": str(exe) if exe else "",
            "bundled": bundled,
            "install": installer.describe(),
            "elevated": self.launched_elevated or bool(self.settings.get("elevated")),
            "pawnio": pawnio_installed(),
            "autoLaunch": bool(self.settings.get("auto_launch", True)),
            "port": self.port,
            "portNote": "" if self.port == self.home_port else (
                self.port_note or f"OpenRGB uses port {self.port}: its own port, {self.home_port}, couldn't be opened when it started."),
        }
