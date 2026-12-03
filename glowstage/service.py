"""Glowstage Service: the Windows service the setup installs next to the app (Glowstage.exe --service).

Why it exists. Glowstage runs as the person at the screen, and a normal user may not do three things
the app needs:

  1. start OpenRGB with administrator rights (it talks to the PC's lights through drivers);
  2. install an update into C:\\Program Files\\Glowstage;
  3. start Glowstage again when it crashed, in that person's session (the watchdog), and after an update.

The service does exactly these and nothing else. It has no window, no tray and no lights: the app
in the user's session stays the app. They talk through one named pipe (servicelink.py is the app's
side), one request per connection, one JSON object per line:

    status          what is installed and running, and whether this client is watched
    openrgb_start   put the pinned OpenRGB in Program Files\\Glowstage OpenRGB and start it there, as SYSTEM
    openrgb_stop    stop the OpenRGB that runs from that folder, and no other
    install_update  check a signed update zip and start its installer as SYSTEM
    hello / bye     start / stop watching the client's process for a crash
    lights_plan     keep which PC lights to switch off when Windows shuts down, and the colors to put on them
                    when the PC starts before anybody has signed in (lightsplan.py, service_lights.py)

What the service never does: run a program a client names (OpenRGB comes from one folder, the
installer from a folder only SYSTEM can write, the app from its own folder), take a path from a client
that it hasn't copied into that folder and checked there first, or read or write the user's own
folders (those are SYSTEM's own profile in here: it keeps to SERVICE_DIR). Who may use the pipe is
decided by its security descriptor; what they may ask is decided here, request by request, and a
request that is odd gets {"ok": false, "error": ...} in plain English, never a stack trace.

What can only be tried on a real PC with administrator rights (the service control manager, tokens
and sessions, CreateProcessAsUserW, the permissions on a folder) is in winsvc.py in thin wrappers;
everything here takes those as parameters, so the tests run it with fakes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import zipfile
from collections import deque
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path, PurePosixPath
from typing import Callable

from . import lightsplan, restarted, service_lights, signing, updater, winsvc
from .devices import openrgb_install
from .paths import CRASH_EXIT_CODE, FROZEN, INSTALL_DIR, SERVICE_DIR, SERVICE_NAME, SERVICE_PIPE, VERSION
from .winutil import SECURE_OPENRGB_DIR

log = logging.getLogger(__name__)

# Who may use the pipe: SYSTEM and administrators fully, every signed-in user to read and write it.
PIPE_SDDL = "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;0x0012019f;;;AU)"
# The service's folder: SYSTEM and administrators change it, signed-in users may only read and run.
DIR_SDDL = "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;AU)"
# Where a client's update is copied and unpacked: not even readable by users, so a file a client
# pointed at (that SYSTEM could read and they couldn't) never ends up where they can read it.
STAGE_SDDL = "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"

MAX_REQUEST = 64 * 1024         # bytes in one request line
READ_TIMEOUT = 5.0              # seconds a client has to send its request (and to take the answer)
MAX_CLIENTS = 8                 # connections handled at once; more are told to try again
PIPE_BUFFER = 64 * 1024
PIPE_RETRY = 30.0               # seconds between tries at making the pipe when its name is taken
MAX_ZIP = 300_000_000           # an update zip is some tens of MB: more than this is not one
MAX_PATH_TEXT = 1024
THEN = {"minimized": ["--minimized"], "window": [], "closed": ["--stay-closed"]}
OPENRGB_MARKER = "glowstage-openrgb.json"
OPENRGB_STATE = "openrgb.json"
RELAUNCH_FILE = updater.RELAUNCH_FILE
RELAUNCH_MAX_AGE = 10 * 60
RELAUNCH_ARGS = ("--minimized", "--updated", "--update-failed")
RESTART_DELAY = 5.0             # seconds between a crash and the new start
RESTART_LIMIT, RESTART_WINDOW = 3, 10 * 60.0      # at most this many restarts per session in this many seconds
APP_RESTART_ARGS = ["--minimized"]          # (and --restarted=<why>@<time>: restarted.py)
SILENT_AFTER = 5 * 60.0         # a copy that promised a heartbeat and has said no hello for this long is frozen
CHECK_EVERY, CLOCK_GAP = 15.0, 45.0     # the heartbeat check runs this often; a gap this long in its own clock is a sleep
MAX_BEAT = 600                  # the longest heartbeat interval (seconds) an app may promise
TRUSTED_OWNERS = (winsvc.SID_SYSTEM, winsvc.SID_ADMINISTRATORS)


class ServiceError(Exception):
    """A request that can't be done; the text is for the person using the app (plain English, no details)."""


def _norm(path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _inside(path, folder) -> bool:
    return _norm(path).startswith(_norm(folder) + os.sep)


# ---- the service's own folder -------------------------------------------------------------------------

def prepare_dir(path: Path, win=winsvc, now=time.time) -> None:
    """Make the service's folder, owned and used by SYSTEM and administrators only. One that is
    there already but isn't theirs (a user made it first, so as to change files in it later) is moved
    aside; one that is theirs gets the permissions again, so nothing set on it since counts."""
    for folder in (path.parent, path):
        if os.path.lexists(folder) and (folder.is_symlink() or win.owner_sid(str(folder)) not in TRUSTED_OWNERS):
            aside = folder.with_name(f"{folder.name}.untrusted-{int(now())}")
            log.error("%s wasn't made by SYSTEM or an administrator: moving it to %s and starting a new one", folder, aside)
            os.replace(folder, aside)
    path.mkdir(parents=True, exist_ok=True)
    win.set_protected_dacl(str(path), DIR_SDDL)
    if win.owner_sid(str(path)) not in TRUSTED_OWNERS:      # (a user slipped in between the check and the mkdir)
        raise OSError(f"{path} belongs to somebody else; the service won't use it")


def setup_logging(directory: Path) -> None:
    handler = RotatingFileHandler(directory / "service.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[handler], force=True)


# ---- OpenRGB ------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Proc:
    pid: int
    path: str
    created: int = 0


def list_openrgb() -> list[Proc]:
    return [Proc(*p) for p in winsvc.find_processes("OpenRGB.exe")]


def launch_openrgb(exe: Path, args: list[str], cwd: Path) -> Proc:
    """Start OpenRGB without a window, on its own (it keeps running when the service stops)."""
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0        # SW_HIDE
    p = subprocess.Popen([str(exe), *args], cwd=str(cwd), startupinfo=info, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    return Proc(p.pid, str(exe), winsvc.process_created(p.pid) or 0)


def download_openrgb(dest: Path, give_up_after: float = 170.0) -> None:
    """The pinned OpenRGB zip from where openrgb_install gets it (https only, even through redirects).
    Stops reading at the size it should be, so a wrong file can't fill the disk; the checks on what
    arrived are the keeper's."""
    req = urllib.request.Request(openrgb_install.OPENRGB_URL, headers={"User-Agent": f"Glowstage/{VERSION}"})
    end = time.monotonic() + give_up_after
    got = 0
    with openrgb_install._opener.open(req, timeout=30) as resp, open(dest, "wb") as out:
        while chunk := resp.read(256 * 1024):
            got += len(chunk)
            if got > openrgb_install.OPENRGB_SIZE:
                raise ValueError("the download is bigger than OpenRGB")
            if time.monotonic() > end:
                raise ValueError("the download is taking too long")
            out.write(chunk)


class OpenRgbKeeper:
    """The one OpenRGB the service runs: the pinned release, in `folder`, started as SYSTEM."""

    def __init__(self, folder: Path, service_dir: Path, *, fetch=download_openrgb, processes=list_openrgb,
                 launch=launch_openrgb, kill=winsvc.terminate_process,
                 size: int = openrgb_install.OPENRGB_SIZE, sha256: str = openrgb_install.OPENRGB_SHA256,
                 max_unpacked: int = openrgb_install.MAX_UNPACKED):
        self.folder, self.service_dir = Path(folder), Path(service_dir)
        self.fetch, self.processes, self.launch, self.kill = fetch, processes, launch, kill
        self.size, self.sha256, self.max_unpacked = size, sha256.lower(), max_unpacked
        self._lock = threading.Lock()

    @property
    def exe(self) -> Path:
        return self.folder / "OpenRGB.exe"

    def installed(self) -> bool:
        try:
            marker = json.loads((self.folder / OPENRGB_MARKER).read_text(encoding="utf-8"))
            return self.exe.is_file() and str(marker.get("sha256", "")).lower() == self.sha256
        except (OSError, ValueError, AttributeError):
            return False

    def _ours(self) -> list[Proc]:
        """Every OpenRGB.exe that runs from the folder (by its image path: the one thing a process can't fake)."""
        return [p for p in self.processes() if _norm(p.path) == _norm(self.exe)]

    def _known_port(self, ours: list[Proc]) -> int | None:
        """The port of the copy this service started, found again by pid and start time (also after the service restarted)."""
        try:
            state = json.loads((self.service_dir / OPENRGB_STATE).read_text(encoding="utf-8"))
            pid, created, port = int(state["pid"]), int(state["created"]), int(state["port"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return port if any(p.pid == pid and p.created == created for p in ours) else None

    def status(self) -> dict:
        ours = self._ours()
        return {"installed": self.installed(), "running": bool(ours), "port": self._known_port(ours) if ours else None}

    def start(self, port: int) -> int:
        with self._lock:
            self._ensure_installed()
            ours = self._ours()
            if ours and self._known_port(ours) == port:
                return port
            self._stop_all(ours)        # (another port, or started by somebody else: the old scheduled task)
            proc = self.launch(self.exe, ["--server", "--server-port", str(port), "--localconfig"], self.folder)
            state = self.service_dir / (OPENRGB_STATE + ".tmp")
            state.write_text(json.dumps({"pid": proc.pid, "created": proc.created, "port": port}), encoding="utf-8")
            os.replace(state, self.service_dir / OPENRGB_STATE)
            log.info("Started OpenRGB (pid %s) on port %s", proc.pid, port)
            return port

    def stop(self) -> None:
        with self._lock:
            self._stop_all(self._ours())

    def _stop_all(self, ours: list[Proc]) -> None:
        for p in ours:
            if not self.kill(p.pid):
                log.warning("OpenRGB (pid %s) didn't stop", p.pid)
            else:
                log.info("Stopped OpenRGB (pid %s)", p.pid)
        (self.service_dir / OPENRGB_STATE).unlink(missing_ok=True)

    def _ensure_installed(self) -> None:
        if self.installed():
            return
        self._stop_all(self._ours())        # (Windows won't replace an exe that runs)
        zip_path = self.service_dir / "OpenRGB-download.zip"
        fresh = self.service_dir / "OpenRGB-new"
        try:
            self.service_dir.mkdir(parents=True, exist_ok=True)
            log.info("Getting OpenRGB for %s", self.folder)
            try:
                self.fetch(zip_path)
            except (OSError, ValueError) as e:
                raise ServiceError(f"Couldn't download OpenRGB: {e}") from None
            self._check_download(zip_path)
            shutil.rmtree(fresh, ignore_errors=True)
            self._unpack(zip_path, fresh)
            (self.folder / OPENRGB_MARKER).unlink(missing_ok=True)      # (not "installed" until all of it is in)
            try:
                for src in sorted(p for p in fresh.rglob("*") if p.is_file()):
                    dst = self.folder / src.relative_to(fresh)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                marker = self.folder / (OPENRGB_MARKER + ".tmp")
                marker.write_text(json.dumps({"sha256": self.sha256, "version": openrgb_install.OPENRGB_VERSION}), encoding="utf-8")
                os.replace(marker, self.folder / OPENRGB_MARKER)
            except OSError as e:
                raise ServiceError(f"Couldn't put OpenRGB in place: {e.strerror or e}") from None
            log.info("OpenRGB %s is in %s", openrgb_install.OPENRGB_VERSION, self.folder)
        finally:
            zip_path.unlink(missing_ok=True)
            shutil.rmtree(fresh, ignore_errors=True)

    def _check_download(self, path: Path) -> None:
        sha, got = hashlib.sha256(), 0
        with open(path, "rb") as f:
            while chunk := f.read(1 << 20):
                got += len(chunk)
                sha.update(chunk)
        if got != self.size or sha.hexdigest() != self.sha256 or not zipfile.is_zipfile(path):
            raise ServiceError("The OpenRGB download isn't the file its makers published, so it wasn't used.")

    def _unpack(self, zip_path: Path, target: Path) -> None:
        """The zip's files into `target`, without the folder OpenRGB.exe sits in (the folder in Program
        Files is flat). The same rules as openrgb_install: no absolute or ".." names, a limit on what it unpacks to."""
        try:
            with zipfile.ZipFile(zip_path) as z:
                infos = z.infolist()
                if sum(i.file_size for i in infos) > self.max_unpacked:
                    raise ServiceError("The OpenRGB zip unpacks to far more than OpenRGB should.")
                root = target.resolve()
                for i in infos:
                    name = i.filename
                    if name.startswith(("/", "\\")) or ":" in name or ".." in PurePosixPath(name.replace("\\", "/")).parts \
                            or not (target / name).resolve().is_relative_to(root):
                        raise ServiceError("The OpenRGB zip has unexpected contents, so it wasn't used.")
                exes = [PurePosixPath(i.filename) for i in infos if not i.is_dir() and PurePosixPath(i.filename).name == "OpenRGB.exe"]
                if not exes:
                    raise ServiceError("OpenRGB.exe isn't in the OpenRGB zip.")
                prefix = min(exes, key=lambda p: len(p.parts)).parent
                for i in infos:
                    if i.is_dir():
                        continue
                    path = PurePosixPath(i.filename)
                    if prefix not in (path.parent, *path.parents):
                        continue
                    dst = target / path.relative_to(prefix)
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(i) as src, open(dst, "wb") as out:
                        shutil.copyfileobj(src, out)
        except zipfile.BadZipFile:
            raise ServiceError("The OpenRGB zip can't be read.") from None


# ---- updates ---------------------------------------------------------------------------------------------

def _plain_path(value, what: str) -> Path:
    """A path a client sent: an absolute drive path of a plain file, nothing else. Not \\\\.\\pipe\\x or a
    device or a network share (opening those as SYSTEM could hang or reach somewhere nobody meant)."""
    if not isinstance(value, str) or not value or len(value) > MAX_PATH_TEXT or "\0" in value:
        raise ServiceError(f"The {what} path isn't valid.")
    if len(value) < 4 or not (value[0].isalpha() and value[1:3] in (":\\", ":/")) or ":" in value[2:]:
        raise ServiceError(f"The {what} path must be a full path on a drive.")
    path = Path(value)
    if not os.path.isfile(path):
        raise ServiceError(f"The {what} file isn't there.")
    return path


class UpdateInstaller:
    """Checks an update a client points at and starts its installer. The client's files are only read
    (once, into the service's own folder); everything that is decided is decided on the copy."""

    def __init__(self, service_dir: Path, install_dir: Path, *, version: str = VERSION, start=None,
                 protect: Callable[[Path], None] | None = None):
        self.service_dir, self.install_dir, self.version = Path(service_dir), Path(install_dir), version
        self.start = start or _start_installer
        self.protect = protect or (lambda p: winsvc.set_protected_dacl(str(p), STAGE_SDDL))
        self._busy = threading.Lock()
        self._child = None

    def install(self, request: dict, client: "Client") -> None:
        then, zip_arg, sig_arg = request.get("then"), request.get("zip"), request.get("sig")
        if not isinstance(then, str) or then not in THEN:
            raise ServiceError('"then" must be "minimized", "window" or "closed".')
        zip_src, sig_src = _plain_path(zip_arg, "update"), _plain_path(sig_arg, "signature")
        if client.pid is None or client.session is None:
            raise ServiceError("The service couldn't tell which program and Windows session asked.")
        if not self._busy.acquire(blocking=False):
            raise ServiceError("An update is already being installed.")
        try:
            if self._child is not None and self._child.poll() is None:
                raise ServiceError("An update is already being installed.")
            signed, sig_bytes = self._verify_signature(sig_src)
            stage = self.service_dir / "update"
            shutil.rmtree(stage, ignore_errors=True)
            stage.mkdir(parents=True, exist_ok=True)
            self.protect(stage)
            copy = self._copy_checked(zip_src, stage / signed["file"], signed)
            (stage / (signed["file"] + ".sig")).write_bytes(sig_bytes)
            try:
                exe = updater.extract_update(copy, stage / signed["version"])
            except (ValueError, zipfile.BadZipFile) as e:
                raise ServiceError(f"The update can't be used: {e}") from None
            except OSError as e:
                raise ServiceError(f"The update couldn't be unpacked: {e.strerror or e}") from None
            copy.unlink(missing_ok=True)
            args = ["--install-update", str(self.install_dir), "--after", str(client.pid), "--from-service",
                    "--session", str(client.session), *THEN[then]]
            self._child = self.start(str(exe), args, str(exe.parent))
            log.info("Installing %s from %s (asked by pid %s, session %s)", signed["version"], exe, client.pid, client.session)
        finally:
            self._busy.release()

    def _verify_signature(self, sig_path: Path) -> tuple[dict, bytes]:
        try:
            with open(sig_path, "rb") as f:
                data = f.read(signing.MAX_SIG_FILE + 1)
            signed = signing.check(data)        # (the keys built into the app, no others)
        except (OSError, ValueError):
            raise ServiceError("The update's signature file isn't valid.") from None
        version = signed["version"]
        if not updater.SAFE_VERSION.fullmatch(version) or signed["file"] != f"Glowstage-{version}-windows.zip":
            raise ServiceError("The signature is for another download.")
        if updater._version(version) <= updater._version(self.version):
            raise ServiceError("That isn't a newer version than the one installed.")
        if not 0 < signed["size"] <= MAX_ZIP:
            raise ServiceError("The update is far bigger than an update should be.")
        return signed, data

    def _copy_checked(self, src: Path, dst: Path, signed: dict) -> Path:
        """Copy the zip into the service's folder and check the copy against the signed size and SHA-256."""
        sha, got = hashlib.sha256(), 0
        try:
            if os.path.getsize(src) != signed["size"]:
                raise ServiceError("The update isn't the size its signature says.")
            with open(src, "rb") as f, open(dst, "wb") as out:
                while chunk := f.read(1 << 20):
                    got += len(chunk)
                    if got > signed["size"]:
                        break
                    sha.update(chunk)
                    out.write(chunk)
        except OSError as e:
            dst.unlink(missing_ok=True)
            raise ServiceError(f"The update file couldn't be read: {e.strerror or e}") from None
        if got != signed["size"] or sha.hexdigest() != signed["sha256"]:
            dst.unlink(missing_ok=True)
            raise ServiceError("The update doesn't match its signature, so it wasn't installed.")
        return dst


def _start_installer(exe: str, args: list[str], cwd: str):
    """The new Glowstage.exe, as SYSTEM (what the service is), without a window and on its own: it
    stops this service in a moment and must go on running after that."""
    return subprocess.Popen([exe, *args], cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, close_fds=True,
                            creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)


def take_relaunch(directory: Path, now=time.time) -> dict | None:
    """What the installer left for the new service to start: {"session", "args"}. The file is deleted
    first, whatever is in it, so a bad one can't be tried at every start. None when there is none, it
    is more than ten minutes old (a start long after the update means nobody is waiting) or can't be read."""
    path = directory / RELAUNCH_FILE
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as e:
        log.warning("%s can't be read (%s); deleting it", RELAUNCH_FILE, e)
        path.unlink(missing_ok=True)
        return None
    path.unlink(missing_ok=True)
    try:
        info = json.loads(text)
        session, args, at = info["session"], info["args"], float(info["at"])
        if isinstance(session, bool) or not isinstance(session, int) or session < 0:
            raise ValueError("session")
        if not isinstance(args, list) or any(a not in RELAUNCH_ARGS for a in args):
            raise ValueError("args")
    except (ValueError, KeyError, TypeError):
        log.warning("%s isn't what the installer writes; deleted it", RELAUNCH_FILE)
        return None
    if not -60 <= now() - at <= RELAUNCH_MAX_AGE:
        log.info("%s was %.0f seconds old: too late to start Glowstage for it", RELAUNCH_FILE, now() - at)
        return None
    return {"session": session, "args": list(args)}


def start_glowstage(session: int, args: list[str], install_dir: Path = INSTALL_DIR, start=winsvc.start_in_session) -> int:
    """Start Glowstage for the person in `session`: the Glowstage.exe next to this service and no other program."""
    return start(session, str(Path(install_dir) / "Glowstage.exe"), list(args), str(install_dir))


# ---- the watchdog ----------------------------------------------------------------------------------------

def is_crash(code: int | None) -> bool:
    """A native crash (the exit code is an NTSTATUS error, 0xC0000005 for one) or the app's own "I couldn't survive this".
    Not 0xFFFFFFFF (what Stop-Process and .NET's Kill leave) nor 0xC000013A (a console closed with Ctrl+C):
    that is somebody ending it on purpose, like Task Manager's End task (1)."""
    return code is not None and (code == CRASH_EXIT_CODE or (0xC0000000 <= code <= 0xCFFFFFFF and code != 0xC000013A))


@dataclass
class Beat:
    """What a copy that promised a heartbeat said: how often, when it last said hello (the service's own clock), and
    which process it was then (image and start time: a later process with the same pid is another one)."""
    beat: float
    last: float
    image: str
    created: int


class Watchdog:
    """Starts Glowstage again after it crashed. Only a process that said hello is watched, and only a
    crash counts: an exit code of 0, or 1 (Task Manager's End task), or a bye, is somebody quitting it.
    A copy that promised a heartbeat (hello with "beat") and goes silent while it still runs is frozen: it is ended
    and started again as after a crash."""

    def __init__(self, start_app, *, wait=winsvc.wait_process, session_active=winsvc.session_signed_in,
                 shutting_down: Callable[[], bool] = lambda: False, now=time.monotonic, delay: float = RESTART_DELAY,
                 end=winsvc.end_process_if, clock=time.time):
        self.start_app, self.wait, self.session_active = start_app, wait, session_active
        self.shutting_down, self.now, self.delay, self.end = shutting_down, now, delay, end
        self.clock = clock              # (wall time for the new copy's "started again at"; `now` only measures)
        self._lock = threading.Lock()
        self._watched: dict[int, tuple[int, threading.Event]] = {}      # pid -> (session, cancel)
        self._beats: dict[int, Beat] = {}                              # pid -> its heartbeat (only copies that promised one)
        self._last_check: float | None = None
        self._stopped = threading.Event()
        self._beat_thread: threading.Thread | None = None
        self._restarts: dict[int, deque] = {}                          # session -> when it was restarted
        self._threads: list[threading.Thread] = []
        self.shutdown = False           # (Windows is shutting down: nothing is started again)

    def watch(self, pid: int, session: int | None, beat: float | None = None, image: str | None = None,
              created: int | None = None) -> bool:
        """`beat` (seconds between hellos), with the process's `image` and `created` as seen now, only for a copy that
        promises a heartbeat; without them the process is watched for a crash only, never ended for silence."""
        if session is None:
            return False
        with self._lock:
            if beat is not None and image and created is not None:
                old = self._beats.get(pid)
                if old is not None and old.created != created:      # (not the process it was: starts over)
                    stale = self._watched.pop(pid, None)
                    if stale:
                        stale[1].set()
                self._beats[pid] = Beat(float(beat), self.now(), image, created)
            if pid in self._watched:
                return True
            cancel = threading.Event()
            self._watched[pid] = (session, cancel)
            t = threading.Thread(target=self._run, args=(pid, session, cancel), name=f"watch-{pid}", daemon=True)
            self._threads = [x for x in self._threads if x.is_alive()] + [t]
        t.start()
        return True

    def is_watching(self, pid: int | None) -> bool:
        with self._lock:
            return pid in self._watched

    def unwatch(self, pid: int | None) -> None:
        with self._lock:
            entry = self._watched.pop(pid, None)
            self._beats.pop(pid, None)
        if entry:
            entry[1].set()

    def forget_session(self, session: int) -> None:
        """Somebody logged off: whatever ends in their session now is not a crash."""
        with self._lock:
            gone = [pid for pid, (s, _) in self._watched.items() if s == session]
            cancels = [self._watched.pop(pid)[1] for pid in gone]
            for pid in gone:
                self._beats.pop(pid, None)
            self._restarts.pop(session, None)
        for c in cancels:
            c.set()

    def stop(self) -> None:
        self._stopped.set()
        with self._lock:
            cancels = [c for _, c in self._watched.values()]
            self._watched.clear()
            self._beats.clear()
            threads = list(self._threads) + ([self._beat_thread] if self._beat_thread else [])
        for c in cancels:
            c.set()
        for t in threads:
            if t is not threading.current_thread():
                t.join(2)

    # -- the heartbeat -------------------------------------------------------------------------------------

    def start_heartbeat(self, every: float = CHECK_EVERY) -> None:
        with self._lock:
            if self._beat_thread is not None:
                return
            self._beat_thread = t = threading.Thread(target=self._heartbeat_loop, args=(every,), name="heartbeat", daemon=True)
        t.start()

    def _heartbeat_loop(self, every: float) -> None:
        while not self._stopped.wait(every):
            try:
                self.check()
            except Exception:
                log.exception("The heartbeat check failed")

    def timers_start_over(self, why: str = "") -> None:
        """Every silence timer starts at zero now (the PC slept, or a session changed state)."""
        with self._lock:
            t = self.now()
            for b in self._beats.values():
                b.last = t
        if why:
            log.info("Heartbeat timers start over: %s", why)

    def check(self) -> list[int]:
        """One look at the heartbeats; the pids it ended (and started Glowstage again for)."""
        t = self.now()
        with self._lock:
            before, self._last_check = self._last_check, t
            gap = 0.0 if before is None else t - before
            if gap > CLOCK_GAP:
                for b in self._beats.values():
                    b.last = t
                due = None
            else:
                due = [(pid, self._watched[pid][0], b) for pid, b in self._beats.items()
                       if pid in self._watched and t - b.last >= max(SILENT_AFTER, 3 * b.beat)]
        if due is None:
            log.info("The service's own clock jumped %.0f seconds (the PC slept?): heartbeat timers start over", gap)
            return []
        return [pid for pid, session, b in due if self._end_frozen(pid, session, b)]

    def _end_frozen(self, pid: int, session: int, b: Beat) -> bool:
        if self.shutdown or self.shutting_down():
            return False
        if not self.session_active(session):
            log.info("Glowstage (pid %s) is silent, but nobody is signed in to session %s: leaving it", pid, session)
            b.last = self.now()
            return False
        with self._lock:
            times = self._restarts.setdefault(session, deque())
            while times and self.now() - times[0] >= RESTART_WINDOW:
                times.popleft()
            if len(times) >= RESTART_LIMIT:
                log.error("Glowstage (pid %s) is frozen, but it was started again %s times in %.0f minutes in session %s: "
                          "leaving it", pid, RESTART_LIMIT, RESTART_WINDOW / 60, session)
                b.last = self.now()
                return False
            entry = self._watched.get(pid)
            if entry is None or self._beats.get(pid) is not b:
                return False                # (a bye, or a newer hello, came first)
            del self._watched[pid]
            del self._beats[pid]
            silent = self.now() - b.last
        entry[1].set()                      # (the watch of this pid ends: its end is no crash)
        log.error("Glowstage (pid %s) is frozen: no hello for %.0f seconds although it runs; ending it", pid, silent)

        def same(image: str | None, created: int | None) -> bool:
            return bool(image) and _norm(image) == _norm(b.image) and created == b.created
        try:
            result = self.end(pid, same)
        except Exception:
            log.exception("Ending the frozen Glowstage (pid %s) failed", pid)
            result = "failed"
        if result != "ended":
            if result == "failed":
                log.error("The frozen Glowstage (pid %s) could not be ended: watching it again", pid)
                self.watch(pid, session, b.beat, b.image, b.created)
            else:
                log.info("Pid %s is no longer that Glowstage process (it ended, or the pid is another program's): "
                         "nothing ended, nothing started", pid)
            return False
        log.warning("Ended the frozen Glowstage (pid %s)", pid)
        self._restart(session, self._stopped, "frozen")
        return True

    def _run(self, pid: int, session: int, cancel: threading.Event) -> None:
        try:
            code = self.wait(pid, cancel)
            if cancel.is_set():
                return
            with self._lock:
                if self._watched.get(pid, (None, None))[1] is not cancel:
                    return
                del self._watched[pid]
                self._beats.pop(pid, None)
            if code is None:
                log.info("Glowstage (pid %s) ended and its exit code can't be read; not starting it again", pid)
            elif not is_crash(code):
                log.info("Glowstage (pid %s) ended with code %s: not a crash", pid, code)
            else:
                log.warning("Glowstage (pid %s) crashed (exit code 0x%X)", pid, code)
                self._restart(session, cancel, "crash")
        except Exception:
            log.exception("Watching Glowstage (pid %s) failed", pid)

    def _restart(self, session: int, cancel: threading.Event, why: str) -> None:
        if cancel.wait(self.delay):
            return          # (the service is stopping)
        if self.shutdown or self.shutting_down():
            log.info("Windows is shutting down: not starting Glowstage again")
            return
        if not self.session_active(session):
            log.info("Nobody is signed in to session %s any more: not starting Glowstage again", session)
            return
        with self._lock:
            times = self._restarts.setdefault(session, deque())
            while times and self.now() - times[0] >= RESTART_WINDOW:
                times.popleft()
            if len(times) >= RESTART_LIMIT:
                log.error("Glowstage crashed %s times in %.0f minutes in session %s: giving up on starting it again",
                          RESTART_LIMIT, RESTART_WINDOW / 60, session)
                return
            times.append(self.now())
        try:
            new = self.start_app(session, [*APP_RESTART_ARGS, restarted.argument(why, self.clock())])
            log.info("Started Glowstage again in session %s (pid %s)", session, new)
        except OSError as e:
            log.error("Couldn't start Glowstage again in session %s: %s", session, e)


# ---- the requests ---------------------------------------------------------------------------------------

@dataclass
class Client:
    """Who is on the other end of the pipe: from Windows (GetNamedPipeClientProcessId), never from the request."""
    pid: int | None
    session: int | None = None


class Requests:
    def __init__(self, keeper: OpenRgbKeeper, installer: UpdateInstaller, watchdog: Watchdog, own_exe: Path | None,
                 *, version: str = VERSION, image_path=winsvc.process_image_path, created=winsvc.process_created,
                 lights: service_lights.PlanStore | None = None, last: service_lights.LastStore | None = None):
        self.keeper, self.installer, self.watchdog = keeper, installer, watchdog
        self.last = last
        self.own_exe, self.version, self.image_path, self.created = own_exe, version, image_path, created
        self.lights = lights

    def answer(self, line: bytes, client: Client) -> bytes:
        """One request line in, one answer line out. Never raises."""
        try:
            request = json.loads(line.decode("utf-8"))
            if not isinstance(request, dict):
                raise ServiceError("A request is one JSON object.")
            reply = self.handle(request, client)
        except ServiceError as e:
            reply = {"ok": False, "error": str(e)}
        except (ValueError, RecursionError):
            reply = {"ok": False, "error": "That isn't a request the service understands."}
        except Exception:
            log.exception("A request failed")
            reply = {"ok": False, "error": "The service ran into a problem. Its log has the details."}
        return json.dumps(reply, separators=(",", ":")).encode("utf-8") + b"\n"

    def handle(self, request: dict, client: Client) -> dict:
        cmd = request.get("cmd")
        if cmd == "status":
            return self._with_last({"ok": True, "version": self.version, "openrgb": self.keeper.status(),
                                    "watching": self.watchdog.is_watching(client.pid)})
        if cmd == "openrgb_start":
            port = request.get("port")
            if isinstance(port, bool) or not isinstance(port, int) or not 1024 <= port <= 65535:
                raise ServiceError("The port must be a number from 1024 to 65535.")
            return {"ok": True, "port": self.keeper.start(port)}
        if cmd == "openrgb_stop":
            self.keeper.stop()
            return {"ok": True}
        if cmd == "install_update":
            self.installer.install(request, client)
            return {"ok": True}
        if cmd == "hello":
            return self._with_last({"ok": True, "watching": self._hello(client, self._beat(request))})
        if cmd == "bye":
            self.watchdog.unwatch(client.pid)
            return {"ok": True}
        if cmd == "lights_plan":
            return self._lights_plan(request)
        raise ServiceError("The service doesn't know that request.")

    def _with_last(self, reply: dict) -> dict:
        """The answer, with what the last boot and shutdown did with the lights when there is a result (Setup → App
        shows it; the app hears it with the status and with every hello)."""
        last = self.last.load() if self.last else {}
        if last:
            reply["lights"] = last
        return reply

    def _lights_plan(self, request: dict) -> dict:
        """Keep the plan (checked first, every part of it: it comes from any signed-in user)."""
        if self.lights is None:
            raise ServiceError("This service can't keep a lights plan.")
        try:
            self.lights.update({k: v for k, v in request.items() if k != "cmd"})
        except lightsplan.PlanError as e:
            raise ServiceError(f"That isn't a lights plan: {e}.") from None
        except OSError as e:
            log.error("The lights plan couldn't be saved: %s", e)
            raise ServiceError("The service couldn't keep the lights plan. Its log has the details.") from None
        return {"ok": True}

    @staticmethod
    def _beat(request: dict) -> float | None:
        """The seconds between hellos an app promises ("beat"), None for an older app that promises none."""
        if "beat" not in request:
            return None
        beat = request["beat"]
        if isinstance(beat, bool) or not isinstance(beat, (int, float)) or not 0 < beat <= MAX_BEAT:
            raise ServiceError(f"The beat must be a number of seconds above 0, at most {MAX_BEAT}.")
        return float(beat)

    def _hello(self, client: Client, beat: float | None = None) -> bool:
        """Watched only when the client is the Glowstage.exe installed next to this service (a source checkout is never)."""
        if self.own_exe is None or client.pid is None:
            return False
        path = self.image_path(client.pid)
        if not path or _norm(path) != _norm(self.own_exe):
            return False
        if beat is None:
            return self.watchdog.watch(client.pid, client.session)
        created = self.created(client.pid)
        if created is None:         # (can't tell this process from a later one: watched for a crash only, never ended)
            log.warning("The start time of pid %s can't be read: it is not watched for a heartbeat", client.pid)
            return self.watchdog.watch(client.pid, client.session)
        return self.watchdog.watch(client.pid, client.session, beat=beat, image=path, created=created)


# ---- the pipe -----------------------------------------------------------------------------------------

class PipeServer:
    """Accepts clients on the pipe and hands each to a thread of its own (a few at most)."""

    def __init__(self, name: str, answer: Callable[[bytes, Client], bytes], *, win=winsvc, sddl: str = PIPE_SDDL,
                 read_timeout: float = READ_TIMEOUT, max_clients: int = MAX_CLIENTS, connect_wait: float = float("inf"),
                 retry_every: float = PIPE_RETRY, error_wait: float = 1.0):
        self.name, self.answer, self.win, self.sddl = name, answer, win, sddl
        self.read_timeout = read_timeout
        self.retry_every, self.error_wait = retry_every, error_wait     # (seconds: between tries at the first instance; after a problem in the loop)
        self.connect_wait = connect_wait        # (how long one wait for a client lasts before it starts again: the tests shorten it)
        self._slots = threading.BoundedSemaphore(max_clients)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        """Make the pipe and start accepting. False when the name is taken for now (an older process may hold it a
        moment after a fast stop and start): the service goes on and tries again in the background."""
        try:
            first = self._instance(True)
        except OSError as e:
            log.error("THE PIPE %s COULD NOT BE CREATED (%s). Another program may already be using that name; the "
                      "service keeps running and tries again every %g seconds, so Glowstage can't ask it for "
                      "anything until that works.", self.name, e, self.retry_every)
            self._thread = threading.Thread(target=self._retry_first, name="pipe-retry", daemon=True)
            self._thread.start()
            return False
        self._thread = threading.Thread(target=self._serve, args=(first,), name="pipe", daemon=True)
        self._thread.start()
        return True

    def _retry_first(self) -> None:
        """Try the first instance again until it works (quietly after the first failure) or the service stops."""
        while not self._stop.wait(self.retry_every):
            try:
                first = self._instance(True)
            except Exception as e:
                log.debug("The pipe %s still can't be created (%s)", self.name, e)
                continue
            log.info("The pipe %s is made now", self.name)
            self._serve(first)
            return

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(5)

    def _instance(self, first: bool):
        handle = self.win.create_pipe_instance(self.name, first, self.sddl, PIPE_BUFFER)
        return self.win.PipeEnd(handle)

    def _serve(self, end) -> None:
        while not self._stop.is_set():
            connected = None
            try:
                try:
                    came = end.connect(self._stop, self.connect_wait)
                except OSError as e:
                    log.warning("The pipe stopped waiting for a client (%s)", e)
                    end.close()
                    end = self._next()
                    if end is None:
                        return
                    continue
                if not came:
                    if self._stop.is_set():
                        end.close()
                        return
                    # No client came in that time. That is no reason to stop: before 0.9.14 a wait gave up
                    # after an hour and the pipe was gone until the service restarted ("can't be reached").
                    continue
                connected, end = end, None
                end = self._next()      # (the next one waits before this one is handled: no gap for a client)
                handed, connected = connected, None
                self._dispatch(handed)
                if end is None:
                    return
            except Exception:
                # Whatever it was, the pipe goes on (a thread that ends here is a service nobody can reach).
                log.exception("The pipe's loop ran into a problem; it goes on with a new instance")
                self._close_quietly(connected)
                self._close_quietly(end)
                end = None
                self._stop.wait(self.error_wait)
                end = self._next()
                if end is None:
                    return
        self._close_quietly(end)

    @staticmethod
    def _close_quietly(end) -> None:
        if end is not None:
            try:
                end.close()
            except Exception:
                pass

    def _next(self):
        while not self._stop.is_set():
            try:
                return self._instance(False)
            except Exception as e:
                log.warning("Couldn't make a new pipe instance (%s); trying again", e)
                self._stop.wait(1.0)
        return None

    def _dispatch(self, end) -> None:
        """Hand a connected client to a thread of its own. When no thread can be started, the client is let go
        (and its slot given back) instead of ending the pipe."""
        slot = self._slots.acquire(blocking=False)
        try:
            if slot:
                threading.Thread(target=self._handle, args=(end,), name="pipe-client", daemon=True).start()
            else:
                threading.Thread(target=self._turn_away, args=(end,), name="pipe-busy", daemon=True).start()
        except Exception:
            log.exception("A client of the pipe couldn't be handed to a thread")
            if slot:
                self._slots.release()
            try:
                self._finish(end)
            except Exception:
                pass

    def _turn_away(self, end) -> None:
        try:
            end.write(b'{"ok":false,"error":"The service is busy; try again in a moment."}\n', 1.0)
        except OSError:
            pass
        finally:
            self._finish(end)

    def _finish(self, end) -> None:
        try:
            end.disconnect()
        finally:
            end.close()

    def _handle(self, end) -> None:
        try:
            pid = end.client_pid()
            session = self.win.process_session(pid) if pid else None
            line, refusal = self._read_line(end)
            reply = refusal if line is None else self.answer(line, Client(pid, session))
            if end.write(reply, self.read_timeout):
                self._wait_for_close(end)
        except OSError as e:
            log.warning("A client of the pipe went wrong (%s)", e)
        except Exception:
            log.exception("A client of the pipe went wrong")
        finally:
            try:
                self._finish(end)
            finally:
                self._slots.release()

    def _wait_for_close(self, end, seconds: float = 2.0) -> None:
        """The client closes its end once it has read the answer. Disconnecting before that would throw
        away an answer it hasn't read yet, so wait for it (anything more it sent meanwhile is read and dropped)."""
        end_at = time.monotonic() + seconds
        while (left := end_at - time.monotonic()) > 0:
            if not end.read(4096, left):
                return

    def _read_line(self, end) -> tuple[bytes | None, bytes]:
        """(the request line, b"") or, when the client sent too much or too slowly, (None, the answer to give instead)."""
        too_big = b'{"ok":false,"error":"That request is too big."}\n'
        deadline = time.monotonic() + self.read_timeout
        buf = b""
        while b"\n" not in buf:
            if len(buf) > MAX_REQUEST:
                return None, too_big
            left = deadline - time.monotonic()
            chunk = end.read(4096, left) if left > 0 else None
            if chunk is None:
                return None, b'{"ok":false,"error":"The request didn\'t arrive in time."}\n'
            if not chunk:       # (the client closed: what came is the request)
                break
            buf += chunk
        line = buf.split(b"\n", 1)[0]
        return (None, too_big) if len(line) > MAX_REQUEST else (line, b"")


# ---- the service as a whole -------------------------------------------------------------------------------

class Service:
    def __init__(self, service_dir: Path = SERVICE_DIR, pipe_name: str = SERVICE_PIPE, install_dir: Path = INSTALL_DIR,
                 openrgb_dir: Path = SECURE_OPENRGB_DIR, win=winsvc, own_exe: Path | None = None, **parts):
        self.service_dir, self.pipe_name, self.install_dir = Path(service_dir), pipe_name, Path(install_dir)
        self.openrgb_dir, self.win = Path(openrgb_dir), win
        self.own_exe = own_exe if own_exe is not None else (Path(sys.executable) if FROZEN else None)
        self.parts = parts          # (fakes for the tests: keeper, installer, watchdog)
        self.pipe: PipeServer | None = None
        self.watchdog: Watchdog | None = None
        self.keeper = None
        self.lights: service_lights.PlanStore | None = None
        self.last: service_lights.LastStore | None = None
        self._shutdown = False              # (Windows is shutting down: stop() switches the planned lights off first)
        self._boot_stop = threading.Event()
        self._boot_thread: threading.Thread | None = None

    def prepare(self) -> None:
        prepare_dir(self.service_dir, self.win)

    def start(self) -> None:
        self.watchdog = self.parts.get("watchdog") or Watchdog(
            lambda session, args: start_glowstage(session, args, self.install_dir, self.win.start_in_session),
            wait=self.win.wait_process, session_active=self.win.session_signed_in, shutting_down=_windows_shutting_down,
            end=getattr(self.win, "end_process_if", winsvc.end_process_if))
        keeper = self.keeper = self.parts.get("keeper") or OpenRgbKeeper(self.openrgb_dir, self.service_dir)
        installer = self.parts.get("installer") or UpdateInstaller(self.service_dir, self.install_dir)
        self.lights = self.parts.get("lights") or service_lights.PlanStore(self.service_dir)
        self.last = self.parts.get("last") or service_lights.LastStore(self.service_dir)
        requests = Requests(keeper, installer, self.watchdog, self.own_exe, lights=self.lights, last=self.last,
                            created=getattr(self.win, "process_created", winsvc.process_created))
        self.pipe = PipeServer(self.pipe_name, requests.answer, win=self.win)
        self.pipe.start()
        beating = getattr(self.watchdog, "start_heartbeat", None)
        if beating:
            beating()
        self._relaunch()
        self._start_boot_lights()
        shutil.rmtree(self.service_dir / "update", ignore_errors=True)      # (an installer still running from there keeps its files)

    def _nobody_signed_in(self) -> bool:
        """True only when Windows says nobody is: a list of sessions it can't give is "somebody may be"."""
        ask = getattr(self.win, "any_session_signed_in", None)
        if ask is None:
            return False
        try:
            return not ask()
        except Exception as e:
            log.warning("Couldn't tell whether somebody is signed in (%s); taking it that somebody is", e)
            return False

    def _start_boot_lights(self) -> None:
        """The PC started and nobody has signed in yet: put the lights back as the plan has them, with the OpenRGB
        this service keeps (when it is there already: never a download now). On a thread of its own, so the
        service is running at once. A service that starts while somebody is signed in (an update, a restart
        of the service) leaves the lights alone: they are theirs."""
        try:
            entries = self.lights.load()["boot"] if self.lights else []
            if not entries:
                return
            if not self._nobody_signed_in():
                log.info("Boot lights: somebody is signed in, so they are left as they are")
                return
            if not self.keeper.installed():
                log.info("Boot lights: OpenRGB isn't in %s yet, so there are no lights to set", self.openrgb_dir)
                return
        except Exception:
            log.exception("Boot lights couldn't be planned")
            return
        self._boot_thread = threading.Thread(target=self._boot_lights, args=(entries,), name="boot-lights", daemon=True)
        self._boot_thread.start()

    def _boot_lights(self, entries: list[dict]) -> None:
        try:
            status = self.keeper.status()
            port = status.get("port") if status.get("running") else None
            port = port or service_lights.pick_port()
            self.keeper.start(port)
            result: dict = {}
            n = service_lights.apply_boot(entries, port, stop=self._boot_stop, nobody_signed_in=self._nobody_signed_in,
                                          result=result, **self.parts.get("lights_io", {}), **self.parts.get("lights_boot", {}))
            log.info("Boot lights: %d of %d controllers set", result.get("done", n), len(entries))
            if result.get("ended") != "stopped":        # (the service ending is not a result of the boot)
                self._keep_last("boot", result)
        except Exception:
            log.exception("Boot lights failed")

    def _lights_off(self) -> None:
        """Windows is shutting down: switch off the controllers of the plan (about three seconds at most, whatever happens)."""
        try:
            keys = self.lights.load()["shutdown_off"] if self.lights else []
            if not keys:
                return
            status = self.keeper.status() if self.keeper else {}
            port = status.get("port") if status.get("running") else None
            if not port:
                log.info("Shutdown: the service's OpenRGB isn't running, so it can't switch lights off")
                return
            result: dict = {}
            service_lights.switch_off(keys, port, result=result, **self.parts.get("lights_io", {}), **self.parts.get("lights_off", {}))
            self._keep_last("shutdown", result)
        except Exception:
            log.exception("Shutdown: switching the lights off failed")

    def _keep_last(self, kind: str, result: dict) -> None:
        """Remember what this boot or shutdown did (in memory and in the service's folder); never a reason to fail."""
        try:
            if self.last:
                self.last.save(kind, {**result, "at": time.time()})
        except Exception:
            log.exception("The result of the %s lights couldn't be kept", kind)

    def _relaunch(self) -> None:
        """After an update the installer asked for Glowstage to be started again for the person who was using it."""
        info = take_relaunch(self.service_dir)
        if info is None:
            return
        try:
            if not self.win.session_signed_in(info["session"]):
                log.info("Nobody is signed in to session %s: not starting Glowstage after the update", info["session"])
                return
            start_glowstage(info["session"], info["args"], self.install_dir, self.win.start_in_session)
            log.info("Started Glowstage in session %s after the update", info["session"])
        except OSError as e:
            log.error("Couldn't start Glowstage after the update: %s", e)

    def session_logged_off(self, session: int) -> None:
        if self.watchdog:
            self.watchdog.forget_session(session)

    def session_changed(self) -> None:
        """A session locked, unlocked, connected or disconnected: whatever was quiet meanwhile gets its time again."""
        restart = getattr(self.watchdog, "timers_start_over", None)
        if restart:
            restart("a session changed state")

    def windows_shutting_down(self) -> None:
        self._shutdown = True
        self._boot_stop.set()
        if self.watchdog:
            self.watchdog.shutdown = True

    def stop(self) -> None:
        """OpenRGB is left running (the lights stay while an update goes in); the next start finds it again by its path.
        Only when Windows shuts down are the planned lights switched off first (and then OpenRGB goes with the PC)."""
        self._boot_stop.set()
        if self._shutdown:
            self._lights_off()
        if self.pipe:
            self.pipe.stop()
        if self.watchdog:
            self.watchdog.stop()


def _windows_shutting_down() -> bool:
    try:
        from . import winutil
        return winutil.shutting_down()
    except Exception:
        return False


class Host:
    """The service control manager's side: what to answer its controls, and the states it is told."""

    def __init__(self, service: Service, win=winsvc, logging_setup=setup_logging):
        self.service, self.win, self.logging_setup = service, win, logging_setup
        self.stopping = threading.Event()
        self.exit_code = 0
        self.status = None

    def on_control(self, control: int, event_type: int, session: int | None) -> int:
        w = self.win
        if control in (winsvc.SERVICE_CONTROL_STOP, winsvc.SERVICE_CONTROL_PRESHUTDOWN):
            if control == winsvc.SERVICE_CONTROL_PRESHUTDOWN:
                self.service.windows_shutting_down()
            self.stopping.set()
            return winsvc.NO_ERROR
        if control == winsvc.SERVICE_CONTROL_SESSIONCHANGE:
            if event_type == winsvc.WTS_SESSION_LOGOFF and session is not None:
                self.service.session_logged_off(session)
            else:
                self.service.session_changed()
            return winsvc.NO_ERROR
        if control == winsvc.SERVICE_CONTROL_INTERROGATE:
            return winsvc.NO_ERROR
        return winsvc.ERROR_CALL_NOT_IMPLEMENTED

    def service_main(self, argv: list[str]) -> None:
        w = self.win
        self.status = w.register_handler(SERVICE_NAME, self.on_control)
        self.status.set(winsvc.SERVICE_START_PENDING, wait_hint_ms=15000)
        logging_ready = False
        try:
            self.service.prepare()
            self.logging_setup(self.service.service_dir)
            logging_ready = True
            log.info("Glowstage Service %s starting (%s)", VERSION, self.service.install_dir)
            self.service.start()
        except Exception:
            try:
                log.exception("Glowstage Service couldn't start")
                if not logging_ready:     # (no service log yet: the reason goes to a file next to the service's folder)
                    write_start_failure(self.service.service_dir, traceback.format_exc())
            finally:
                self.exit_code = 1
                self.status.set(winsvc.SERVICE_STOPPED, exit_code=1)
            return
        self.status.set(winsvc.SERVICE_RUNNING, accepted=winsvc.SERVICE_ACCEPT_STOP | winsvc.SERVICE_ACCEPT_PRESHUTDOWN | winsvc.SERVICE_ACCEPT_SESSIONCHANGE)
        log.info("Glowstage Service is running")
        self.stopping.wait()
        self.status.set(winsvc.SERVICE_STOP_PENDING, wait_hint_ms=15000)
        try:
            self.service.stop()
        except Exception:
            log.exception("Stopping the service didn't go well")
        log.info("Glowstage Service stopped")
        self.status.set(winsvc.SERVICE_STOPPED)


def write_start_failure(service_dir, text: str, now=time.time) -> None:
    """The service couldn't prepare its folder or its log, so there is no service.log: write why next to the folder
    (ProgramData\\Glowstage\\service-start.log). A link in that place is never followed (a user may have made
    the folder, which is one reason the start can fail); the file is cut short when it grows."""
    try:
        folder = Path(service_dir).parent
        target = folder / "service-start.log"
        folder.mkdir(parents=True, exist_ok=True)
        for p in (folder, target):
            if os.path.lexists(p) and (p.is_symlink() or p.is_junction()):
                return
        mode = "a"
        if target.exists() and target.stat().st_size > 100_000:
            mode = "w"
        with open(target, mode, encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now()))} Glowstage Service couldn't start\n{text}\n")
    except Exception:
        pass


def _log_thread_exception(args) -> None:
    """A thread ended on an exception nobody caught: the service has no console (sys.stderr is None), so the log gets it."""
    if args.exc_type is SystemExit:
        return
    name = args.thread.name if args.thread else "?"
    log.error("The thread %s ended on an exception", name, exc_info=(args.exc_type, args.exc_value, args.exc_traceback))


def main(win=winsvc) -> int:
    """`Glowstage.exe --service`: hand the process to Windows' service manager. Returns the exit code of the process."""
    threading.excepthook = _log_thread_exception
    host = Host(Service(win=win), win)
    code = win.run_dispatcher(SERVICE_NAME, host.service_main)
    if code == winsvc.ERROR_FAILED_SERVICE_CONTROLLER_CONNECT:
        # Started by hand (a double-click, a console), not by Windows: there is nobody to report to.
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        log.error("Glowstage Service is started by Windows, not by hand. Start it from Services, or with: sc start %s", SERVICE_NAME)
        return 2
    if code:
        log.error("The service control manager refused the service (Windows error %s)", code)
        return 1
    return host.exit_code
