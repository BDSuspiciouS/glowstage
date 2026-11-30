"""The color of the program in front, for the "The app you're in" look: only while a light shows it.

Discord's blurple while you chat, Spotify's green, VS Code's blue. When you switch programs the color
glides to the new one over about a second: calm, no flashing.

Which program: the window in front (automations.py finds its program), asked about four times a
second at most, and only while some light shows the look. Glowstage's own window, the taskbar, the
desktop and the lock screen keep the color the lights had (the look doesn't flicker to "nothing").

Which color:
  1. a table of well-known programs (attention.py's colors and more below);
  2. any other program: the main color of its own icon (read from the exe, only the icon, nothing is
     sent anywhere): the most common saturated hue, lifted to a usable brightness. Grey icons give
     a neutral warm white. Or, if you'd rather, one color you pick ("app_color_other" = "color").
The icon is read on a thread of its own and remembered: in memory, and in a small file in the data
folder (200 programs at most, a program that was updated is read again). Until it is known the lights
keep the color they had.

Everything that touches Windows (the window in front, the icon, the name) is passed in, so the
tests give `AppColor` their own readers; the picking and the glide are plain Python and numpy.
"""

from __future__ import annotations

import colorsys
import ctypes
import json
import logging
import os
import re
import threading
from ctypes import wintypes as w

import numpy as np

from .attention import PROGRAMS
from .colors import hex_to_rgb, kelvin_to_rgb
from .paths import DATA_DIR

log = logging.getLogger(__name__)

POLL = 0.25            # seconds between two looks at the window in front
GLIDE = 1.0            # seconds a change of program takes
CACHE_FILE = DATA_DIR / "app_colors.json"
CACHE_MAX = 200        # programs remembered in the file
NEUTRAL = "#e6dccb"    # a grey icon (or none to read): a calm warm white
START = "#" + "".join("%02x" % round(v * 0.55) for v in kelvin_to_rgb(2700))   # before any program is known

# Other well-known programs: exe -> (name, color). attention.py's programs come first.
_MORE = {
    "spotify.exe": ("Spotify", "#1db954"),
    "code.exe": ("VS Code", "#2f80ed"),
    "devenv.exe": ("Visual Studio", "#9c5cff"),
    "chrome.exe": ("Chrome", "#4285f4"),
    "msedge.exe": ("Edge", "#0f9d58"),
    "firefox.exe": ("Firefox", "#ff7139"),
    "brave.exe": ("Brave", "#fb542b"),
    "opera.exe": ("Opera", "#ff1b2d"),
    "vivaldi.exe": ("Vivaldi", "#ef3939"),
    "photoshop.exe": ("Photoshop", "#31a8ff"),
    "lightroom.exe": ("Lightroom", "#31a8ff"),
    "illustrator.exe": ("Illustrator", "#ff9a00"),
    "afterfx.exe": ("After Effects", "#9999ff"),
    "adobe premiere pro.exe": ("Premiere Pro", "#9999ff"),
    "indesign.exe": ("InDesign", "#ff3366"),
    "obs64.exe": ("OBS Studio", "#a8a8ff"),
    "explorer.exe": ("File Explorer", "#f0e4d2"),
    "winword.exe": ("Word", "#3b7ddd"),
    "excel.exe": ("Excel", "#21a366"),
    "powerpnt.exe": ("PowerPoint", "#e8532f"),
    "onenote.exe": ("OneNote", "#a855f7"),
    "vlc.exe": ("VLC", "#ff8800"),
    "blender.exe": ("Blender", "#ea7600"),
    "figma.exe": ("Figma", "#f24e1e"),
    "battle.net.exe": ("Battle.net", "#00aeff"),
    "idea64.exe": ("IntelliJ IDEA", "#fe315d"),
    "pycharm64.exe": ("PyCharm", "#21d789"),
    "webstorm64.exe": ("WebStorm", "#07c3f2"),
}
TABLE: dict[str, tuple[str, str]] = {exe: (name, color) for name, exes, color in PROGRAMS for exe in exes}
TABLE.update(_MORE)

# The windows that keep the last color: Glowstage itself, and the parts of Windows around the programs.
IGNORED_EXES = {"glowstage.exe", "lockapp.exe", "logonui.exe", "searchhost.exe", "searchapp.exe",
                "shellexperiencehost.exe", "startmenuexperiencehost.exe", "textinputhost.exe",
                "applicationframehost.exe", "dwm.exe"}
SHELL_CLASSES = {"shell_traywnd", "shell_secondarytraywnd", "progman", "workerw", "notifyiconoverflowwindow",
                 "toplevelwindowforoverflowxamlisland", "xamlexplorerhostislandwindow"}


def ignored(exe: str, window_class: str = "", pid: int = 0, own_pid: int = 0) -> bool:
    """A window whose program doesn't change the color: Glowstage's own, the taskbar and desktop, the lock screen."""
    exe, cls = (exe or "").lower(), (window_class or "").lower()
    if not exe or (own_pid and pid == own_pid) or exe in IGNORED_EXES:
        return True
    return exe == "explorer.exe" and cls in SHELL_CLASSES


def clean_pick(value) -> str:
    """The one color you pick, #rrggbb (a sensible blue when it isn't one)."""
    value = str(value or "").strip().lower()
    return value if re.fullmatch(r"#[0-9a-f]{6}", value) else "#3a6bff"


def clean_other(value) -> str:
    """What other programs get: "icon" (their icon's color) or "color" (the one you pick)."""
    return "color" if value == "color" else "icon"


def _hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(v)))) for v in rgb[:3])


# ---- the main color of an icon -----------------------------------------------------------------

BINS = 24              # the hue wheel in 15 degree steps


def pick_color(rgba) -> str | None:
    """The most characteristic color of an icon ((height, width, 4) bytes, red green blue alpha), as
    #rrggbb, or None when it has none (a grey icon, a white one, nothing drawn). Transparent, near
    black, near white and grey pixels are left out; of the rest the most common hue wins (a coarse
    histogram, each pixel weighing by how saturated and bright it is), and its color is lifted to a
    brightness that lights well."""
    a = np.asarray(rgba)
    if a.ndim != 3 or a.shape[2] < 4 or a.size == 0:
        return None
    px = a.reshape(-1, a.shape[2])[:, :4].astype(np.float32)
    px = px[px[:, 3] >= 128]
    if not len(px):
        return None
    rgb = px[:, :3] / 255.0
    mx, mn = rgb.max(axis=1), rgb.min(axis=1)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0.0)
    keep = (mx >= 0.18) & (sat >= 0.25)
    if keep.sum() < max(6, 0.015 * len(px)):      # (a few stray pixels of anti-aliasing aren't a color)
        return None
    rgb, mx, mn, sat = rgb[keep], mx[keep], mn[keep], sat[keep]
    d = np.maximum(mx - mn, 1e-6)
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    hue = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) / 6.0
    bins = np.minimum((hue * BINS).astype(int), BINS - 1)
    weight = sat * mx
    hist = np.bincount(bins, weights=weight, minlength=BINS)
    smooth = hist + 0.5 * (np.roll(hist, 1) + np.roll(hist, -1))    # (a hue that straddles two bins still wins)
    sel = bins == int(smooth.argmax())
    mean = (rgb[sel] * weight[sel, None]).sum(axis=0) / max(weight[sel].sum(), 1e-6)
    h, s, v = colorsys.rgb_to_hsv(*mean)
    return _hex([c * 255 for c in colorsys.hsv_to_rgb(h, max(s, 0.55), max(v, 0.9))])


# ---- what Windows says (never reached by the tests) ---------------------------------------------

def foreground_window() -> tuple[str, str, int] | None:
    """(the program's path, the window's class, its process) for the window in front; None when there
    is none (the lock screen, the moment between two windows)."""
    from .automations import _process_path
    u32 = ctypes.WinDLL("user32")
    u32.GetForegroundWindow.restype = w.HWND
    hwnd = u32.GetForegroundWindow()
    if not hwnd:
        return None
    cls = ctypes.create_unicode_buffer(256)
    u32.GetClassNameW(w.HWND(hwnd), cls, 256)
    pid = w.DWORD()
    u32.GetWindowThreadProcessId(w.HWND(hwnd), ctypes.byref(pid))
    return _process_path(hwnd), cls.value, pid.value


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD),
                ("biBitCount", w.WORD), ("biCompression", w.DWORD), ("biSizeImage", w.DWORD),
                ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD),
                ("biClrImportant", w.DWORD)]


class _BitmapObject(ctypes.Structure):
    _fields_ = [("bmType", w.LONG), ("bmWidth", w.LONG), ("bmHeight", w.LONG), ("bmWidthBytes", w.LONG),
                ("bmPlanes", w.WORD), ("bmBitsPixel", w.WORD), ("bmBits", ctypes.c_void_p)]


class _IconInfo(ctypes.Structure):
    _fields_ = [("fIcon", w.BOOL), ("xHotspot", w.DWORD), ("yHotspot", w.DWORD),
                ("hbmMask", ctypes.c_void_p), ("hbmColor", ctypes.c_void_p)]


def _bits(gdi, dc, bitmap, width: int, height: int) -> np.ndarray:
    """A bitmap as (height, width, 4) bytes (blue, green, red, unused), top row first."""
    info = _BitmapInfo()
    info.biSize = ctypes.sizeof(_BitmapInfo)
    info.biWidth, info.biHeight, info.biPlanes, info.biBitCount = width, -height, 1, 32
    buf = ctypes.create_string_buffer(width * height * 4)
    if not gdi.GetDIBits(dc, bitmap, 0, height, buf, ctypes.byref(info), 0):
        raise OSError("GetDIBits failed")
    return np.frombuffer(buf.raw, np.uint8).reshape(height, width, 4).copy()


def read_icon(path: str) -> np.ndarray | None:
    """The program's own icon (its first, 32 pixels) as (height, width, 4) bytes, red green blue
    alpha; None when it has none. Only reads the icon out of the file."""
    shell, u32, gdi = ctypes.WinDLL("shell32"), ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
    shell.ExtractIconExW.argtypes = [w.LPCWSTR, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p),
                                     ctypes.POINTER(ctypes.c_void_p), w.UINT]
    shell.ExtractIconExW.restype = w.UINT
    u32.GetDC.restype, u32.GetDC.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    u32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    u32.GetIconInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(_IconInfo)]
    u32.DestroyIcon.argtypes = [ctypes.c_void_p]
    gdi.GetObjectW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    gdi.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, w.UINT, w.UINT, ctypes.c_void_p,
                              ctypes.c_void_p, w.UINT]
    gdi.DeleteObject.argtypes = [ctypes.c_void_p]
    large = ctypes.c_void_p()
    if shell.ExtractIconExW(path, 0, ctypes.byref(large), None, 1) < 1 or not large.value:
        return None
    ii, dc = _IconInfo(), u32.GetDC(None)
    try:
        if not u32.GetIconInfo(large, ctypes.byref(ii)):
            return None
        try:
            if not ii.hbmColor:      # (a black-and-white icon has only its mask: that still has to be let go, below)
                return None
            bm = _BitmapObject()
            gdi.GetObjectW(ii.hbmColor, ctypes.sizeof(bm), ctypes.byref(bm))
            width, height = bm.bmWidth, bm.bmHeight
            if not (0 < width <= 512 and 0 < height <= 512):
                return None
            color = _bits(gdi, dc, ii.hbmColor, width, height)
            alpha = color[:, :, 3]
            if not alpha.any():      # an older icon, without an alpha channel: its mask says what is drawn
                if ii.hbmMask:
                    alpha = np.where(_bits(gdi, dc, ii.hbmMask, width, height)[:, :, 0] == 0, 255, 0).astype(np.uint8)
                else:
                    alpha = np.full((height, width), 255, np.uint8)
            return np.dstack([color[:, :, 2], color[:, :, 1], color[:, :, 0], alpha])
        finally:
            if ii.hbmColor:
                gdi.DeleteObject(ii.hbmColor)
            if ii.hbmMask:
                gdi.DeleteObject(ii.hbmMask)
    finally:
        u32.ReleaseDC(None, dc)
        u32.DestroyIcon(large)


def program_name(path: str) -> str:
    """What the program calls itself ("Adobe Photoshop 2025"), or its file name."""
    from .automations import _file_description, _nice
    exe = os.path.basename(path).lower()
    try:
        return _file_description(path) or _nice(exe)
    except Exception:
        return _nice(exe)


# ---- the color to show -------------------------------------------------------------------------

class AppColor:
    def __init__(self, settings, foreground=foreground_window, icon=read_icon, name=program_name,
                 cache_file=CACHE_FILE, own_pid: int | None = None):
        self._settings = settings                   # () -> the settings dict ("app_color_other", "app_color_pick")
        self._foreground = foreground               # () -> (path, window class, pid) or None
        self._icon = icon                           # path -> (h, w, 4) bytes or None
        self._name = name                           # path -> the program's name
        self._cache_file = cache_file               # None: remember nothing on disk (tests)
        self._own = os.getpid() if own_pid is None else own_pid
        self._lock = threading.Lock()
        self._colors: dict[str, str] = {}           # program (path and date, lower case) -> #rrggbb from its icon, newest last
        self._names: dict[str, str] = {}
        self._failed: set[str] = set()              # programs whose icon couldn't be read: neutral for this run, never saved
        self._loaded = False
        self._thread: threading.Thread | None = None
        self._polled = -1e9
        self._seen: tuple[str, str, str] | None = None   # (path, option, pick) the target is about
        self._from: tuple[float, float, float] = tuple(float(v) for v in hex_to_rgb(START))
        self._to: tuple[float, float, float] = self._from
        self._t0 = -1e9
        self._what = ""                             # the name of the program the color is of
        self.asked = 0                              # icons read (for the tests)

    # -- settings

    def other(self) -> str:
        return clean_other((self._settings() or {}).get("app_color_other"))

    def pick(self) -> str:
        return clean_pick((self._settings() or {}).get("app_color_pick"))

    # -- the file

    def _load(self) -> None:
        self._loaded = True
        if not self._cache_file:
            return
        try:
            with open(self._cache_file, encoding="utf-8") as f:
                items = json.load(f).get("items", {})
        except (OSError, ValueError, AttributeError):
            return
        for key, entry in (items.items() if isinstance(items, dict) else ()):
            if isinstance(entry, dict) and isinstance(entry.get("c"), str) and re.fullmatch(r"#[0-9a-f]{6}", entry["c"]):
                self._colors[str(key)] = entry["c"]
                self._names[str(key)] = str(entry.get("n") or "")[:80]
        self._trim()

    def _trim(self) -> None:
        while len(self._colors) > CACHE_MAX:
            old = next(iter(self._colors))
            self._colors.pop(old)
            self._names.pop(old, None)

    def _save(self) -> None:
        if not self._cache_file:
            return
        data = {"v": 1, "items": {k: {"c": c, "n": self._names.get(k, "")} for k, c in self._colors.items()
                                  if k not in self._failed}}
        try:
            os.makedirs(os.path.dirname(self._cache_file), exist_ok=True)
            tmp = f"{self._cache_file}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self._cache_file)
        except OSError as e:
            log.info("Couldn't save the program colors: %s", e)

    @staticmethod
    def _key(path: str) -> str:
        """The program's path with when it was last changed: an updated program gets its icon read again."""
        try:
            return f"{path.lower()}|{int(os.stat(path).st_mtime)}"
        except OSError:
            return path.lower()

    # -- the window in front

    def _look(self, now: float) -> None:
        got = self._foreground()
        if not got:
            return
        path, cls, pid = got
        exe = os.path.basename(path or "").lower()
        if not path or ignored(exe, cls, pid, self._own):
            return
        other, pick = self.other(), self.pick()
        known = TABLE.get(exe)
        if known:
            self._aim(now, known[1], known[0], (path, "", ""))
            return
        key = self._key(path)
        with self._lock:
            if not self._loaded:
                self._load()
            name, color = self._names.get(key), self._colors.get(key)
        if other == "color":
            if name is None:
                self._start(key, path, False)
            else:
                self._aim(now, pick, name, (path, other, pick))
        elif color is None:
            self._start(key, path, True)
        else:
            self._aim(now, color, name or "", (path, other, pick))

    def _aim(self, now: float, color: str, name: str, seen) -> None:
        if seen == self._seen:
            return
        self._from, self._t0 = self._shown(now), now      # (from wherever a glide in progress has got to)
        self._to = tuple(float(v) for v in hex_to_rgb(color))
        self._seen, self._what = seen, name

    def _start(self, key: str, path: str, icon: bool) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._read, args=(key, path, icon), name="app-color", daemon=True)
            self._thread.start()

    def _read(self, key: str, path: str, icon: bool) -> None:
        name, color, failed = "", None, False
        try:
            name = self._name(path) or ""
        except Exception as e:
            log.info("No name for %s: %s", path, e)
        if icon:
            try:
                self.asked += 1
                color = pick_color(self._icon(path))
            except Exception as e:      # (no icon, an odd file: the neutral color, for this run)
                log.info("No icon color for %s: %s", path, e)
                failed = True
        with self._lock:
            self._names[key] = name or os.path.basename(path)
            if icon:
                self._colors.pop(key, None)
                self._colors[key] = color or NEUTRAL
                self._failed.discard(key)
                if failed:
                    self._failed.add(key)
                self._trim()
                self._failed &= self._colors.keys()
                if not failed:
                    self._save()

    def wait(self, timeout: float = 5.0) -> None:
        """Until the icon being read is done (for the tests)."""
        t = self._thread
        if t is not None:
            t.join(timeout)

    # -- the color

    def _shown(self, now: float) -> tuple[float, float, float]:
        k = (now - self._t0) / GLIDE
        if k >= 1:
            return self._to
        k = max(0.0, k)
        k = k * k * (3 - 2 * k)       # (slow at both ends)
        return tuple(a + (b - a) * k for a, b in zip(self._from, self._to))

    def request(self, now: float) -> dict:
        """{"rgb": (r, g, b), "name": the program}: the color to show now. Called by the engine each
        frame while a light shows the look, which is the only thing that makes it look at the window
        in front (four times a second at the most)."""
        if now - self._polled >= POLL:
            self._polled = now
            try:
                self._look(now)
            except Exception as e:
                log.info("Couldn't tell which program is in front: %s", e)
        return {"rgb": tuple(int(round(v)) for v in self._shown(now)), "name": self._what}

    def describe(self) -> dict:
        """What the look's options show: the program and its color now, and the choice for other programs."""
        return {"name": self._what, "color": _hex(self._to) if self._seen else "", "other": self.other(),
                "pick": self.pick()}
