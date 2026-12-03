"""The Windows calls Glowstage Service needs, as thin ctypes wrappers (no pywin32, nothing to add to
the app): the service control manager, a named pipe with a security descriptor, processes and the
sessions of logged-in users.

Everything here is a few lines around one Windows function, and nothing in it decides anything:
service.py holds the decisions and is tested with fakes in place of this module. What cannot be
tried without administrator rights (the dispatcher, ControlService, WTSQueryUserToken,
CreateProcessAsUserW, a DACL on a protected folder) stays in here, so a bug has few places to hide.
Every function that reaches Windows gets its DLLs from dlls(), which a test can swap for a fake
to see the arguments a call would have been made with.
"""

from __future__ import annotations

import ctypes
import logging
import subprocess
import threading
import time
from ctypes import wintypes as wt
from types import SimpleNamespace

log = logging.getLogger(__name__)

# ---- constants (names as in the Windows headers) ---------------------------------------------------

INVALID_HANDLE = ctypes.c_void_p(-1).value
ERROR_BROKEN_PIPE, ERROR_PIPE_NOT_CONNECTED, ERROR_NO_DATA = 109, 233, 232
ERROR_PIPE_CONNECTED, ERROR_IO_PENDING, ERROR_OPERATION_ABORTED = 535, 997, 995
ERROR_FAILED_SERVICE_CONTROLLER_CONNECT = 1063
ERROR_ACCESS_DENIED, ERROR_PIPE_BUSY = 5, 231

PIPE_ACCESS_DUPLEX = 0x3
FILE_FLAG_OVERLAPPED = 0x40000000
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
PIPE_TYPE_BYTE, PIPE_READMODE_BYTE, PIPE_WAIT = 0, 0, 0
PIPE_REJECT_REMOTE_CLIENTS = 0x8
PIPE_UNLIMITED_INSTANCES = 255
SDDL_REVISION_1 = 1

SERVICE_WIN32_OWN_PROCESS = 0x10
SERVICE_STOPPED, SERVICE_START_PENDING, SERVICE_STOP_PENDING, SERVICE_RUNNING = 1, 2, 3, 4
SERVICE_ACCEPT_STOP, SERVICE_ACCEPT_PRESHUTDOWN, SERVICE_ACCEPT_SESSIONCHANGE = 0x1, 0x100, 0x80
SERVICE_CONTROL_STOP, SERVICE_CONTROL_INTERROGATE = 1, 4
SERVICE_CONTROL_SESSIONCHANGE, SERVICE_CONTROL_PRESHUTDOWN = 0xE, 0xF
WTS_SESSION_LOGOFF = 6
NO_ERROR, ERROR_CALL_NOT_IMPLEMENTED = 0, 120

PROCESS_QUERY_LIMITED_INFORMATION, SYNCHRONIZE, PROCESS_TERMINATE = 0x1000, 0x00100000, 0x1
STILL_ACTIVE = 259
ERROR_INVALID_PARAMETER = 87
WAIT_OBJECT_0, WAIT_TIMEOUT = 0, 0x102
CREATE_UNICODE_ENVIRONMENT = 0x400
WTS_CONNECTSTATE_CLASS_ACTIVE, WTS_CONNECTSTATE_CLASS_DISCONNECTED, WTSConnectState = 0, 4, 8
TH32CS_SNAPPROCESS = 0x2

SE_FILE_OBJECT = 1
OWNER_SECURITY_INFORMATION, DACL_SECURITY_INFORMATION = 0x1, 0x4
PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
SID_SYSTEM, SID_ADMINISTRATORS = "S-1-5-18", "S-1-5-32-544"


class OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p),
                ("Offset", wt.DWORD), ("OffsetHigh", wt.DWORD), ("hEvent", ctypes.c_void_p)]


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wt.BOOL)]


class SERVICE_STATUS(ctypes.Structure):
    _fields_ = [("dwServiceType", wt.DWORD), ("dwCurrentState", wt.DWORD), ("dwControlsAccepted", wt.DWORD),
                ("dwWin32ExitCode", wt.DWORD), ("dwServiceSpecificExitCode", wt.DWORD),
                ("dwCheckPoint", wt.DWORD), ("dwWaitHint", wt.DWORD)]


class SERVICE_STATUS_PROCESS(ctypes.Structure):
    _fields_ = [("dwServiceType", wt.DWORD), ("dwCurrentState", wt.DWORD), ("dwControlsAccepted", wt.DWORD),
                ("dwWin32ExitCode", wt.DWORD), ("dwServiceSpecificExitCode", wt.DWORD),
                ("dwCheckPoint", wt.DWORD), ("dwWaitHint", wt.DWORD), ("dwProcessId", wt.DWORD),
                ("dwServiceFlags", wt.DWORD)]


SERVICE_MAIN = ctypes.WINFUNCTYPE(None, wt.DWORD, ctypes.POINTER(wt.LPWSTR))
HANDLER_EX = ctypes.WINFUNCTYPE(wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_void_p, ctypes.c_void_p)


class SERVICE_TABLE_ENTRYW(ctypes.Structure):
    _fields_ = [("lpServiceName", wt.LPWSTR), ("lpServiceProc", SERVICE_MAIN)]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
                ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", ctypes.c_void_p),
                ("hStdOutput", ctypes.c_void_p), ("hStdError", ctypes.c_void_p)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", ctypes.c_void_p), ("hThread", ctypes.c_void_p),
                ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", wt.LONG), ("dwFlags", wt.DWORD),
                ("szExeFile", wt.WCHAR * 260)]


# ---- the DLLs ----------------------------------------------------------------------------------------

_dll_cache: SimpleNamespace | None = None
_dll_lock = threading.Lock()


def _declare(fn, restype, *argtypes):
    fn.restype, fn.argtypes = restype, list(argtypes)


def _load() -> SimpleNamespace:
    """The DLLs with every function's types set: without them a 64-bit handle is cut to 32 bits."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    w = ctypes.WinDLL("wtsapi32", use_last_error=True)
    u = ctypes.WinDLL("userenv", use_last_error=True)
    H, V, D, B, S = ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, wt.BOOL, wt.LPCWSTR
    PD = ctypes.POINTER(wt.DWORD)
    _declare(k.CloseHandle, B, H)
    _declare(k.CreateEventW, H, V, B, B, S)
    _declare(k.SetEvent, B, H)
    _declare(k.ResetEvent, B, H)
    _declare(k.WaitForSingleObject, D, H, D)
    _declare(k.CreateNamedPipeW, H, S, D, D, D, D, D, D, V)
    _declare(k.ConnectNamedPipe, B, H, V)
    _declare(k.DisconnectNamedPipe, B, H)
    _declare(k.ReadFile, B, H, V, D, PD, V)
    _declare(k.WriteFile, B, H, V, D, PD, V)
    _declare(k.CancelIoEx, B, H, V)
    _declare(k.GetOverlappedResult, B, H, V, PD, B)
    _declare(k.GetNamedPipeClientProcessId, B, H, PD)
    _declare(k.OpenProcess, H, D, B, D)
    _declare(k.GetExitCodeProcess, B, H, PD)
    _declare(k.TerminateProcess, B, H, wt.UINT)
    _declare(k.QueryFullProcessImageNameW, B, H, D, wt.LPWSTR, PD)
    _declare(k.ProcessIdToSessionId, B, D, PD)
    _declare(k.GetProcessTimes, B, H, V, V, V, V)
    _declare(k.CreateToolhelp32Snapshot, H, D, D)
    _declare(k.Process32FirstW, B, H, V)
    _declare(k.Process32NextW, B, H, V)
    _declare(k.LocalFree, H, H)
    _declare(a.CreateProcessAsUserW, B, H, S, wt.LPWSTR, V, V, B, D, V, S, V, V)
    _declare(a.DuplicateTokenEx, B, H, D, V, wt.INT, wt.INT, ctypes.POINTER(H))
    _declare(a.ConvertStringSecurityDescriptorToSecurityDescriptorW, B, S, D, ctypes.POINTER(H), PD)
    _declare(a.GetSecurityDescriptorDacl, B, H, ctypes.POINTER(B), ctypes.POINTER(H), ctypes.POINTER(B))
    _declare(a.SetNamedSecurityInfoW, D, S, wt.INT, D, V, V, H, V)
    _declare(a.GetNamedSecurityInfoW, D, S, wt.INT, D, ctypes.POINTER(H), V, V, V, ctypes.POINTER(H))
    _declare(a.ConvertSidToStringSidW, B, H, ctypes.POINTER(wt.LPWSTR))
    _declare(a.OpenSCManagerW, H, S, S, D)
    _declare(a.OpenServiceW, H, H, S, D)
    _declare(a.CloseServiceHandle, B, H)
    _declare(a.ControlService, B, H, D, V)
    _declare(a.QueryServiceStatusEx, B, H, wt.INT, V, D, PD)
    _declare(a.StartServiceW, B, H, D, V)
    _declare(a.StartServiceCtrlDispatcherW, B, V)
    _declare(a.RegisterServiceCtrlHandlerExW, H, S, HANDLER_EX, V)
    _declare(a.SetServiceStatus, B, H, V)
    _declare(w.WTSQueryUserToken, B, D, ctypes.POINTER(H))
    _declare(w.WTSQuerySessionInformationW, B, H, D, wt.INT, ctypes.POINTER(H), PD)
    _declare(w.WTSEnumerateSessionsW, B, H, D, D, ctypes.POINTER(H), PD)
    _declare(w.WTSFreeMemory, None, H)
    _declare(u.CreateEnvironmentBlock, B, ctypes.POINTER(H), H, B)
    _declare(u.DestroyEnvironmentBlock, B, H)
    return SimpleNamespace(kernel32=k, advapi32=a, wtsapi32=w, userenv=u)


def dlls() -> SimpleNamespace:
    global _dll_cache
    with _dll_lock:
        if _dll_cache is None:
            _dll_cache = _load()
        return _dll_cache


def _last_error() -> int:
    return ctypes.get_last_error() & 0xFFFFFFFF     # (a DWORD: an NTSTATUS such as 0xC0000005 would read as negative)


def _fail(what: str, code: int | None = None) -> OSError:
    code = _last_error() if code is None else code
    return OSError(0, f"{what} failed (Windows error {code})", None, code)


# ---- the pipe -------------------------------------------------------------------------------------

def create_pipe_instance(name: str, first: bool, sddl: str, buffer_size: int):
    """One instance of the pipe, for overlapped I/O, byte mode, local clients only. `first` makes it
    fail when the name is taken already (FILE_FLAG_FIRST_PIPE_INSTANCE): never talk through another's pipe."""
    d = dlls()
    psd = ctypes.c_void_p()
    if not d.advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, SDDL_REVISION_1, ctypes.byref(psd), None):
        raise _fail("Reading the pipe's security descriptor")
    try:
        sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), psd, False)
        flags = PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED | (FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0)
        mode = PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS
        h = d.kernel32.CreateNamedPipeW(name, flags, mode, PIPE_UNLIMITED_INSTANCES, buffer_size, buffer_size,
                                        0, ctypes.byref(sa))
        if h in (None, 0, INVALID_HANDLE):
            raise _fail("Creating the pipe")
        return h
    finally:
        d.kernel32.LocalFree(psd)


class PipeEnd:
    """One pipe handle (made by create_pipe_instance) with connect, read and write that give up at a
    deadline: each is an overlapped call that is cancelled when the time is up, so a client that does
    nothing can hold one handler thread for a few seconds at most, never the service."""

    SLICE_MS = 100

    def __init__(self, handle):
        self.handle = handle
        self._ev = dlls().kernel32.CreateEventW(None, True, False, None)

    def _wait(self, ov: OVERLAPPED, seconds: float, stop: threading.Event | None) -> bool:
        """True when the call finished; False when time ran out or `stop` was set (the call is then cancelled)."""
        k = dlls().kernel32
        end = time.monotonic() + seconds
        while True:
            if k.WaitForSingleObject(self._ev, self.SLICE_MS) == WAIT_OBJECT_0:
                return True
            if (stop is not None and stop.is_set()) or time.monotonic() >= end:
                k.CancelIoEx(self.handle, ctypes.byref(ov))
                n = wt.DWORD()
                k.GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(n), True)   # (wait for the cancel to land)
                return False

    def _start(self) -> OVERLAPPED:
        dlls().kernel32.ResetEvent(self._ev)
        ov = OVERLAPPED()
        ov.hEvent = self._ev
        return ov

    def connect(self, stop: threading.Event, seconds: float = float("inf")) -> bool:
        """Wait for a client: for as long as it takes (a service can go hours without one), or `seconds`.
        False when stopped, or when `seconds` ran out."""
        k = dlls().kernel32
        ov = self._start()
        if not k.ConnectNamedPipe(self.handle, ctypes.byref(ov)):
            err = _last_error()
            if err == ERROR_PIPE_CONNECTED:
                return True
            if err != ERROR_IO_PENDING:
                raise _fail("Waiting for a client", err)
            if not self._wait(ov, seconds, stop):
                return False
            n = wt.DWORD()
            if not k.GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(n), False):
                raise _fail("Waiting for a client")
        return True

    def read(self, size: int, seconds: float) -> bytes | None:
        """Up to `size` bytes; b"" when the client has closed; None when nothing came in time."""
        k = dlls().kernel32
        buf = ctypes.create_string_buffer(size)
        ov = self._start()
        n = wt.DWORD()
        if k.ReadFile(self.handle, buf, size, None, ctypes.byref(ov)):
            pass
        else:
            err = _last_error()
            if err in (ERROR_BROKEN_PIPE, ERROR_PIPE_NOT_CONNECTED):
                return b""
            if err != ERROR_IO_PENDING:
                raise _fail("Reading from the pipe", err)
            if not self._wait(ov, seconds, None):
                return None
        if not k.GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(n), False):
            err = _last_error()
            if err in (ERROR_BROKEN_PIPE, ERROR_PIPE_NOT_CONNECTED):
                return b""
            raise _fail("Reading from the pipe", err)
        return buf.raw[:n.value]

    def write(self, data: bytes, seconds: float) -> bool:
        """All of `data` written before the deadline."""
        k = dlls().kernel32
        end = time.monotonic() + seconds
        view = memoryview(data)
        while len(view):
            buf = ctypes.create_string_buffer(bytes(view[:65536]), len(view[:65536]))
            ov = self._start()
            n = wt.DWORD()
            if not k.WriteFile(self.handle, buf, len(buf), None, ctypes.byref(ov)):
                err = _last_error()
                if err != ERROR_IO_PENDING:
                    if err in (ERROR_BROKEN_PIPE, ERROR_NO_DATA, ERROR_PIPE_NOT_CONNECTED):
                        return False
                    raise _fail("Writing to the pipe", err)
                if not self._wait(ov, max(0.0, end - time.monotonic()), None):
                    return False
            if not k.GetOverlappedResult(self.handle, ctypes.byref(ov), ctypes.byref(n), False):
                return False
            view = view[n.value:]
        return True

    def client_pid(self) -> int | None:
        pid = wt.DWORD()
        if dlls().kernel32.GetNamedPipeClientProcessId(self.handle, ctypes.byref(pid)):
            return pid.value
        return None

    def disconnect(self) -> None:
        dlls().kernel32.DisconnectNamedPipe(self.handle)

    def close(self) -> None:
        k = dlls().kernel32
        k.CloseHandle(self.handle)
        k.CloseHandle(self._ev)


# ---- processes and sessions -----------------------------------------------------------------------

def open_process(pid: int, access: int):
    h = dlls().kernel32.OpenProcess(access, False, int(pid))
    return None if h in (None, 0) else h


def close_handle(h) -> None:
    dlls().kernel32.CloseHandle(h)


def process_image_path(pid: int) -> str | None:
    """The full path of the program a process runs (QueryFullProcessImageNameW), None when it can't be read."""
    k = dlls().kernel32
    h = open_process(pid, PROCESS_QUERY_LIMITED_INFORMATION)
    if h is None:
        return None
    try:
        size = wt.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        if not k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return None
        return buf.value
    finally:
        k.CloseHandle(h)


def process_session(pid: int) -> int | None:
    sid = wt.DWORD()
    if dlls().kernel32.ProcessIdToSessionId(int(pid), ctypes.byref(sid)):
        return sid.value
    return None


def process_created(pid: int) -> int | None:
    """When the process started, as a FILETIME number: with the pid it tells one process from a later one that got the same pid."""
    k = dlls().kernel32
    h = open_process(pid, PROCESS_QUERY_LIMITED_INFORMATION)
    if h is None:
        return None
    try:
        times = (ctypes.c_ulonglong * 4)()
        if not k.GetProcessTimes(h, ctypes.byref(times, 0), ctypes.byref(times, 8), ctypes.byref(times, 16),
                                 ctypes.byref(times, 24)):
            return None
        return int(times[0])
    finally:
        k.CloseHandle(h)


def find_processes(exe_name: str) -> list[tuple[int, str, int]]:
    """(pid, full image path, start time) of every running process whose file name is `exe_name`."""
    k = dlls().kernel32
    snap = k.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap in (None, 0, INVALID_HANDLE):
        return []
    found = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == exe_name.lower():
                pid = entry.th32ProcessID
                path = process_image_path(pid)
                if path:
                    found.append((pid, path, process_created(pid) or 0))
            ok = k.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)
    return found


def terminate_process(pid: int, wait_seconds: float = 5.0) -> bool:
    k = dlls().kernel32
    h = open_process(pid, PROCESS_TERMINATE | SYNCHRONIZE)
    if h is None:
        return False
    try:
        k.TerminateProcess(h, 1)
        return k.WaitForSingleObject(h, int(wait_seconds * 1000)) == WAIT_OBJECT_0
    finally:
        k.CloseHandle(h)


def end_process_if(pid: int, same, wait_seconds: float = 5.0) -> str:
    """End process `pid`, and only when `same(image_path, created)` says it is still the process that was seen: both are
    read from the very handle that then ends it, so a pid that was reused in between is never ended.
    "ended", "other" (gone, or another process now), or "failed" (couldn't be ended)."""
    k = dlls().kernel32
    h = open_process(pid, PROCESS_TERMINATE | SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION)
    if h is None:
        return "other" if _last_error() == ERROR_INVALID_PARAMETER else "failed"      # (no such pid, or no right to it)
    try:
        size = wt.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        image = buf.value if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)) else None
        times = (ctypes.c_ulonglong * 4)()
        created = int(times[0]) if k.GetProcessTimes(h, ctypes.byref(times, 0), ctypes.byref(times, 8),
                                                     ctypes.byref(times, 16), ctypes.byref(times, 24)) else None
        if k.WaitForSingleObject(h, 0) == WAIT_OBJECT_0:
            return "other"                          # (it ended already)
        if not same(image, created):
            return "other"
        if not k.TerminateProcess(h, 1):
            return "failed"
        return "ended" if k.WaitForSingleObject(h, int(wait_seconds * 1000)) == WAIT_OBJECT_0 else "failed"
    finally:
        k.CloseHandle(h)


def wait_process(pid: int, stop: threading.Event) -> int | None:
    """Wait until process `pid` ends and return its exit code; None when `stop` is set first or the process can't be opened."""
    k = dlls().kernel32
    h = open_process(pid, SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION)
    if h is None:
        return None
    try:
        while k.WaitForSingleObject(h, 500) != WAIT_OBJECT_0:
            if stop.is_set():
                return None
        code = wt.DWORD()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)):
            return None
        return code.value
    finally:
        k.CloseHandle(h)


def session_signed_in(session: int) -> bool:
    """Somebody is signed in to the session: at the screen (WTSActive, also when it is locked), or away from it
    while their programs go on (WTSDisconnected: another user took the screen, a remote connection dropped).
    Not the sign-in screen's own session, nor one that is ending or gone."""
    d = dlls()
    buf, size = ctypes.c_void_p(), wt.DWORD()
    if not d.wtsapi32.WTSQuerySessionInformationW(None, int(session), WTSConnectState, ctypes.byref(buf), ctypes.byref(size)):
        return False
    try:
        return ctypes.cast(buf, ctypes.POINTER(wt.INT))[0] in (WTS_CONNECTSTATE_CLASS_ACTIVE,
                                                               WTS_CONNECTSTATE_CLASS_DISCONNECTED)
    finally:
        d.wtsapi32.WTSFreeMemory(buf)


class WTS_SESSION_INFOW(ctypes.Structure):
    _fields_ = [("SessionId", wt.DWORD), ("pWinStationName", wt.LPWSTR), ("State", wt.INT)]


def session_ids() -> list[int]:
    """The ids of every session Windows has (the services' own, the sign-in screen's, each person's)."""
    d = dlls()
    buf, count = ctypes.c_void_p(), wt.DWORD()
    if not d.wtsapi32.WTSEnumerateSessionsW(None, 0, 1, ctypes.byref(buf), ctypes.byref(count)):
        raise _fail("Listing the sessions")
    try:
        items = ctypes.cast(buf, ctypes.POINTER(WTS_SESSION_INFOW))
        return [int(items[i].SessionId) for i in range(count.value)]
    finally:
        d.wtsapi32.WTSFreeMemory(buf)


def any_session_signed_in() -> bool:
    """Somebody is signed in to some session (session_signed_in says what that is). False on a PC that waits at the
    sign-in screen. OSError when Windows can't list the sessions: the caller must then not take it for "nobody"."""
    return any(session_signed_in(s) for s in session_ids() if s != 0)


def start_in_session(session: int, exe: str, args: list[str], cwd: str) -> int:
    """Start a program as the user logged in to `session`, on their desktop, the way Windows would for
    them: their token, their environment. Returns the new process id; OSError when it can't be done.
    Every handle is closed and the environment block destroyed again, whatever happens."""
    d = dlls()
    token, primary, env = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    pi = PROCESS_INFORMATION()
    try:
        if not d.wtsapi32.WTSQueryUserToken(int(session), ctypes.byref(token)):
            raise _fail("Finding the signed-in user")
        # (MAXIMUM_ALLOWED, SecurityImpersonation, TokenPrimary)
        if not d.advapi32.DuplicateTokenEx(token, 0x02000000, None, 2, 1, ctypes.byref(primary)):
            raise _fail("Copying the user's token")
        if not d.userenv.CreateEnvironmentBlock(ctypes.byref(env), primary, False):
            raise _fail("Reading the user's environment")
        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(STARTUPINFOW)
        si.lpDesktop = "winsta0\\default"
        cmd = ctypes.create_unicode_buffer(subprocess.list2cmdline([exe, *args]))
        if not d.advapi32.CreateProcessAsUserW(primary, exe, cmd, None, None, False, CREATE_UNICODE_ENVIRONMENT,
                                               env, cwd, ctypes.byref(si), ctypes.byref(pi)):
            raise _fail("Starting the program")
        return pi.dwProcessId
    finally:
        for h in (pi.hProcess, pi.hThread, primary.value, token.value):
            if h:
                d.kernel32.CloseHandle(h)
        if env.value:
            d.userenv.DestroyEnvironmentBlock(env)


# ---- the service control manager ----------------------------------------------------------------------

class StatusReporter:
    """Tells the service control manager what state the service is in."""

    def __init__(self, handle):
        self.handle = handle
        self._checkpoint = 0

    def set(self, state: int, accepted: int = 0, exit_code: int = 0, wait_hint_ms: int = 0) -> None:
        pending = state in (SERVICE_START_PENDING, SERVICE_STOP_PENDING)
        self._checkpoint = self._checkpoint + 1 if pending else 0
        st = SERVICE_STATUS(SERVICE_WIN32_OWN_PROCESS, state, 0 if pending else accepted, exit_code, 0,
                            self._checkpoint, wait_hint_ms)
        dlls().advapi32.SetServiceStatus(self.handle, ctypes.byref(st))


_keep_alive: list = []      # (the callbacks Windows calls must not be garbage-collected while the service runs)


def service_table(name: str, callback) -> ctypes.Array:
    """The table StartServiceCtrlDispatcherW reads: this service, then an entry of zeros that ends it.
    (The empty entry is left at its zeros: ctypes won't take None for a function pointer field.)"""
    table = (SERVICE_TABLE_ENTRYW * 2)()
    table[0].lpServiceName, table[0].lpServiceProc = name, callback
    return table


def run_dispatcher(name: str, on_main) -> int:
    """Hand this process to the service control manager (StartServiceCtrlDispatcherW). Blocks until
    the service has stopped; `on_main(argv)` runs in the thread Windows makes for the service. Returns 0,
    or the Windows error (1063: not started by Windows, but by hand)."""
    def service_main(argc, argv):
        on_main([argv[i] for i in range(argc)])
    callback = SERVICE_MAIN(service_main)
    table = service_table(name, callback)
    _keep_alive.extend([callback, table])
    if dlls().advapi32.StartServiceCtrlDispatcherW(table):
        return 0
    return _last_error()


def register_handler(name: str, on_control) -> StatusReporter:
    """on_control(control, event_type, session_id_or_None) -> Windows error code, answers every control the service accepts."""
    def handler(control, event_type, data, _context):
        session = None
        if control == SERVICE_CONTROL_SESSIONCHANGE and data:
            session = ctypes.cast(data, ctypes.POINTER(wt.DWORD))[1]     # (WTSSESSION_NOTIFICATION: cbSize, dwSessionId)
        try:
            return int(on_control(control, event_type, session))
        except Exception:
            log.exception("Handling a service control failed")
            return NO_ERROR
    callback = HANDLER_EX(handler)
    _keep_alive.append(callback)
    h = dlls().advapi32.RegisterServiceCtrlHandlerExW(name, callback, None)
    if h in (None, 0):
        raise _fail("Registering the service's control handler")
    return StatusReporter(h)


def _open_service(name: str, access: int):
    a = dlls().advapi32
    scm = a.OpenSCManagerW(None, None, 0x1)           # SC_MANAGER_CONNECT
    if scm in (None, 0):
        raise _fail("Opening the service manager")
    svc = a.OpenServiceW(scm, name, access)
    if svc in (None, 0):
        err = _last_error()
        a.CloseServiceHandle(scm)
        raise _fail("Opening the service", err)
    return scm, svc


def stop_service(name: str, timeout: float = 30.0) -> bool:
    """Stop the service and wait until it is stopped and its process has ended (that process holds
    Glowstage.exe and _internal open: files that can't be replaced while it runs). True when it has."""
    d = dlls()
    a, k = d.advapi32, d.kernel32
    scm, svc = _open_service(name, 0x20 | 0x4)         # SERVICE_STOP | SERVICE_QUERY_STATUS
    proc = None
    try:
        def query() -> SERVICE_STATUS_PROCESS:
            st, need = SERVICE_STATUS_PROCESS(), wt.DWORD()
            if not a.QueryServiceStatusEx(svc, 0, ctypes.byref(st), ctypes.sizeof(st), ctypes.byref(need)):
                raise _fail("Asking the service how it is")
            return st
        st = query()
        if st.dwCurrentState == SERVICE_STOPPED:
            return True
        if st.dwProcessId:
            proc = open_process(st.dwProcessId, SYNCHRONIZE)
        if st.dwCurrentState != SERVICE_STOP_PENDING:
            status = SERVICE_STATUS()
            if not a.ControlService(svc, SERVICE_CONTROL_STOP, ctypes.byref(status)):
                raise _fail("Stopping the service")
        end = time.monotonic() + timeout
        while query().dwCurrentState != SERVICE_STOPPED:
            if time.monotonic() >= end:
                return False
            time.sleep(0.25)
        if proc is not None:
            return k.WaitForSingleObject(proc, max(0, int((end - time.monotonic()) * 1000))) == WAIT_OBJECT_0
        return True
    finally:
        if proc is not None:
            k.CloseHandle(proc)
        a.CloseServiceHandle(svc)
        a.CloseServiceHandle(scm)


def start_service(name: str) -> bool:
    a = dlls().advapi32
    scm, svc = _open_service(name, 0x10)               # SERVICE_START
    try:
        return bool(a.StartServiceW(svc, 0, None))
    finally:
        a.CloseServiceHandle(svc)
        a.CloseServiceHandle(scm)


# ---- a folder only SYSTEM and administrators may change ------------------------------------------------

def owner_sid(path: str) -> str | None:
    """The owner of a file or folder as a SID string such as S-1-5-18, None when it can't be read."""
    a, k = dlls().advapi32, dlls().kernel32
    owner, psd, text = ctypes.c_void_p(), ctypes.c_void_p(), wt.LPWSTR()
    if a.GetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION, ctypes.byref(owner), None, None, None,
                               ctypes.byref(psd)) != 0:
        return None
    try:
        if not a.ConvertSidToStringSidW(owner, ctypes.byref(text)):
            return None
        sid = text.value
        k.LocalFree(ctypes.cast(text, ctypes.c_void_p))
        return sid
    finally:
        k.LocalFree(psd)


def set_protected_dacl(path: str, sddl: str) -> None:
    """Replace the folder's permissions by exactly those in `sddl`, and stop it taking any from its
    parent (PROTECTED_DACL_SECURITY_INFORMATION): whatever a user set on it before is gone."""
    a, k = dlls().advapi32, dlls().kernel32
    psd = ctypes.c_void_p()
    if not a.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, SDDL_REVISION_1, ctypes.byref(psd), None):
        raise _fail("Reading a security descriptor")
    try:
        present, defaulted, dacl = wt.BOOL(), wt.BOOL(), ctypes.c_void_p()
        if not a.GetSecurityDescriptorDacl(psd, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)) or not present.value:
            raise _fail("Reading a security descriptor")
        rc = a.SetNamedSecurityInfoW(str(path), SE_FILE_OBJECT, DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
                                     None, None, dacl, None)
        if rc != 0:
            raise _fail(f"Setting who may use {path}", rc)
    finally:
        k.LocalFree(psd)
