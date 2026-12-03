"""Windows integration: start with Windows, single instance, taskbar identity, starting
OpenRGB as administrator without a prompt, and reacting to shutdown."""

from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import winreg
from ctypes import wintypes as wt
from pathlib import Path
from xml.sax.saxutils import unescape

from .paths import APP_DIR, APP_ID, APP_NAME, FROZEN, INSTALL_DIR, LEGACY_APP_DIR, RES_DIR, SERVICE_NAME, SETUP_INSTALLED, launch_command

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = APP_NAME
LEGACY_RUN_NAME = "RGBControl"
NO_WINDOW = subprocess.CREATE_NO_WINDOW


def autostart_command() -> str:
    return subprocess.list2cmdline(launch_command("--minimized", "--autostart"))


def autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, RUN_NAME)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass


_instance_handles: list = []


def claim_single_instance(on_show, show_when_running: bool = True) -> bool:
    """Return True if this is the first instance. Otherwise ask the running one to show itself
    (not when show_when_running is False: a light command, commandline.py, comes in quietly).

    Uses a named mutex and event, not a TCP port: on PCs with Hyper-V or WSL every port from
    1024 up can be handed out to other programs, and a busy port made the app quit silently."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = wt.HANDLE
    k32.CreateEventW.restype = wt.HANDLE
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    k32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
    k32.SetEvent.argtypes = [wt.HANDLE]
    k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    mutex = k32.CreateMutexW(None, False, f"Local\\{APP_NAME}.SingleInstance")
    err = ctypes.get_last_error()
    # ERROR_ALREADY_EXISTS; or ERROR_ACCESS_DENIED with no handle: it exists, made by a copy running as administrator
    already_running = err == 183 or (not mutex and err == 5)
    show = k32.CreateEventW(None, False, False, f"Local\\{APP_NAME}.Show")
    if already_running:
        if show_when_running and show:
            ctypes.windll.user32.AllowSetForegroundWindow(-1)  # let the running instance take focus
            k32.SetEvent(show)
        return False
    _instance_handles.extend([mutex, show])  # keep them open for the life of the process

    def serve():
        while k32.WaitForSingleObject(show, 0xFFFFFFFF) == 0:
            try:
                on_show()
            except Exception:       # (one that fails must not end the waiting: every later start would be ignored)
                log.exception("Showing the window for another start failed")

    threading.Thread(target=serve, name="instance", daemon=True).start()
    return True


# Named events for the commands (commandline.py): any copy of the app can open the same one by its name.

def _kernel32():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateEventW.restype = wt.HANDLE
    k32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
    k32.SetEvent.argtypes = [wt.HANDLE]
    k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    return k32


def open_event(name: str):
    """The named event (made if it isn't there yet), one that resets itself when a waiter wakes."""
    return _kernel32().CreateEventW(None, False, False, f"Local\\{name}")


def set_event(handle) -> None:
    _kernel32().SetEvent(handle)


def wait_event(handle, timeout_ms: int) -> bool:
    """True when the event was set, False when the time ran out."""
    return _kernel32().WaitForSingleObject(handle, timeout_ms) == 0


def wait_for_exit(pid: int, timeout: float) -> None:
    """Block until process `pid` has ended (or timeout), e.g. the copy we are replacing."""
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = wt.HANDLE
    handle = k32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if handle:
        k32.WaitForSingleObject(handle, int(timeout * 1000))
        k32.CloseHandle(handle)


def set_app_id() -> None:
    """Group the window under its own taskbar icon instead of python.exe's."""
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


# ---- moving over from the app's old name ------------------------------------------------------

def migrate_legacy() -> None:
    """The app used to be called "RGB Control": carry its settings over (lights, presets, names,
    zone sizes), move "start with Windows" to the new name and replace the old Start menu entry.
    Runs at every start and does nothing once there is nothing left to move."""
    if LEGACY_APP_DIR.is_dir() and not (APP_DIR / "config.json").exists():
        try:
            shutil.copytree(LEGACY_APP_DIR, APP_DIR, dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns("webview", "*.log*", "shutdown-trace.txt"))
            log.info("Moved the settings over from %s", LEGACY_APP_DIR)
        except OSError as e:
            log.warning("Could not move the old settings over: %s", e)
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            winreg.QueryValueEx(key, LEGACY_RUN_NAME)
            winreg.DeleteValue(key, LEGACY_RUN_NAME)
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
            log.info("Moved 'start with Windows' over to the new name")
    except OSError:
        pass
    old_lnk = START_MENU / "RGB Control.lnk"
    if old_lnk.exists() and make_shortcut():
        old_lnk.unlink(missing_ok=True)
        log.info("Replaced the old Start menu entry")


START_MENU = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def make_shortcut() -> bool:
    """Put the app in the Start menu (so Windows Search finds it), with its icon and app id."""
    script = RES_DIR / "tools" / "install-shortcut.ps1"
    if not script.exists():
        return False
    args = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
    if FROZEN:
        args += ["-Exe", sys.executable]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=SHORTCUT_WAIT, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        log.warning("The Start menu entry wasn't made within %g seconds", SHORTCUT_WAIT)
        return False
    except OSError as e:
        log.warning("Could not add the Start menu entry: %s", e)
        return False
    if r.returncode != 0:
        log.warning("Could not add the Start menu entry: %s", (r.stderr or r.stdout).strip()[:300])
    return r.returncode == 0


_SHORTCUT_TARGET_PS = "(New-Object -ComObject WScript.Shell).CreateShortcut($env:GS_LNK).TargetPath"


def drop_old_shortcut(lnk: Path | None = None, here: str | None = None, run=subprocess.run) -> bool:
    """The setup made the Start menu entry, so the one the zip version of the app made for itself (in the
    user's own Start menu) goes, or Start would show Glowstage twice. Only one that points to a Glowstage.exe
    other than this one: an entry of the setup's that happens to be in this folder stays. True when it was removed."""
    lnk = Path(lnk) if lnk else START_MENU / f"{APP_NAME}.lnk"
    if not lnk.is_file():
        return False
    try:
        r = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _SHORTCUT_TARGET_PS],
                capture_output=True, text=True, env={**os.environ, "GS_LNK": str(lnk)}, creationflags=NO_WINDOW, timeout=30)
        target = (r.stdout or "").strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return False
    if not target or Path(target).name.lower() != "glowstage.exe":
        return False
    try:
        if os.path.normcase(Path(target).resolve()) == os.path.normcase(Path(here or sys.executable).resolve()):
            return False
        lnk.unlink()
    except OSError:
        return False
    log.info("Removed the app's own Start menu entry (%s): the setup made one", target)
    return True


def ensure_shortcut() -> None:
    """The installed app adds itself to the Start menu on its first start (and after a move). From the
    setup the entry is the setup's own: nothing is added, and the zip version's entry is taken away."""
    if SETUP_INSTALLED:
        drop_old_shortcut()
        return
    lnk = START_MENU / f"{APP_NAME}.lnk"
    marker = APP_DIR / "shortcut.txt"
    here = sys.executable if FROZEN else str(INSTALL_DIR)
    if FROZEN and (not lnk.exists() or not marker.exists() or marker.read_text(encoding="utf-8") != here):
        if make_shortcut():
            marker.write_text(here, encoding="utf-8")


def desktop_folder() -> Path:
    """The user's Desktop (also when OneDrive keeps it somewhere else)."""
    buf = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf) == 0 and buf.value:   # CSIDL_DESKTOPDIRECTORY
        return Path(buf.value)
    return Path.home() / "Desktop"


def shortcut_file_name(label: str) -> str:
    """"Glowstage – Movie night.lnk": the label with what a file name can't hold taken out."""
    clean = "".join(c for c in label if c not in '<>:"/\\|?*' and ord(c) >= 32).strip(" .")
    return f"{APP_NAME} – {clean[:80].strip(' .') or 'lights'}.lnk"


# A shortcut made from values in the environment, so no name can break the quoting.
_SHORTCUT_PS = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:GS_LNK); "
                "$s.TargetPath = $env:GS_TARGET; $s.Arguments = $env:GS_ARGS; $s.WorkingDirectory = $env:GS_DIR; "
                "$s.IconLocation = $env:GS_ICON; $s.Description = $env:GS_DESC; $s.Save()")


def make_command_shortcut(label: str, args: list[str], folder: Path | None = None, icon: Path | None = None,
                          run=subprocess.run) -> Path:
    """A shortcut on the Desktop (or in `folder`) that starts Glowstage with `args`, e.g.
    ["--preset", "Movie night"], with the app's icon. Its path. Raises OSError if Windows says no."""
    from .icon import icon_file
    folder = Path(folder) if folder else desktop_folder()
    folder.mkdir(parents=True, exist_ok=True)
    lnk = folder / shortcut_file_name(label)
    target, *rest = launch_command(*args)
    icon = Path(icon) if icon else (Path(sys.executable) if FROZEN else icon_file(APP_DIR))
    env = {**os.environ, "GS_LNK": str(lnk), "GS_TARGET": target, "GS_ARGS": subprocess.list2cmdline(rest),
           "GS_DIR": str(INSTALL_DIR), "GS_ICON": f"{icon},0", "GS_DESC": f"{APP_NAME}: {label}"}
    try:
        r = run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", _SHORTCUT_PS],
                capture_output=True, text=True, env=env, timeout=SHORTCUT_WAIT, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        log.warning("The shortcut %s wasn't made within %g seconds", lnk, SHORTCUT_WAIT)
        raise OSError("Windows took too long to make the shortcut") from None
    if r.returncode != 0 or not lnk.exists():
        log.warning("Could not make the shortcut %s: %s", lnk, (r.stderr or r.stdout).strip()[:300])
        raise OSError("Windows couldn't make the shortcut")
    return lnk


# ---- OpenRGB as administrator, without a UAC prompt every time ------------------------------
# A scheduled task with "run with highest privileges" is registered once (one UAC approval).
# The signed-in user can then start and stop it from a normal process, no prompt needed.
#
# What that task runs must be out of the user's reach: an OpenRGB.exe that any program could swap
# would let every program become administrator without a prompt. So in that same approval OpenRGB
# is copied into a folder of its own under Program Files, which only administrators may change, the
# copy is checked against the folder it came from, and the task runs the copy, with its settings
# kept in that folder too (--localconfig: OpenRGB loads plugins from its settings folder, and the
# user's own one is open to every program).

_TASK_NAMES = (rf"{APP_NAME}\OpenRGB", r"RGB Control\OpenRGB")   # (new, from before the rename)
SECURE_OPENRGB_DIR = Path(os.environ.get("ProgramFiles") or r"C:\Program Files") / f"{APP_NAME} OpenRGB"
MAX_COPY_FILES, MAX_COPY_BYTES = 2000, 500_000_000   # OpenRGB is a few dozen files, 50 MB: not a whole Downloads folder
# The elevated command line is about 1,700 characters. Windows passes far longer ones on, and one that
# came through cut short fails safely: PowerShell reads all of it before it runs any of it, and the
# task is looked at afterwards.
MAX_ELEVATED_COMMAND = 8000


SCHTASKS_WAIT = 15.0        # seconds a schtasks call may take before it counts as failed
SHORTCUT_WAIT = 30.0        # the same for the PowerShell that makes a shortcut


def _schtasks(args: list[str], **kw):
    """schtasks with a time limit: the finished process, or None when it didn't start or didn't finish in time (logged)."""
    try:
        return subprocess.run(["schtasks", *args], capture_output=True, timeout=SCHTASKS_WAIT, creationflags=NO_WINDOW, **kw)
    except subprocess.TimeoutExpired:
        log.warning("schtasks %s didn't finish in %g seconds", " ".join(args[:1]), SCHTASKS_WAIT)
    except OSError as e:
        log.warning("schtasks couldn't be started: %s", e)
    return None


def _task_xml(name: str) -> str | None:
    r = _schtasks(["/Query", "/TN", name, "/XML"], text=True)
    return r.stdout if r is not None and r.returncode == 0 else None


def openrgb_task() -> str:
    """The registered task's name: the one from before the rename keeps working, so existing
    installs don't get a new UAC prompt."""
    for name in _TASK_NAMES:
        if _task_xml(name) is not None:
            return name
    return _TASK_NAMES[0]


def _element(xml: str, tag: str) -> str:
    start, end = xml.find(f"<{tag}>"), xml.find(f"</{tag}>")
    return unescape(xml[start + len(tag) + 2:end]) if start >= 0 and end > start else ""


def openrgb_task_action() -> tuple[str, str] | None:
    """The command the registered task runs and its arguments, or None if there is no task."""
    xml = _task_xml(openrgb_task())
    if xml is None:
        return None
    return _element(xml, "Command").strip('"'), _element(xml, "Arguments")


def openrgb_task_command() -> str | None:
    """The command the registered task runs, or None if there is no task."""
    action = openrgb_task_action()
    return None if action is None else action[0]


# In the task's arguments this stands for the port, filled in each time it is started (see
# run_openrgb_task): Windows may keep OpenRGB's port for itself after a restart, and with the port
# written into the task, a new one would mean a new Windows prompt every time.
PORT_ARG = "$(Arg0)"


def task_arguments(args: list[str]) -> str:
    return " ".join(f'"{a}"' if " " in a else a for a in args)


def secure_openrgb_exe(exe: Path) -> Path:
    """Where the task's copy of this OpenRGB.exe lives."""
    return SECURE_OPENRGB_DIR / exe.name


def _same_file(a: Path, b: Path) -> bool:
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        return _sha256(a) == _sha256(b)
    except OSError:
        return False


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def openrgb_task_current(exe: Path) -> bool:
    """The registered task runs the Program Files copy of this very OpenRGB, with the port filled in
    at each start. Not so for a task from before (it ran OpenRGB where any program may change it),
    nor after a new OpenRGB came: then it is registered again."""
    action = openrgb_task_action()
    secure = secure_openrgb_exe(exe)
    return (action is not None and action[0] == str(secure) and PORT_ARG in action[1]
            and _same_file(exe, secure))


def tree_hash(folder: Path) -> str | None:
    """One SHA-256 over every file in a folder and its name in it; None when the folder is far too big
    for OpenRGB or a file in it can't be read. The copy in Program Files is checked against this (see openrgb_task_script, which
    works it out the same way, to the letter)."""
    files, total = [], 0
    try:
        for p in folder.rglob("*"):     # (stops at the limit: an OpenRGB.exe picked from C:\ itself mustn't walk the disk)
            if p.is_file():
                files.append(p)
                total += p.stat().st_size
                if len(files) > MAX_COPY_FILES or total > MAX_COPY_BYTES:
                    return None
        entries = [f"{p.relative_to(folder).as_posix()}|{_sha256(p)}/" for p in files]
    except OSError:
        return None
    entries.sort(key=lambda e: e.encode("utf-16-be"))       # (the order .NET's ordinal sort gives)
    return hashlib.sha256("".join(entries).encode("utf-8")).hexdigest()


def _ps(text: str) -> str:
    """A PowerShell string that is taken as it is. PowerShell reads the typographic single quotes
    (U+2018, U+2019, U+201A, U+201B) as quotes too, so those are doubled like the plain one."""
    return "'" + "".join(c * 2 if c in "'‘’‚‛" else c for c in text) + "'"


def openrgb_task_script(source: Path, exe_name: str, arguments: str, user: str, task: str, expect: str,
                        copy: bool = True, register: bool = True) -> str:
    """What the elevated PowerShell does, on one line and with every value in it (a file to read it
    from could be changed while the prompt waits, maybe for hours). Copy OpenRGB's folder into
    Program Files, check the copy against `expect` (tree_hash of the folder it came from) and remove it
    when it doesn't match, then register the task that runs the copy. Exit codes: 2 the copy failed,
    3 the copy doesn't match; 1 anything else."""
    folder, _, leaf = task.rpartition("\\")
    parts = ["$ErrorActionPreference='Stop'", f"$s={_ps(str(source))}", f"$d={_ps(str(SECURE_OPENRGB_DIR))}"]
    if copy:
        parts += ["if(Test-Path -LiteralPath $d){Remove-Item -LiteralPath $d -Recurse -Force}",
                  "robocopy $s $d /E /COPY:DT /R:2 /W:1 /NFL /NDL /NJH /NJS /NP|Out-Null",
                  "if($LASTEXITCODE -ge 8){exit 2}"]
    parts += [
        "$n=(Get-Item -LiteralPath $d).FullName.Length+1",     # (the folder's name as Windows spells it out)
        "[string[]]$f=Get-ChildItem -LiteralPath $d -Recurse -Force -File|ForEach-Object{$_.FullName.Substring($n)"
        ".Replace('\\','/')+'|'+(Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLower()+'/'}",
        "[Array]::Sort($f,[StringComparer]::Ordinal)",
        "$h=-join([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes(-join $f))"
        "|ForEach-Object{$_.ToString('x2')})",
        f"if($h -ne {_ps(expect)}){{{'Remove-Item -LiteralPath $d -Recurse -Force;' if copy else ''}exit 3}}",
        "$c=New-Object -ComObject Schedule.Service", "$c.Connect()", "$t=$c.NewTask(0)",
        f"$t.RegistrationInfo.Description={_ps(f'Starts OpenRGB with administrator rights for {APP_NAME}.')}",
        f"$t.Principal.UserId={_ps(user)}", "$t.Principal.LogonType=3", "$t.Principal.RunLevel=1",
        "$o=$t.Settings", "$o.DisallowStartIfOnBatteries=$false", "$o.StopIfGoingOnBatteries=$false",
        "$o.ExecutionTimeLimit='PT0S'", "$o.MultipleInstances=2", "$o.Priority=5",
        "$a=$t.Actions.Create(0)", f"$a.Path=(Join-Path $d {_ps(exe_name)})", f"$a.Arguments={_ps(arguments)}",
        "$a.WorkingDirectory=$d",
    ]
    if register:
        parts += [f"try{{$g=$c.GetFolder({_ps(chr(92) + folder)})}}catch{{$g=$c.GetFolder('\\').CreateFolder({_ps(folder)})}}",
                  f"[void]$g.RegisterTaskDefinition({_ps(leaf)},$t,6,{_ps(user)},$null,3)"]
    else:       # (for the tests: everything but the registration, and what it would register)
        parts += ["$t.XmlText"]
    return ";".join(parts)


def _run_elevated(program: str, params: str, timeout: float) -> int | None:
    """Start a program as administrator (Windows asks) and wait for it. Its exit code; None when the
    prompt got a No; -1 when it didn't start or didn't finish in time."""
    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wt.HWND), ("lpVerb", wt.LPCWSTR),
                    ("lpFile", wt.LPCWSTR), ("lpParameters", wt.LPCWSTR), ("lpDirectory", wt.LPCWSTR),
                    ("nShow", ctypes.c_int), ("hInstApp", wt.HINSTANCE), ("lpIDList", ctypes.c_void_p),
                    ("lpClass", wt.LPCWSTR), ("hkeyClass", wt.HKEY), ("dwHotKey", wt.DWORD),
                    ("hIconOrMonitor", wt.HANDLE), ("hProcess", wt.HANDLE)]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    info = SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(SHELLEXECUTEINFOW), fMask=0x40 | 0x100,   # NOCLOSEPROCESS, NOASYNC
                             lpVerb="runas", lpFile=program, lpParameters=params, nShow=0)
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        return None if ctypes.get_last_error() == 1223 else -1     # ERROR_CANCELLED: the prompt got a No
    if not info.hProcess:
        return -1
    try:
        if k32.WaitForSingleObject(info.hProcess, int(timeout * 1000)) != 0:
            return -1
        code = wt.DWORD()
        return int(code.value) if k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code)) else -1
    finally:
        k32.CloseHandle(info.hProcess)


def create_openrgb_task(exe: Path, args: list[str], timeout: float = 120.0) -> bool | None:
    """Copy OpenRGB into Program Files and register the task that runs the copy, in one Windows
    approval. True when the task runs the copy afterwards; None when the prompt got a No; False when
    it didn't work (a folder far too big to be OpenRGB's, a copy that doesn't match, no task)."""
    expect = tree_hash(exe.parent)
    if expect is None:
        log.warning("OpenRGB's folder %s can't be copied into Program Files: far too big, or a file in it "
                    "can't be read", exe.parent)
        return False
    user = f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\")
    arguments = task_arguments(args)
    copy = exe.parent.resolve() != SECURE_OPENRGB_DIR.resolve()     # (already the copy: nothing to copy)
    script = openrgb_task_script(exe.parent, exe.name, arguments, user, openrgb_task(), expect, copy=copy)
    params = f'-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "{script}"'
    if len(params) > MAX_ELEVATED_COMMAND:
        log.warning("OpenRGB's path is too long to register the task with")
        return False
    code = _run_elevated("powershell.exe", params, timeout)
    if code is None:
        return None
    if code != 0:
        log.warning("Copying OpenRGB into Program Files and registering its task didn't work (code %s)", code)
        return False
    return openrgb_task_action() == (str(secure_openrgb_exe(exe)), arguments)


def run_openrgb_task(port: int | None = None) -> bool:
    """Start the task; with a port, for a task that has PORT_ARG in its arguments. schtasks can't
    pass a value to a task, Task Scheduler's own interface can (IRegisteredTask.Run): PowerShell
    reaches it without anything to install."""
    name = openrgb_task()
    if port is None:
        r = _schtasks(["/Run", "/TN", name])
        return r is not None and r.returncode == 0
    folder, _, leaf = name.rpartition("\\")
    script = ("$ErrorActionPreference='Stop';$s=New-Object -ComObject Schedule.Service;$s.Connect();"
              f"[void]$s.GetFolder('\\{folder}').GetTask('{leaf}').Run('{int(port)}')")
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, timeout=30, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def service_restart_params(name: str = SERVICE_NAME) -> str:
    """The PowerShell arguments that restart a service (the name is checked: it goes into a command that runs as administrator)."""
    if not name or not all(c.isalnum() or c in "_.-" for c in name):
        raise ValueError(f"not a service name: {name!r}")
    return f'-NoProfile -WindowStyle Hidden -Command "Restart-Service -Name {name} -Force"'


def system_program(relative: str) -> str:
    """A program in Windows' own System32 folder, by its full path: something run as administrator is never looked up
    on PATH, where another program of that name could stand first."""
    folder = ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        n = int(ctypes.WinDLL("kernel32").GetSystemDirectoryW(buf, 260))
        folder = buf.value if 0 < n < 260 else ""
    except Exception:
        pass
    return str(Path(folder or r"C:\Windows\System32") / relative)


def restart_service(name: str = SERVICE_NAME, timeout: float = 60.0) -> bool | None:
    """Restart Glowstage Service as administrator: one Windows approval, and nothing else runs elevated. True when it
    went through; None when the prompt got a No; False when it didn't work (or took longer than `timeout`)."""
    code = _run_elevated(system_program(r"WindowsPowerShell\v1.0\powershell.exe"), service_restart_params(name), timeout)
    if code is None:
        return None
    if code != 0:
        log.warning("Restarting %s as administrator didn't work (code %s)", name, code)
        return False
    return True


def end_openrgb_task() -> bool:
    r = _schtasks(["/End", "/TN", openrgb_task()])
    return r is not None and r.returncode == 0


# ---- shutdown, lock, screen off, sleep -------------------------------------------------------

SM_SHUTTINGDOWN = 0x2000
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_POWERBROADCAST = 0x0218
WM_WTSSESSION_CHANGE = 0x02B1
WTS_SESSION_LOCK, WTS_SESSION_UNLOCK = 0x7, 0x8
PBT_APMSUSPEND, PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC = 0x4, 0x7, 0x12
PBT_APMPOWERSTATUSCHANGE = 0xA      # the charger went in or out, or the battery level changed a step (sent to every top-level window)
PBT_POWERSETTINGCHANGE = 0x8013
WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


class POWERBROADCAST_SETTING(ctypes.Structure):
    _fields_ = [("PowerSetting", GUID), ("DataLength", wt.DWORD), ("Data", wt.DWORD)]


# The screen: 0 off, 1 on, 2 dimmed. Windows says what it is right away, then every change.
GUID_CONSOLE_DISPLAY_STATE = GUID(0x6FE69556, 0x704A, 0x47A0,
                                  (ctypes.c_ubyte * 8)(0x8F, 0x24, 0xC2, 0x8D, 0x93, 0x6F, 0xDA, 0x47))


def shutting_down() -> bool:
    return bool(ctypes.windll.user32.GetSystemMetrics(SM_SHUTTINGDOWN))


def watch_windows(on_shutdown, on_away=None, on_cancelled=None, on_power=None) -> None:
    """Call on_shutdown() when Windows asks to shut down, restart or sign out; it runs on the
    watcher thread and should finish within a couple of seconds. And on_away(reason, on) when
    the PC is locked or unlocked ("locked"), its screen goes off or on ("screen off"), or it goes
    to sleep or wakes up ("asleep"); before sleep it has about two seconds. And on_power() when the
    power status changed (the charger went in or out): it must only wake whoever looks (battery.py)."""
    # Our own copies of the DLLs, so these prototypes never clash with another module's.
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    # Be asked before most other programs, so OpenRGB is still running when we switch lights off.
    ctypes.windll.kernel32.SetProcessShutdownParameters(0x3FF, 0)
    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wt.HMODULE
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = wt.ATOM
    user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    user32.CreateWindowExW.restype = wt.HWND
    user32.RegisterPowerSettingNotification.argtypes = [wt.HANDLE, ctypes.POINTER(GUID), wt.DWORD]
    user32.RegisterPowerSettingNotification.restype = wt.HANDLE
    handled = threading.Event()

    def away(reason: str, on: bool) -> None:
        try:
            on_away(reason, on)
        except Exception:
            log.exception("away handler failed")

    def wndproc(hwnd, msg, wparam, lparam):
        if msg == WM_QUERYENDSESSION:
            if not handled.is_set():
                handled.set()
                try:
                    on_shutdown()
                except Exception:
                    log.exception("shutdown handler failed")
            return 1  # never block shutdown
        if msg == WM_ENDSESSION:
            if not wparam and handled.is_set():
                # (the shutdown was called off, by another program or by you: on_shutdown already ran,
                # so carry on as before, and be ready for the next one)
                handled.clear()
                if on_cancelled:
                    try:
                        on_cancelled()
                    except Exception:
                        log.exception("shutdown-cancelled handler failed")
            return 0
        if msg == WM_WTSSESSION_CHANGE and on_away:
            if wparam in (WTS_SESSION_LOCK, WTS_SESSION_UNLOCK):
                away("locked", wparam == WTS_SESSION_LOCK)
            return 0
        if msg == WM_POWERBROADCAST and on_power and wparam == PBT_APMPOWERSTATUSCHANGE:
            try:
                on_power()
            except Exception:
                log.exception("power status handler failed")
            return 1
        if msg == WM_POWERBROADCAST and on_away:
            if wparam == PBT_APMSUSPEND:
                away("asleep", True)
            elif wparam in (PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC):
                away("asleep", False)
            elif wparam == PBT_POWERSETTINGCHANGE and lparam:
                setting = POWERBROADCAST_SETTING.from_address(lparam)
                if bytes(setting.PowerSetting) == bytes(GUID_CONSOLE_DISPLAY_STATE):
                    away("screen off", setting.Data == 0)
            return 1
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def listen(hwnd) -> None:
        """Ask for lock and screen news. Right after Windows starts, the session service may
        not be ready yet: then try again for a minute."""
        if not user32.RegisterPowerSettingNotification(hwnd, ctypes.byref(GUID_CONSOLE_DISPLAY_STATE), 0):
            log.warning("Can't follow the screen going off")
        wtsapi32 = ctypes.WinDLL("wtsapi32")
        wtsapi32.WTSRegisterSessionNotification.argtypes = [wt.HWND, wt.DWORD]
        wtsapi32.WTSRegisterSessionNotification.restype = wt.BOOL
        for _ in range(12):
            if wtsapi32.WTSRegisterSessionNotification(hwnd, 0):   # NOTIFY_FOR_THIS_SESSION
                return
            time.sleep(5)
        log.warning("Can't follow the PC being locked")

    def run():
        proc = WNDPROC(wndproc)
        hinst = kernel32.GetModuleHandleW(None)
        cls = WNDCLASSW(lpfnWndProc=proc, hInstance=hinst, lpszClassName=f"{APP_NAME}ShutdownWatcher")
        user32.RegisterClassW(ctypes.byref(cls))
        # A hidden top-level window: message-only windows don't get WM_QUERYENDSESSION.
        hwnd = user32.CreateWindowExW(0, cls.lpszClassName, f"{APP_NAME} shutdown watcher", 0,
                                      0, 0, 0, 0, None, None, hinst, None)
        if not hwnd:
            log.warning("shutdown watcher window could not be created")
            return
        if on_away:
            threading.Thread(target=listen, args=(hwnd,), name="away-listen", daemon=True).start()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        del proc

    threading.Thread(target=run, name="shutdown-watcher", daemon=True).start()


# ---- the look of the window (Setup → App → Look of the window) ---------------------------------

THEMES = ("dark", "light", "system")
PERSONALIZE_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
WINDOW_BG = {"dark": "#16171b", "light": "#f4f3ef"}     # what shows before the page has painted


def clean_theme(value) -> str:
    """"dark", "light" or "system"; anything else is the dark look the window always had."""
    return value if value in THEMES else "dark"


# ---- the size of text and controls (Setup → App → Text and control size) -----------------------

UI_ZOOMS = (90, 100, 115, 130, 150)      # in percent; 100 is how the window always looked


def parse_zoom(value) -> int | None:
    """One of UI_ZOOMS from what the window sent (150, 150.0, "150" or "150%"), or None for anything else."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip().rstrip("%").strip()
        if not value.isascii() or not value.isdigit() or len(value) > 4:
            return None
        value = int(value)
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")) or value != int(value):
            return None
        value = int(value)
    return value if isinstance(value, int) and value in UI_ZOOMS else None


def clean_zoom(value) -> int:
    """The size of the window's text and controls: one of UI_ZOOMS, 100 for anything else."""
    zoom = parse_zoom(value)
    return 100 if zoom is None else zoom


def apps_use_light_theme() -> bool:
    """True when Windows' app mode is light (the setting "Choose your default app mode")."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE_KEY) as key:
            return bool(winreg.QueryValueEx(key, "AppsUseLightTheme")[0])
    except OSError:
        return False


def theme_is_light(theme: str, windows_light: bool | None = None) -> bool:
    """Whether the window shows its light look: chosen, or while Windows is in light mode."""
    theme = clean_theme(theme)
    if theme == "system":
        return apps_use_light_theme() if windows_light is None else windows_light
    return theme == "light"


def frame_is_dark(theme: str, windows_light: bool | None = None) -> bool:
    """The title bar. Dark and "Like Windows" leave it to Windows' own mode, as it always was (pywebview
    follows that); only a chosen Light makes it light, so a light window never has a dark bar."""
    if clean_theme(theme) == "light":
        return False
    return not (apps_use_light_theme() if windows_light is None else windows_light)


def _own_window() -> int:
    """The handle of this program's main window (titled like the app), 0 if there is none yet."""
    user32 = ctypes.WinDLL("user32")
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.InternalGetWindowText.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def each(hwnd, _lparam):
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == os.getpid():
            title = ctypes.create_unicode_buffer(256)
            # (InternalGetWindowText reads the title as it is; GetWindowText would send WM_GETTEXT and wait
            # for the window's thread, which may be busy or stuck)
            user32.InternalGetWindowText(hwnd, title, 256)
            if title.value == APP_NAME:
                found.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    return found[0] if found else 0


HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
SWP_NOSIZE, SWP_NOMOVE, SWP_SHOWWINDOW, SWP_ASYNCWINDOWPOS = 0x1, 0x2, 0x40, 0x4000


def bring_to_front() -> bool:
    """Raise the app's window above the others: a brief topmost flip (Windows may refuse to activate a background
    program's window) and the foreground. Plain Win32 calls, asked asynchronously of the window's thread: they never
    wait for it, and never while holding Python's lock (pywebview's `on_top` did both, and froze the whole app).
    Never raises."""
    try:
        hwnd = _own_window()
        if not hwnd:
            return False
        user32 = ctypes.WinDLL("user32")
        user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
        user32.SetForegroundWindow.argtypes = [wt.HWND]
        flags = SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW | SWP_ASYNCWINDOWPOS
        user32.SetWindowPos(hwnd, wt.HWND(HWND_TOPMOST), 0, 0, 0, 0, flags)
        user32.SetWindowPos(hwnd, wt.HWND(HWND_NOTOPMOST), 0, 0, 0, 0, flags)
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception as e:
        log.debug("Could not bring the window to the front: %s", e)
        return False


def set_frame_theme(theme: str) -> bool:
    """Make the window's title bar match the look (DWM's immersive dark mode, Windows 10 20H1 and
    later). Never raises: a frame that stays as it was is only a small thing."""
    try:
        hwnd = _own_window()
        if not hwnd:
            return False
        value = ctypes.c_int(1 if frame_is_dark(theme) else 0)
        return ctypes.WinDLL("dwmapi").DwmSetWindowAttribute(wt.HWND(hwnd), 20, ctypes.byref(value), 4) == 0
    except Exception as e:
        log.debug("Could not set the title bar's look: %s", e)
        return False
