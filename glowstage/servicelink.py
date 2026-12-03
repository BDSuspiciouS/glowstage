"""The app's side of Glowstage Service (service.py): a Windows service the setup installs next to the app.

The service starts OpenRGB with administrator rights, installs updates into Program Files and starts
Glowstage again after a crash, all things a normal process may not do. The app asks it through one
named pipe, SERVICE_PIPE. One request per connection: one line of JSON goes in (UTF-8, at most 64 KiB,
ending with a newline), one line comes back, and the pipe is closed. Every answer has "ok", and on
false an "error" for the user:

  {"cmd":"status"}                      -> {"ok":true,"version","openrgb":{"installed","running","port"},"watching"}
  {"cmd":"openrgb_start","port":6742}   -> {"ok":true,"port":6742}   (the first time it downloads OpenRGB: minutes)
  {"cmd":"openrgb_stop"}                -> {"ok":true}
  {"cmd":"install_update","zip","sig","then":"minimized"|"window"|"closed"} -> {"ok":true} (then this app quits)
  {"cmd":"hello"} / {"cmd":"bye"}       -> the service starts / stops watching this process for a crash
  {"cmd":"hello","beat":60}             -> also for a freeze: the app promises a hello every 60 s (1 to 600), and
                                           the service ends and restarts a copy that goes silent for 5 minutes
  {"cmd":"lights_plan","shutdown_off":[...],"boot":[...]}   -> {"ok":true}   (lightsplan.py: which PC lights to switch
                                           off when Windows shuts down, and the colors for the start before sign-in)

People who run the zip, or the source, have no service. Then everything here is quiet and says "no":
available() asks the Service Control Manager (not the pipe) whether the service is there and running,
and the answer is kept for half a minute.

Two things keep another program from playing the service. Nothing is sent before the server on the
pipe is the process the Service Control Manager says the service runs in (another program could have
made a pipe with this name first and answer "ok" to an update or read what is asked). And the pipe is
opened at the "identification" level, so whoever is on the other end can't act as the signed-in user.

ctypes only, and nothing here raises into its callers: a failure is a None or False, a line in the
log, and the words for the user in last_error().
"""

from __future__ import annotations

import ctypes
import json
import logging
import threading
import time
from ctypes import wintypes as wt
from typing import NamedTuple

from .paths import SERVICE_NAME, SERVICE_PIPE

log = logging.getLogger(__name__)

CACHE_SECONDS = 30.0        # how long "is the service there" is kept
QUICK = 3.0                 # status, hello and bye
START_OPENRGB = 180.0       # OpenRGB's first start downloads it: up to about three minutes
INSTALL_UPDATE = 300.0      # the service copies, hashes and unpacks the zip before it answers (a slow disk or a virus scanner takes minutes; this runs on the updater thread)
MAX_REQUEST = 64 * 1024
MAX_REPLY = 1024 * 1024
THEN = ("minimized", "window", "closed")

SC_MANAGER_CONNECT, SERVICE_QUERY_STATUS, SC_STATUS_PROCESS_INFO, SERVICE_RUNNING = 0x1, 0x4, 0, 4
GENERIC_READ, GENERIC_WRITE, OPEN_EXISTING = 0x80000000, 0x40000000, 3
FILE_FLAG_OVERLAPPED, SECURITY_SQOS_PRESENT, SECURITY_IDENTIFICATION = 0x40000000, 0x00100000, 0x00010000
ERROR_BROKEN_PIPE, ERROR_MORE_DATA, ERROR_PIPE_BUSY, ERROR_IO_PENDING, ERROR_PIPE_NOT_CONNECTED = 109, 234, 231, 997, 233
INVALID_HANDLE = ctypes.c_void_p(-1).value


class ServiceState(NamedTuple):
    installed: bool
    running: bool
    pid: int            # the process the service runs in (0 when it doesn't run)


class _StatusProcess(ctypes.Structure):      # SERVICE_STATUS_PROCESS
    _fields_ = [("dwServiceType", wt.DWORD), ("dwCurrentState", wt.DWORD), ("dwControlsAccepted", wt.DWORD),
                ("dwWin32ExitCode", wt.DWORD), ("dwServiceSpecificExitCode", wt.DWORD), ("dwCheckPoint", wt.DWORD),
                ("dwWaitHint", wt.DWORD), ("dwProcessId", wt.DWORD), ("dwServiceFlags", wt.DWORD)]


class _Overlapped(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t), ("Offset", wt.DWORD),
                ("OffsetHigh", wt.DWORD), ("hEvent", wt.HANDLE)]


class NotTheService(OSError):
    """The pipe's server isn't the process the service runs in."""


# ---- is the service there? ---------------------------------------------------------------------

def _advapi():
    dll = ctypes.WinDLL("advapi32", use_last_error=True)
    dll.OpenSCManagerW.restype = wt.HANDLE
    dll.OpenSCManagerW.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.DWORD]
    dll.OpenServiceW.restype = wt.HANDLE
    dll.OpenServiceW.argtypes = [wt.HANDLE, wt.LPCWSTR, wt.DWORD]
    dll.QueryServiceStatusEx.restype = wt.BOOL
    dll.QueryServiceStatusEx.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD)]
    dll.CloseServiceHandle.restype = wt.BOOL
    dll.CloseServiceHandle.argtypes = [wt.HANDLE]
    return dll


def _query() -> ServiceState:
    """Ask the Service Control Manager (read-only: connect and query the status, no rights needed)."""
    gone = ServiceState(False, False, 0)
    try:
        adv = _advapi()
        manager = adv.OpenSCManagerW(None, None, SC_MANAGER_CONNECT)
        if not manager:
            return gone
        try:
            service = adv.OpenServiceW(manager, SERVICE_NAME, SERVICE_QUERY_STATUS)
            if not service:             # (no such service: the usual answer for the zip and for a source checkout)
                return gone
            try:
                info, needed = _StatusProcess(), wt.DWORD()
                if not adv.QueryServiceStatusEx(service, SC_STATUS_PROCESS_INFO, ctypes.byref(info),
                                                ctypes.sizeof(info), ctypes.byref(needed)):
                    return ServiceState(True, False, 0)
                running = info.dwCurrentState == SERVICE_RUNNING
                return ServiceState(True, running, int(info.dwProcessId) if running else 0)
            finally:
                adv.CloseServiceHandle(service)
        finally:
            adv.CloseServiceHandle(manager)
    except Exception:
        log.debug("Glowstage Service: couldn't ask Windows about it", exc_info=True)
        return gone


_clock = time.monotonic
_lock = threading.Lock()
_cached: tuple[float, ServiceState] | None = None
_last_error = ""
_unreachable = False        # the last call found the service running but got no answer from it


def _state(fresh: bool = False) -> ServiceState:
    global _cached
    with _lock:
        if not fresh and _cached and _clock() - _cached[0] < CACHE_SECONDS:
            return _cached[1]
    state = _query()
    with _lock:
        _cached = (_clock(), state)
    return state


def forget() -> None:
    """Look at the service again at the next question (it was started or stopped just now)."""
    global _cached, _unreachable
    with _lock:
        _cached = None
        _unreachable = False


def available() -> bool:
    """The service is installed and running. Cheap, and quiet when it isn't there."""
    return _state().running


def describe() -> dict:
    """For the window: {"installed", "running", "reachable"} (reachable: the last call got an answer, or none was made yet)."""
    state = _state()
    with _lock:
        stuck = _unreachable
    return {"installed": state.installed, "running": state.running, "reachable": not (state.running and stuck)}


def last_error() -> str:
    """The words for the user after the last call that failed (the service's own, or ours)."""
    with _lock:
        return _last_error


def _fail(message: str, level: int = logging.WARNING) -> None:
    global _last_error
    with _lock:
        _last_error = message
    log.log(level, "Glowstage Service: %s", message)


# ---- the pipe ----------------------------------------------------------------------------------

def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wt.HANDLE
    k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    k.WaitNamedPipeW.restype = wt.BOOL
    k.WaitNamedPipeW.argtypes = [wt.LPCWSTR, wt.DWORD]
    k.CreateEventW.restype = wt.HANDLE
    k.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
    k.ResetEvent.restype = wt.BOOL
    k.ResetEvent.argtypes = [wt.HANDLE]
    for name in ("ReadFile", "WriteFile"):
        fn = getattr(k, name)
        fn.restype = wt.BOOL
        fn.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    k.GetOverlappedResult.restype = wt.BOOL
    k.GetOverlappedResult.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(wt.DWORD), wt.BOOL]
    k.CancelIoEx.restype = wt.BOOL
    k.CancelIoEx.argtypes = [wt.HANDLE, ctypes.c_void_p]
    k.WaitForSingleObject.restype = wt.DWORD
    k.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    k.GetNamedPipeServerProcessId.restype = wt.BOOL
    k.GetNamedPipeServerProcessId.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    k.CloseHandle.restype = wt.BOOL
    k.CloseHandle.argtypes = [wt.HANDLE]
    return k


def _left(deadline: float) -> int:
    return max(0, int((deadline - time.monotonic()) * 1000))


def _transfer(k, handle, event, write: bool, buf, size: int, deadline: float) -> int:
    """One read or write on the pipe, with the time that is left. Returns the bytes moved. A server that
    says nothing costs the time that is left, not forever (the call is cancelled, and TimeoutError)."""
    ov = _Overlapped()
    ov.hEvent = event
    k.ResetEvent(event)
    moved = wt.DWORD(0)
    done = (k.WriteFile if write else k.ReadFile)(handle, buf, size, None, ctypes.byref(ov))
    if not done and ctypes.get_last_error() == ERROR_IO_PENDING:
        if k.WaitForSingleObject(event, _left(deadline)) != 0:
            k.CancelIoEx(handle, ctypes.byref(ov))
            k.GetOverlappedResult(handle, ctypes.byref(ov), ctypes.byref(moved), True)   # (until it is cancelled: ov and buf live on)
            raise TimeoutError("no answer in time")
    elif not done and ctypes.get_last_error() != ERROR_MORE_DATA:
        raise ctypes.WinError(ctypes.get_last_error())
    if not k.GetOverlappedResult(handle, ctypes.byref(ov), ctypes.byref(moved), False) \
            and ctypes.get_last_error() != ERROR_MORE_DATA:
        raise ctypes.WinError(ctypes.get_last_error())
    return moved.value


def _connect(k, deadline: float):
    pipe = SERVICE_PIPE
    while True:
        handle = k.CreateFileW(pipe, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING,
                               FILE_FLAG_OVERLAPPED | SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION, None)
        if handle not in (None, 0, INVALID_HANDLE):
            return handle
        err = ctypes.get_last_error()
        if err != ERROR_PIPE_BUSY:
            raise ctypes.WinError(err)
        if _left(deadline) <= 0:
            raise TimeoutError("the service is busy")
        k.WaitNamedPipeW(pipe, min(1000, _left(deadline)))      # (the service serves one at a time: wait for our turn)


def _exchange(request: bytes, service_pid: int, timeout: float) -> bytes:
    """Send one line, get one line back. NotTheService when the pipe's server isn't `service_pid`."""
    k = _k32()
    deadline = time.monotonic() + timeout
    handle = _connect(k, deadline)
    event = k.CreateEventW(None, True, False, None)
    try:
        server = wt.DWORD(0)
        if not k.GetNamedPipeServerProcessId(handle, ctypes.byref(server)) or server.value != service_pid:
            raise NotTheService(f"the pipe is served by process {server.value}, not by the service ({service_pid})")
        out = ctypes.create_string_buffer(request, len(request))
        sent = 0
        while sent < len(request):
            sent += _transfer(k, handle, event, True, ctypes.byref(out, sent), len(request) - sent, deadline)
        data, chunk = bytearray(), ctypes.create_string_buffer(4096)
        while b"\n" not in data:
            try:
                got = _transfer(k, handle, event, False, chunk, len(chunk), deadline)
            except OSError as e:
                if getattr(e, "winerror", 0) in (ERROR_BROKEN_PIPE, ERROR_PIPE_NOT_CONNECTED) and data:
                    break           # (it answered and closed without the newline)
                raise
            if not got:
                break
            data += chunk.raw[:got]
            if len(data) > MAX_REPLY:
                raise OSError("the answer is far longer than any the service gives")
        if not data:
            raise OSError("the service closed the pipe without an answer")
        return bytes(data).split(b"\n", 1)[0]
    finally:
        if event:
            k.CloseHandle(event)
        k.CloseHandle(handle)


def _request(command: dict, timeout: float) -> dict | None:
    """The service's answer when it said ok, else None (with the reason in last_error() and the log)."""
    global _last_error, _unreachable
    state = _state(fresh=True)
    if not state.running:
        _fail("Glowstage Service isn't running.", logging.DEBUG)
        return None
    try:
        payload = json.dumps(command, separators=(",", ":"), ensure_ascii=False).encode("utf-8") + b"\n"
        if len(payload) > MAX_REQUEST:
            _fail("That request is too long for the service.")
            return None
        raw = _exchange(payload, state.pid, timeout)
    except TimeoutError:
        _fail(f"Glowstage Service didn't answer {command.get('cmd')} within {timeout:g} seconds.")
        _unreachable = True
        return None
    except NotTheService as e:
        _fail("The pipe isn't served by Glowstage Service, so nothing was sent.")
        log.warning("Glowstage Service: %s", e)
        return None
    except OSError as e:
        forget()                      # (maybe it just stopped: look again next time)
        _fail(f"Glowstage Service can't be reached ({e}).")
        _unreachable = True
        return None
    try:
        reply = json.loads(raw.decode("utf-8"))
    except ValueError:
        reply = None
    if not isinstance(reply, dict) or not isinstance(reply.get("ok"), bool):
        _fail("Glowstage Service gave an answer that isn't one.")
        return None
    if not reply["ok"]:
        _fail(str(reply.get("error") or "Glowstage Service said no."))
        return None
    with _lock:
        _last_error = ""
        _unreachable = False
    return reply


# ---- what the app asks ---------------------------------------------------------------------------

def status() -> dict | None:
    return _remember_lights(_request({"cmd": "status"}, QUICK))


_lights_last: dict = {}


def _remember_lights(reply: dict | None) -> dict | None:
    """What the last boot and shutdown did with the lights, as the service says it in its answers (status, hello);
    kept for the window, which never asks the service for it on its own."""
    global _lights_last
    if isinstance(reply, dict):
        last = reply.get("lights")
        with _lock:
            _lights_last = last if isinstance(last, dict) else _lights_last
    return reply


def lights_last() -> dict:
    """{"boot": {...}, "shutdown": {...}} as the service last told (service_lights.LastStore), or {}. Never asks."""
    with _lock:
        return dict(_lights_last)


def openrgb_start(port: int) -> int | None:
    """Start OpenRGB with administrator rights on `port`. The port it runs on, or None."""
    if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
        _fail("OpenRGB can't use that port.")
        return None
    reply = _request({"cmd": "openrgb_start", "port": port}, START_OPENRGB)
    if reply is None:
        return None
    got = reply.get("port")
    return got if isinstance(got, int) and not isinstance(got, bool) else port


def openrgb_stop() -> bool:
    return _request({"cmd": "openrgb_stop"}, QUICK) is not None


def install_update(zip_path, sig_path, then: str) -> bool:
    """Have the service install the update in `zip_path` (checked against `sig_path`). True when it
    took it: this app has to quit now, and the service does the rest."""
    if then not in THEN:
        _fail("That isn't a way to start Glowstage after an update.")
        return False
    return _request({"cmd": "install_update", "zip": str(zip_path), "sig": str(sig_path), "then": then},
                    INSTALL_UPDATE) is not None


def hello(beat: float | None = None) -> bool:
    """This process is Glowstage: start it again if it crashes. With `beat` (seconds between its hellos) the service
    also starts it again when the hellos stop while it still runs (a freeze)."""
    request = {"cmd": "hello"} if beat is None else {"cmd": "hello", "beat": beat}
    return _remember_lights(_request(request, QUICK)) is not None


def bye() -> bool:
    """This process quits on purpose: don't start it again."""
    return _request({"cmd": "bye"}, QUICK) is not None


def lights_plan(plan: dict) -> bool:
    """Hand the service the plan for the PC's lights (lightsplan.build). True when it kept it."""
    if not isinstance(plan, dict) or "cmd" in plan:
        _fail("That isn't a lights plan.")
        return False
    return _request({"cmd": "lights_plan", **plan}, QUICK) is not None
