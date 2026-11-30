r"""Is a camera or microphone in use? (Setup → Automatic → "On a call", automations.py)

Windows keeps a list of the apps that use the camera and the microphone, under
HKCU\Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\webcam (and
\microphone). Store apps have a subkey of their own; other programs sit under "NonPackaged", one
subkey per program with "#" for "\" in its path. An app uses the device right now when its
LastUsedTimeStart is set and its LastUsedTimeStop is 0.

An app that crashes while it has the microphone open never writes its LastUsedTimeStop, so that entry
says "in use" for good. So an entry only counts while its program is really running: a desktop app by
its exe path, a Store app by its package folder. A Store app's processes can't always be matched (a
helper process, one Windows won't let us look at), so for those a start more than 12 hours ago with
no process to match is stale too; a real call that long is rare, and it counts again as soon as the
app is seen running.

Glowstage only reads those two numbers per app, never what the camera or microphone picks up.
"""

from __future__ import annotations

import ctypes
import logging
import ntpath
import time
import winreg
from ctypes import wintypes as w

log = logging.getLogger(__name__)

BASE = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"
DEVICES = {"webcam": "camera", "microphone": "microphone"}
IGNORED = ("glowstage",)    # our own window (a speech test, say) is not a call
STALE_HOURS = 12            # a Store app that started this long ago, with no process to match, isn't on a call
FILETIME_EPOCH = 116444736000000000     # 1601 to 1970, in the 100 ns steps of a Windows FILETIME


class _Entry(ctypes.Structure):
    _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", w.DWORD), ("cntThreads", w.DWORD),
                ("th32ParentProcessID", w.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", w.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


class Processes:
    """What runs now, looked up only when an entry needs it and then kept for this one poll. Tests give
    in_use() a stand-in with the same two methods. When Windows won't give the list, everything
    counts as running (a real call is never dropped for a failed look)."""

    def __init__(self):
        self._list: list[tuple[int, str]] | None = None
        self._failed = False
        self._paths: dict[int, str] = {}

    def _all(self) -> list[tuple[int, str]]:
        if self._list is None:
            try:
                self._list = self._snapshot()
            except Exception as e:
                log.debug("Couldn't read the process list: %s", e)
                self._list, self._failed = [], True
        return self._list

    @staticmethod
    def _snapshot() -> list[tuple[int, str]]:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateToolhelp32Snapshot.restype = w.HANDLE
        k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
        k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(_Entry)]
        k.CloseHandle.argtypes = [w.HANDLE]
        snap = k.CreateToolhelp32Snapshot(0x2, 0)       # TH32CS_SNAPPROCESS
        if not snap or snap == w.HANDLE(-1).value:
            raise OSError("The process list can't be read")
        out = []
        try:
            entry = _Entry()
            entry.dwSize = ctypes.sizeof(entry)
            ok = k.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                out.append((int(entry.th32ProcessID), str(entry.szExeFile).lower()))
                ok = k.Process32NextW(snap, ctypes.byref(entry))
        finally:
            k.CloseHandle(snap)
        return out

    def _path(self, pid: int) -> str:
        """The exe path of a process ("" when Windows won't say: an elevated or protected one)."""
        if pid not in self._paths:
            path = ""
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.restype = w.HANDLE
            k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
            k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
            k.CloseHandle.argtypes = [w.HANDLE]
            handle = k.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
            if handle:
                try:
                    buf, size = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
                    if k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                        path = buf.value
                finally:
                    k.CloseHandle(handle)
            self._paths[pid] = ntpath.normcase(path)
        return self._paths[pid]

    def exe_running(self, path: str) -> bool:
        """Is a program with this exe path running? One Windows won't let us look at counts as a yes."""
        pids = [pid for pid, name in self._all() if name == ntpath.basename(path).lower()]
        if self._failed:
            return True
        return any(not self._path(pid) or self._path(pid) == ntpath.normcase(path) for pid in pids)

    def package_running(self, family: str) -> bool:
        """Is a Store app of this package family running? (its files sit in a WindowsApps folder named Name_version_arch__publisher)"""
        name, _, publisher = family.partition("_")
        if self._failed or not publisher:
            return True
        head, tail = f"{name}_".lower(), f"_{publisher}".lower()
        for pid, _exe in self._all():
            parts = self._path(pid).split("\\")
            if "windowsapps" in parts and any(p.startswith(head) and p.endswith(tail) for p in parts):
                return True
        return False


class Registry:
    """Reads the registry (read-only). Tests give in_use() a stand-in with the same two methods."""

    def subkeys(self, path: str) -> list[str]:
        """The names under HKCU\\path ([] if it isn't there)."""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                return [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]
        except OSError:
            return []

    def value(self, path: str, name: str) -> int | None:
        """A number under HKCU\\path (None if it isn't there)."""
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                return int(winreg.QueryValueEx(key, name)[0])
        except (OSError, TypeError, ValueError):
            return None


def _app_name(key: str) -> str:
    """"C:#Program Files#Zoom#bin#Zoom.exe" -> "Zoom.exe"; "Microsoft.WindowsCamera_8wekyb3d8bbwe" -> "Microsoft.WindowsCamera"."""
    if "#" in key or key.lower().endswith(".exe"):
        return key.replace("#", "\\").rsplit("\\", 1)[-1]
    return key.split("_", 1)[0]


def _using(reg, path: str) -> bool:
    return bool(reg.value(path, "LastUsedTimeStart")) and not reg.value(path, "LastUsedTimeStop")


def _alive(reg, procs, key: str, path: str, now: float) -> bool:
    """An entry that says "in use" while its app is gone (it crashed with the device open) isn't a call."""
    if "#" in key or key.lower().endswith(".exe"):
        return procs.exe_running(key.replace("#", "\\"))
    if procs.package_running(key):
        return True
    start = reg.value(path, "LastUsedTimeStart") or 0
    return (now * 1e7 + FILETIME_EPOCH - start) < STALE_HOURS * 3600 * 1e7


def in_use(reg=None, procs=None, now: float | None = None) -> dict[str, list[str]]:
    """{"camera": ["Zoom.exe"], "microphone": [...]} for what's in use now; {} if nothing is.
    Never raises: a missing key is normal (nothing has used that device yet)."""
    reg = reg or Registry()
    procs = procs or Processes()        # (one list of what runs for the whole poll, looked up on first need)
    now = time.time() if now is None else now
    found: dict[str, list[str]] = {}
    for cap, device in DEVICES.items():
        base = f"{BASE}\\{cap}"
        try:
            keys = [(k, f"{base}\\{k}") for k in reg.subkeys(base) if k != "NonPackaged"]
            keys += [(k, f"{base}\\NonPackaged\\{k}") for k in reg.subkeys(f"{base}\\NonPackaged")]
            names = sorted({_app_name(k) for k, path in keys if _using(reg, path) and _alive(reg, procs, k, path, now)})
        except Exception as e:      # (never in the way of the automations loop)
            log.debug("Couldn't read %s use: %s", device, e)
            continue
        names = [n for n in names if not n.lower().startswith(IGNORED)]
        if names:
            found[device] = names
    return found


def describe(found: dict[str, list[str]]) -> str:
    """For the log: "camera (Zoom.exe), microphone (Zoom.exe)"."""
    return ", ".join(f"{d} ({', '.join(a)})" for d, a in found.items())
