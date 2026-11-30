"""Listen to the sound of one program (the light show's "One program" input, audio.py).

Windows 10 build 20348 and Windows 11 can capture the sound of a single program and the programs it
starts ("process loopback"), instead of everything the PC plays. The show then moves to Spotify
only, and Discord voices, game sounds and notification dings leave the lights alone.

The setting "show_input" holds "app:<exe name>", e.g. "app:spotify.exe". Glowstage looks for the
program by name (the main process: for a program with many processes, the one whose parent isn't
the same program), and looks again every few seconds while it isn't running, so a restarted
program is found again. Not running: silence.

Windows is spoken to through ctypes (no extra packages), with the helpers micmute.py has for Core
Audio. Everything that touches Windows sits in `Windows` and `Capture`; `Apps` is the small
interface audio.py and manager.py use, and tests give it a stand-in `Windows`.

  - capture: ActivateAudioInterfaceAsync on VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK with the target
    process id, then an ordinary IAudioClient in loopback mode with a format we give it (48 kHz,
    stereo, 32-bit float: the rate and shape the analysis wants);
  - the programs that play sound: the audio sessions of the default output (IAudioSessionManager2);
  - the process list: a Toolhelp snapshot; names from the exe's FileDescription.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import struct
import sys
import threading
from ctypes import wintypes as wt

import numpy as np

from .micmute import CLSCTX_ALL, RENDER, Endpoints, _check, _com, _GUID, _guid, _interface, _method, _release

log = logging.getLogger(__name__)

PREFIX = "app:"
MIN_BUILD = 20348               # the first Windows with process loopback (Windows 11, Server 2022)
RATE = 48000
CHANNELS = 2
ACTIVATE_TIMEOUT = 5.0
HRESULT = ctypes.c_long

VAD_PROCESS_LOOPBACK = "VAD\\Process_Loopback"
IID_AUDIO_CLIENT = "{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}"
IID_CAPTURE_CLIENT = "{C8ADBD64-E71E-48A0-A4DE-185C395CD317}"
IID_COMPLETION = "{41D949AB-9862-444A-80F6-C261334DA5EB}"
IID_AGILE = "{94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90}"
IID_UNKNOWN = "{00000000-0000-0000-C000-000000000046}"
IID_SESSION_MANAGER2 = "{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}"
IID_SESSION_CONTROL2 = "{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}"

LOOPBACK = 0x00020000           # AUDCLNT_STREAMFLAGS_LOOPBACK
AUTOCONVERT = 0x80000000        # ... _AUTOCONVERTPCM
SRC_QUALITY = 0x08000000        # ... _SRC_DEFAULT_QUALITY
BUFFER_SILENT = 0x2             # AUDCLNT_BUFFERFLAGS_SILENT
SESSION_ACTIVE = 1              # AudioSessionStateActive
WAVE_FORMAT_PCM, WAVE_FORMAT_FLOAT = 1, 3


def available() -> bool:
    """Does this Windows have process loopback?"""
    if sys.platform != "win32":
        return False
    try:
        return sys.getwindowsversion().build >= MIN_BUILD
    except Exception:
        return False


# ---- the setting: "app:<exe name>" -------------------------------------------------------------

def clean_exe(text) -> str:
    """A program's file name for the setting: no folders, lower case, ends in .exe ("" when it isn't one)."""
    name = os.path.basename(str(text or "").strip().replace("\\", "/")).lower()[:120]
    if not name or name in (".exe", ".", "..") or any(c in name for c in '<>:"|?*'):
        return ""
    return name if name.endswith(".exe") else name + ".exe"


def parse_source(value) -> str:
    """The program of an input setting: "app:spotify.exe" is "spotify.exe"; anything else is ""."""
    text = str(value or "").strip()
    return clean_exe(text[len(PREFIX):]) if text.lower().startswith(PREFIX) else ""


def make_source(exe) -> str:
    exe = clean_exe(exe)
    return PREFIX + exe if exe else ""


def fallback_name(exe: str) -> str:
    """What to call a program when its file has no description: "spotify.exe" is "Spotify"."""
    base = exe[:-4] if exe.lower().endswith(".exe") else exe
    return (base[:1].upper() + base[1:]) if base else ""


# ---- which process: the top of the tree ---------------------------------------------------------

def top_pids(processes, exe: str) -> list[int]:
    """The main process(es) of a program: those named `exe` whose parent isn't also `exe`.
    `processes` is [(pid, parent pid, exe name)]. Oldest first (the lowest id), which is stable."""
    exe = exe.lower()
    same = {pid for pid, _, name in processes if name.lower() == exe}
    return sorted(pid for pid, parent, name in processes if name.lower() == exe and parent not in same)


def exe_of(processes, pid: int) -> str:
    return next((name.lower() for p, _, name in processes if p == pid), "")


# ---- Windows: the process list, file descriptions ----------------------------------------------

class _ProcessEntry(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


def _kernel32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wt.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    k.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_ProcessEntry)]
    k.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_ProcessEntry)]
    k.CloseHandle.argtypes = [wt.HANDLE]
    k.OpenProcess.restype = wt.HANDLE
    k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    return k


def _processes() -> list[tuple[int, int, str]]:
    k = _kernel32()
    snap = k.CreateToolhelp32Snapshot(0x2, 0)       # TH32CS_SNAPPROCESS
    if not snap or snap == wt.HANDLE(-1).value:
        raise OSError("The process list can't be read")
    out = []
    try:
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(entry)
        ok = k.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            out.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID), str(entry.szExeFile)))
            ok = k.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)
    return out


def _image_path(pid: int) -> str:
    k = _kernel32()
    handle = k.OpenProcess(0x1000, False, pid)      # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        return buf.value if k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ""
    finally:
        k.CloseHandle(handle)


def _file_description(path: str) -> str:
    """The FileDescription in an exe's version info ("Spotify"), or ""."""
    try:
        v = ctypes.WinDLL("version", use_last_error=True)
        v.GetFileVersionInfoSizeW.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.DWORD)]
        v.GetFileVersionInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p]
        v.VerQueryValueW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.UINT)]
        size = v.GetFileVersionInfoSizeW(path, None)
        if not size:
            return ""
        data = ctypes.create_string_buffer(size)
        if not v.GetFileVersionInfoW(path, 0, size, data):
            return ""
        found, length = ctypes.c_void_p(), wt.UINT()
        langs = []
        if v.VerQueryValueW(data, "\\VarFileInfo\\Translation", ctypes.byref(found), ctypes.byref(length)) and length.value >= 4:
            raw = ctypes.string_at(found.value, length.value)
            langs = [struct.unpack_from("<HH", raw, i) for i in range(0, length.value - 3, 4)]
        for lang, page in langs + [(0x409, 0x4B0), (0x409, 0x4E4)]:
            if v.VerQueryValueW(data, f"\\StringFileInfo\\{lang:04x}{page:04x}\\FileDescription",
                                ctypes.byref(found), ctypes.byref(length)) and length.value > 1:
                text = ctypes.wstring_at(found.value).strip()
                if text:
                    return text
    except Exception as e:
        log.debug("No description for %s: %s", path, e)
    return ""


# ---- Windows: the programs that have sound open on the default output ----------------------------

def _session_pids() -> list[tuple[int, bool]]:
    """[(process id, playing right now)] for the audio sessions of the default output. Raises OSError."""
    out = []
    with _com():
        ole = ctypes.WinDLL("ole32")
        enum = ctypes.c_void_p()
        _check(ole.CoCreateInstance(ctypes.byref(_guid(Endpoints.CLSID_ENUMERATOR)), None, CLSCTX_ALL,
                                    ctypes.byref(_guid(Endpoints.IID_ENUMERATOR)), ctypes.byref(enum)))
        with _interface(enum.value):
            dev = ctypes.c_void_p()
            _method(enum.value, 4, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                RENDER, 0, ctypes.byref(dev))
            with _interface(dev.value):
                mgr = ctypes.c_void_p()
                _method(dev.value, 3, ctypes.POINTER(_GUID), wt.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                    ctypes.byref(_guid(IID_SESSION_MANAGER2)), CLSCTX_ALL, None, ctypes.byref(mgr))
                with _interface(mgr.value):
                    sessions = ctypes.c_void_p()
                    _method(mgr.value, 5, ctypes.POINTER(ctypes.c_void_p))(ctypes.byref(sessions))
                    with _interface(sessions.value):
                        count = ctypes.c_int()
                        _method(sessions.value, 3, ctypes.POINTER(ctypes.c_int))(ctypes.byref(count))
                        for i in range(count.value):
                            ctl = ctypes.c_void_p()
                            _method(sessions.value, 4, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(i, ctypes.byref(ctl))
                            with _interface(ctl.value):
                                state = ctypes.c_int()
                                _method(ctl.value, 3, ctypes.POINTER(ctypes.c_int))(ctypes.byref(state))
                                ctl2 = ctypes.c_void_p()
                                query = _method(ctl.value, 0, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
                                try:
                                    query(ctypes.byref(_guid(IID_SESSION_CONTROL2)), ctypes.byref(ctl2))
                                except OSError:
                                    continue
                                with _interface(ctl2.value):
                                    system = _method(ctl2.value, 15)()      # IsSystemSoundsSession: S_OK (0) = yes
                                    if system == 0:
                                        continue
                                    pid = wt.DWORD()
                                    _method(ctl2.value, 14, ctypes.POINTER(wt.DWORD))(ctypes.byref(pid))
                                    if pid.value:
                                        out.append((int(pid.value), state.value == SESSION_ACTIVE))
    return out


# ---- Windows: the capture --------------------------------------------------------------------------

class _ActivationParams(ctypes.Structure):
    _fields_ = [("ActivationType", wt.DWORD), ("TargetProcessId", wt.DWORD), ("ProcessLoopbackMode", wt.DWORD)]


class _PropVariantBlob(ctypes.Structure):
    _fields_ = [("vt", wt.WORD), ("r1", wt.WORD), ("r2", wt.WORD), ("r3", wt.WORD),
                ("cbSize", wt.ULONG), ("pBlobData", ctypes.c_void_p)]


class _WaveFormat(ctypes.Structure):
    _pack_ = 2
    _fields_ = [("wFormatTag", wt.WORD), ("nChannels", wt.WORD), ("nSamplesPerSec", wt.DWORD),
                ("nAvgBytesPerSec", wt.DWORD), ("nBlockAlign", wt.WORD), ("wBitsPerSample", wt.WORD),
                ("cbSize", wt.WORD)]


_pending: list = []         # handlers whose activation timed out: Windows may still call them, so they stay alive


class _Handler:
    """IActivateAudioInterfaceCompletionHandler written in ctypes: IUnknown (it answers IAgileObject
    too, which Windows insists on) and ActivateCompleted, which only sets an event."""

    def __init__(self):
        self.done = threading.Event()
        known = {bytes(_guid(g)) for g in (IID_UNKNOWN, IID_COMPLETION, IID_AGILE)}
        qi_t = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
        ref_t = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
        done_t = ctypes.WINFUNCTYPE(HRESULT, ctypes.c_void_p, ctypes.c_void_p)

        def query(this, iid, out):
            if bytes(iid[0]) in known:
                out[0] = this
                return 0
            out[0] = None
            return -2147467262          # E_NOINTERFACE

        def completed(this, operation):
            self.done.set()
            return 0

        self._fns = (qi_t(query), ref_t(lambda this: 1), ref_t(lambda this: 1), done_t(completed))
        self._vtable = (ctypes.c_void_p * 4)(*[ctypes.cast(f, ctypes.c_void_p) for f in self._fns])
        self._object = (ctypes.c_void_p * 1)(ctypes.addressof(self._vtable))
        self.ptr = ctypes.addressof(self._object)


def _activate(pid: int):
    """An IAudioClient (as an address) that hears process `pid` and the processes it started."""
    params = _ActivationParams(1, int(pid), 0)      # PROCESS_LOOPBACK, the process's tree
    blob = _PropVariantBlob(65, 0, 0, 0, ctypes.sizeof(params), ctypes.cast(ctypes.pointer(params), ctypes.c_void_p))   # VT_BLOB
    handler = _Handler()
    mm = ctypes.WinDLL("mmdevapi")
    mm.ActivateAudioInterfaceAsync.restype = HRESULT
    mm.ActivateAudioInterfaceAsync.argtypes = [wt.LPCWSTR, ctypes.POINTER(_GUID), ctypes.c_void_p,
                                               ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    op = ctypes.c_void_p()
    _check(mm.ActivateAudioInterfaceAsync(VAD_PROCESS_LOOPBACK, ctypes.byref(_guid(IID_AUDIO_CLIENT)),
                                          ctypes.byref(blob), handler.ptr, ctypes.byref(op)))
    if not handler.done.wait(ACTIVATE_TIMEOUT):
        _pending.append((handler, params, blob))
        raise OSError("Windows didn't answer when asked to listen to the program")
    with _interface(op.value):
        result, client = HRESULT(), ctypes.c_void_p()
        _method(op.value, 3, ctypes.POINTER(HRESULT), ctypes.POINTER(ctypes.c_void_p))(
            ctypes.byref(result), ctypes.byref(client))
    _check(result.value)
    if not client.value:
        raise OSError("Windows gave no audio client for the program")
    return client.value


def _format(kind: int) -> _WaveFormat:
    bits = 32 if kind == WAVE_FORMAT_FLOAT else 16
    align = CHANNELS * bits // 8
    return _WaveFormat(kind, CHANNELS, RATE, RATE * align, align, bits, 0)


class Capture:
    """The sound of one process (and what it started), read in small pieces. Use on one thread:
    the one that made it. close() lets it all go."""

    def __init__(self, pid: int):
        self.pid = pid
        self._stack = contextlib.ExitStack()
        self._client = self._capture = None
        self._float = True
        try:
            self._stack.enter_context(_com())
            self._open(pid)
        except BaseException:
            self.close()
            raise

    def _open(self, pid: int) -> None:
        last = None
        for kind in (WAVE_FORMAT_FLOAT, WAVE_FORMAT_PCM):       # (what works is the one we give it: check both)
            client = _activate(pid)
            cap = ctypes.c_void_p()
            try:
                fmt = _format(kind)
                _method(client, 3, ctypes.c_int, wt.DWORD, ctypes.c_longlong, ctypes.c_longlong,
                        ctypes.c_void_p, ctypes.c_void_p)(
                    0, LOOPBACK | AUTOCONVERT | SRC_QUALITY, 2000000, 0, ctypes.byref(fmt), None)   # shared, a 0.2 s buffer
                _method(client, 14, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
                    ctypes.byref(_guid(IID_CAPTURE_CLIENT)), ctypes.byref(cap))
                _method(client, 10)()                           # Start
            except OSError as e:
                _release(cap.value)         # (the capture client too, when we got that far)
                _release(client)
                last = e
                continue
            self._client, self._capture, self._float = client, cap.value, kind == WAVE_FORMAT_FLOAT
            return
        raise last or OSError("The program's sound can't be opened")

    def read(self) -> np.ndarray | None:
        """Everything captured since the last call, as float32 frames x 2 (None when there is none:
        a program that plays nothing sends nothing)."""
        parts = []
        packet = wt.UINT()
        while True:
            _method(self._capture, 5, ctypes.POINTER(wt.UINT))(ctypes.byref(packet))
            if not packet.value:
                break
            data, frames, flags = ctypes.c_void_p(), wt.UINT(), wt.DWORD()
            _method(self._capture, 3, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.UINT), ctypes.POINTER(wt.DWORD),
                    ctypes.c_void_p, ctypes.c_void_p)(ctypes.byref(data), ctypes.byref(frames), ctypes.byref(flags), None, None)
            n = int(frames.value)
            try:
                if flags.value & BUFFER_SILENT or not data.value:
                    parts.append(np.zeros((n, CHANNELS), dtype=np.float32))
                elif self._float:
                    raw = ctypes.string_at(data.value, n * CHANNELS * 4)
                    parts.append(np.frombuffer(raw, dtype=np.float32).reshape(n, CHANNELS).copy())
                else:
                    raw = ctypes.string_at(data.value, n * CHANNELS * 2)
                    parts.append(np.frombuffer(raw, dtype=np.int16).reshape(n, CHANNELS).astype(np.float32) / 32768.0)
            finally:
                _method(self._capture, 4, wt.UINT)(n)
        return np.concatenate(parts) if parts else None

    def close(self) -> None:
        try:
            if self._client:
                try:
                    _method(self._client, 11)()                 # Stop
                except OSError:
                    pass
            _release(self._capture)
            _release(self._client)
        finally:
            self._client = self._capture = None
            self._stack.close()


class Windows:
    """What Apps needs of Windows. Tests replace it with a fake that has the same methods."""

    def available(self) -> bool:
        return available()

    def processes(self) -> list[tuple[int, int, str]]:
        return _processes()

    def sessions(self) -> list[tuple[int, bool]]:
        return _session_pids()

    def description(self, pid: int) -> str:
        path = _image_path(pid)
        return _file_description(path) if path else ""

    def open(self, pid: int) -> Capture:
        return Capture(pid)


class Apps:
    """The programs the light show can listen to: which are playing, which process, the capture."""

    def __init__(self, windows=None):
        self.win = windows or Windows()
        self._names: dict[str, str] = {}

    def available(self) -> bool:
        try:
            return bool(self.win.available())
        except Exception:
            return False

    def find(self, exe: str) -> int | None:
        """The main process of a program that is running (the one with sound open, if several), or None."""
        try:
            procs = self.win.processes()
        except Exception as e:
            log.debug("Process list: %s", e)
            return None
        tops = top_pids(procs, exe)
        if len(tops) > 1:
            try:
                playing = [pid for pid, _ in self.win.sessions()]
                by_tree = [t for t in tops if any(_in_tree(procs, p, t) for p in playing)]
                tops = by_tree or tops
            except Exception:
                pass
        return tops[0] if tops else None

    def alive(self, pid: int, exe: str) -> bool:
        try:
            return any(p == pid and name.lower() == exe.lower() for p, _, name in self.win.processes())
        except Exception:
            return True             # (can't tell: keep what we have)

    def open(self, pid: int):
        return self.win.open(pid)

    def name(self, exe: str, pid: int | None = None) -> str:
        """A friendly name: the exe's FileDescription if it has one, else the exe name without .exe."""
        if exe in self._names:
            return self._names[exe]
        pid = pid or self.find(exe)
        text = ""
        if pid:
            try:
                text = self.win.description(pid)
            except Exception:
                text = ""
        if text:
            self._names[exe] = text
        return text or fallback_name(exe)

    def playing(self) -> list[dict]:
        """The programs that have sound open on the default output: [{"exe", "name", "playing"}], those
        playing right now first, then by name. Raises OSError when Windows can't say."""
        procs = self.win.processes()
        found: dict[str, dict] = {}
        for pid, active in self.win.sessions():
            exe = exe_of(procs, pid)
            if not exe:
                continue
            top = (top_pids(procs, exe) or [pid])[0]
            item = found.setdefault(exe, {"exe": exe, "name": "", "playing": False, "_pid": top})
            item["playing"] = item["playing"] or active
        for item in found.values():
            item["name"] = self.name(item["exe"], item.pop("_pid"))
        return sorted(found.values(), key=lambda a: (not a["playing"], a["name"].lower()))

    def choices(self, chosen: str = "") -> list[dict]:
        """What the picker shows: the programs with sound open, plus the one chosen before (even when it
        isn't running). `chosen` is the setting ("app:..." or anything else, which adds nothing)."""
        try:
            items = self.playing()
        except Exception as e:
            log.debug("Programs with sound: %s", e)
            items = []
        exe = parse_source(chosen)
        if exe and not any(a["exe"] == exe for a in items):
            items.append({"exe": exe, "name": self.name(exe), "playing": False})
        return items


def _in_tree(processes, pid: int, top: int) -> bool:
    """Is `pid` the process `top` or one it (indirectly) started?"""
    parents = {p: parent for p, parent, _ in processes}
    seen = set()
    while pid and pid not in seen:
        if pid == top:
            return True
        seen.add(pid)
        pid = parents.get(pid, 0)
    return False
