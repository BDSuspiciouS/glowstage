"""Updating with one click: Glowstage gets the new version from its GitHub release, checks it and
puts it in place of itself.

1. Download the release's signature file and check it against the maker's key written into the
   app (signing.py): it names the version, the zip and its SHA-256. Then download the zip from
   github.com (only this project's releases) and check it against that SHA-256 and size, and
   against what GitHub lists for it. Nothing unsigned is installed, so a GitHub account in the
   wrong hands can't push an update.
2. Unpack it into %LOCALAPPDATA%\\Glowstage\\update\\<version>.
3. Start the NEW Glowstage.exe from there with --install-update <folder> --after <pid>, and close.
4. That copy waits for the old one to close, moves the old files aside (into _old), copies itself
   into the folder, and starts it. If anything can't be copied it puts the old files back and
   starts the old version, so a failed update never leaves a broken app.

Settings, lights and presets live in %APPDATA%\\Glowstage and stay as they are. Only the built
app (Glowstage.exe) can update itself; from a source checkout the update note links to GitHub.

With "New versions: Install by themselves" (AutoUpdate below) steps 1 and 2 run quietly in the
background as soon as a new version is known, and step 3 waits for a moment that bothers nobody.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from pathlib import Path

from . import servicelink, signing
from .paths import DATA_DIR, FROZEN, INSTALL_DIR, REPO, SERVICE_DIR, SERVICE_NAME, SETUP_APP_ID, VERSION

log = logging.getLogger(__name__)

LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
UPDATE_DIR = DATA_DIR / "update"
EXE = "Glowstage.exe"
READY_FILE = "ready.json"       # in UPDATE_DIR: written once a download is checked and unpacked
IDLE_AFTER = 20 * 60            # seconds without a key or mouse move before it may restart by itself
LOOK_EVERY = 10.0               # seconds the window's answer about the files here is kept (it asks every second)
LOOK_WAIT = 0.25                # and how long it waits for a newer one: a busy or sleeping disk must never hold it up
TICK = 60                       # how often the automatic update looks at the situation
RETRY_AFTER = 24 * 3600         # a download that failed is tried again a day later
MAX_UNPACKED = 1_500_000_000    # the unpacked app is a few hundred MB at most: a zip claiming more is a bomb
SAFE_VERSION = re.compile(r"\d+(\.\d+){1,3}([-+][0-9A-Za-z.]{1,20})?")   # (it ends up in file and folder names)


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3]) or (0,)


WRITABLE_CACHE = 60.0       # seconds the answer for a folder is kept (the page asks about every second)
_writable_seen: dict[str, tuple[float, bool]] = {}
_writable_lock = threading.Lock()
_probe_count = itertools.count()


def _writable(folder: Path) -> bool:
    key = os.path.normcase(str(folder))
    now = time.monotonic()
    with _writable_lock:
        seen = _writable_seen.get(key)
        if seen and now - seen[0] < WRITABLE_CACHE:
            return seen[1]
    # (a name of its own per call: two probes at once must not delete each other's file)
    probe = folder / f".glowstage-write-test-{os.getpid()}-{threading.get_ident()}-{next(_probe_count)}"
    try:
        probe.write_bytes(b"")
        probe.unlink()
        ok = True
    except OSError:
        ok = False
    with _writable_lock:
        _writable_seen[key] = (now, ok)
    return ok


def via_service() -> bool:
    """The built app sits in a folder it may not write to (Program Files, from the setup) and Glowstage
    Service is there: the service puts the update in place."""
    return FROZEN and not _writable(INSTALL_DIR) and servicelink.available()


def can_install(folder: Path = INSTALL_DIR) -> bool:
    """The built app, in a folder it may write to, or with Glowstage Service to do the writing."""
    if not FROZEN:
        return False
    return _writable(folder) or servicelink.available()


def sig_file(package: Path) -> Path:
    """Where the signature text of a downloaded zip is kept: next to it."""
    return package.with_name(package.name + ".sig")


def idle_seconds() -> float | None:
    """Seconds since the last key or mouse move on this PC (GetLastInputInfo); None when Windows won't say."""
    try:
        import ctypes
        from ctypes import wintypes as wt

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]

        info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        kernel32.GetTickCount.restype = wt.DWORD
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return None
        return ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0   # (the tick count wraps after 49 days)
    except Exception:
        return None


def ready_update() -> dict | None:
    """A download that was checked and is newer than this app: {"version", "exe"}, else None. "exe" is the
    unpacked new Glowstage.exe, or, when Glowstage Service is to install it (the app's folder can't be written
    to), the checked zip with its signature next to it. The files are looked at again here, so a folder
    somebody cleaned out is never offered."""
    try:
        info = json.loads((UPDATE_DIR / READY_FILE).read_text(encoding="utf-8"))
        version, exe = str(info["version"]), Path(info["exe"])
        if (_version(version) > _version(VERSION) and exe.is_file() and exe.resolve().is_relative_to(UPDATE_DIR.resolve())
                and (exe.suffix.lower() != ".zip" or sig_file(exe).is_file())):
            return {"version": version, "exe": exe}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


class Updater:
    def __init__(self, on_change, quit_app):
        self.on_change = on_change
        self.quit_app = quit_app          # (show_window: bool) -> None: close the app for the swap
        self.state = "idle"               # idle, downloading, checking, installing, failed
        self.progress = 0.0
        self.message = ""
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()      # the window's button and the automatic update can come at once
        self._quiet = False                       # the running download is the background one
        self._then_install: bool | None = None   # "Update now" came in during that one: show the window after?
        self._look_lock = threading.Lock()
        self._looking: threading.Event | None = None         # set when the look that is under way is done
        self._looked_at: float | None = None
        self._looked = ("", False)                # what the last look found: (the version that is ready, can_install())

    def describe(self) -> dict:
        ready, installable = self._look()
        return {"state": self.state, "progress": round(self.progress, 3), "message": self.message,
                "canInstall": installable, "ready": ready}

    def _look(self) -> tuple[str, bool]:
        """What the disk says about an update, for the window, which asks every second. Reading it each time made
        the window wait for the disk: seconds, when that is busy or a virus scanner holds the file. So the answer
        is kept for a while and looked up again on a thread of its own; when that takes long, the window gets
        the last answer meanwhile. (Installing never goes by this one: it looks at the files itself.)"""
        with self._look_lock:
            old = self._looked_at is None or time.monotonic() - self._looked_at >= LOOK_EVERY
            if not old or self._looking:
                return self._looked
            done = self._looking = threading.Event()
            threading.Thread(target=self._look_at_disk, args=(done,), name="update-look", daemon=True).start()
        done.wait(LOOK_WAIT)
        with self._look_lock:
            return self._looked

    def _look_at_disk(self, done: threading.Event) -> None:
        found = None
        try:
            ready = ready_update()
            found = (ready["version"] if ready else "", can_install())
        except Exception:
            log.debug("Update: couldn't look at the files", exc_info=True)
        with self._look_lock:
            if self._looking is done:             # (the files changed since it began: a newer look has the say)
                self._looking = None
                self._looked_at = time.monotonic()
                if found is not None:
                    self._looked = found
        done.set()

    def _look_again(self) -> None:
        """The files here changed: the next question looks at them again."""
        with self._look_lock:
            self._looking = self._looked_at = None

    def start(self, show_window: bool, latest_url: str = LATEST_URL) -> None:
        """Update now: with the files already here it goes straight to the swap, else it downloads first."""
        with self._start_lock:
            if self._thread and self._thread.is_alive():
                if self._quiet:      # the quiet download is under way: let it carry on, then install
                    self._then_install = show_window
                    self._set("downloading", 0.0, "Getting the new version…")
                return
            self._set("downloading", 0.0, "Getting the new version…")
            self._thread = threading.Thread(target=self._run, args=(show_window, latest_url), name="update", daemon=True)
            self._thread.start()

    def start_quiet(self, latest_url: str = LATEST_URL) -> None:
        """Download and check the new version without a word in the window (the automatic update)."""
        with self._start_lock:
            if self._thread and self._thread.is_alive():
                return
            self._quiet, self._then_install = True, None
            self._thread = threading.Thread(target=self._run_quiet, args=(latest_url,), name="update-quiet", daemon=True)
            self._thread.start()

    def _run_quiet(self, latest_url: str) -> None:
        try:
            self.prepare(latest_url, quiet=True)
        except Exception as e:      # nothing to show: the next try is tomorrow, and a failed check never installs
            log.info("Automatic update: the download didn't work (%s)", e)
            asked = self._then_install is not None
            self._quiet = False
            if asked:     # (somebody pressed "Update now" meanwhile: they hear about it)
                self._set("failed", 0.0, f"The update didn't work: {e}. Your Glowstage is unchanged.")
            return
        log.info("Automatic update: the new version is downloaded and checked")
        asked, self._quiet = self._then_install, False
        if asked is not None:
            self._run(asked, latest_url)
        else:
            self.on_change()

    def launch_install(self, exe: Path, show_window: bool, stay_closed: bool = False) -> None:
        """Start the new copy so it swaps itself in once this one has closed. With a zip (the folder can't be
        written to) Glowstage Service does it all: it checks the signature itself, installs, and starts
        Glowstage again. Raises when the service says no, with its words for the user."""
        if exe.suffix.lower() == ".zip":
            then = "closed" if stay_closed else "window" if show_window else "minimized"
            if not servicelink.install_update(exe, sig_file(exe), then):
                raise RuntimeError(servicelink.last_error().rstrip(".") or "Glowstage Service couldn't install it")
            return
        extra = ["--stay-closed"] if stay_closed else [] if show_window else ["--minimized"]
        subprocess.Popen([str(exe), "--install-update", str(INSTALL_DIR), "--after", str(os.getpid()), *extra],
                         cwd=str(exe.parent),
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)

    def _set(self, state: str, progress: float | None = None, message: str | None = None) -> None:
        self.state = state
        if progress is not None:
            self.progress = progress
        if message is not None:
            self.message = message
        self.on_change()

    def _run(self, show_window: bool, latest_url: str) -> None:
        try:
            ready = ready_update()      # (already downloaded and checked, maybe by the automatic update)
            exe = ready["exe"] if ready else self.prepare(latest_url)
            self._set("installing", 1.0, "Installing: Glowstage restarts in a moment…")
            log.info("Update: starting %s to install it", exe)
            self.launch_install(exe, show_window)
            time.sleep(0.5)
            self.quit_app()
        except Exception as e:
            log.warning("Update failed: %s", e)
            self._set("failed", 0.0, f"The update didn't work: {e}. Your Glowstage is unchanged.")

    def prepare(self, latest_url: str = LATEST_URL, quiet: bool = False) -> Path:
        """Download, check and unpack the latest release. Returns the new Glowstage.exe. Quiet: the
        window hears nothing until it is done."""
        (UPDATE_DIR / READY_FILE).unlink(missing_ok=True)     # (not "ready" while this runs, nor if it fails)
        self._look_again()
        req = urllib.request.Request(latest_url, headers={"User-Agent": f"Glowstage/{VERSION}",
                                                          "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            rel = json.loads(r.read(500_000))
        version = str(rel.get("tag_name", "")).lstrip("v")
        if not SAFE_VERSION.fullmatch(version):     # (a tag like "1.0/../../x" must never become a path)
            raise ValueError("the release has an odd version name")
        if _version(version) <= _version(VERSION):
            raise ValueError("there is no newer version")
        name = f"Glowstage-{version}-windows.zip"
        asset = next((a for a in rel.get("assets", []) if a.get("name") == name), None)
        if not asset:
            raise ValueError(f"the release has no {name}")
        sig_asset = next((a for a in rel.get("assets", []) if a.get("name") == name + ".sig"), None)
        if not sig_asset:
            raise ValueError("the release isn't signed, so it can't be trusted")
        local = latest_url.startswith("http://127.0.0.1")
        url, sig_url = str(asset.get("browser_download_url", "")), str(sig_asset.get("browser_download_url", ""))
        if not (url.startswith(DOWNLOADS) and sig_url.startswith(DOWNLOADS)) and not local:
            raise ValueError("the download isn't on Glowstage's GitHub page")
        # The signature says what the zip is: its version, name, size and SHA-256. GitHub's own listing
        # has to agree with it (a listing from somewhere else could say anything).
        sig_text = self._signature_file(sig_url)
        signed = signing.check(sig_text)
        if signed["version"] != version or signed["file"] != name:
            raise ValueError("the signature is for another download")
        size, sha = signed["size"], signed["sha256"]
        listed_size, digest = int(asset.get("size") or 0), str(asset.get("digest") or "")
        if listed_size != size or (digest and digest.lower() != "sha256:" + sha):
            raise ValueError("the download doesn't match its signature")

        UPDATE_DIR.mkdir(parents=True, exist_ok=True)
        zip_path = UPDATE_DIR / name
        target = UPDATE_DIR / version
        if via_service():
            return self._keep_for_service(url, zip_path, sig_text, size, sha, version, quiet)
        try:
            self._fetch(url, zip_path, size, "sha256:" + sha, quiet)
            shutil.rmtree(target, ignore_errors=True)
            with zipfile.ZipFile(zip_path) as z:
                root = target.resolve()
                if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                    raise ValueError("the download unpacks to far more than an update should")
                for member in z.namelist():   # nothing may land outside the update folder
                    if not (target / member).resolve().is_relative_to(root):
                        raise ValueError("the download has unexpected contents")
                z.extractall(target)
            zip_path.unlink(missing_ok=True)
            if not (target / "Glowstage" / EXE).is_file():
                raise ValueError("the download has no Glowstage.exe")
        except BaseException:
            # (a dropped network, a full disk or a PC going to sleep: no half-written zip or folder stays behind)
            zip_path.unlink(missing_ok=True)
            shutil.rmtree(target, ignore_errors=True)
            raise
        exe = target / "Glowstage" / EXE
        (UPDATE_DIR / READY_FILE).write_text(json.dumps({"version": version, "exe": str(exe)}), encoding="utf-8")
        self._look_again()
        return exe

    def _keep_for_service(self, url: str, zip_path: Path, sig_text: bytes, size: int, sha: str, version: str,
                          quiet: bool) -> Path:
        """The app's folder can't be written to, so Glowstage Service installs: download and check the zip as
        usual, but don't unpack it. It stays with its signature next to it (<zip>.sig), which the service
        checks again itself before it unpacks anything. Returns the zip."""
        sig_path = sig_file(zip_path)
        try:
            self._fetch(url, zip_path, size, "sha256:" + sha, quiet)
            if not zipfile.is_zipfile(zip_path):
                raise ValueError("the download isn't a zip")
            sig_path.write_bytes(sig_text)
        except BaseException:
            zip_path.unlink(missing_ok=True)
            sig_path.unlink(missing_ok=True)
            raise
        (UPDATE_DIR / READY_FILE).write_text(json.dumps({"version": version, "exe": str(zip_path)}), encoding="utf-8")
        self._look_again()
        return zip_path

    def _signature_file(self, url: str) -> bytes:
        """The release's signature file as downloaded."""
        req = urllib.request.Request(url, headers={"User-Agent": f"Glowstage/{VERSION}"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.read(signing.MAX_SIG_FILE + 1)

    def _signature(self, url: str) -> dict:
        """The release's signature file, checked against the maker's key (signing.check)."""
        return signing.check(self._signature_file(url))

    def _fetch(self, url: str, zip_path: Path, size: int, digest: str, quiet: bool) -> None:
        """Download the zip and check it against the size and SHA-256 its signature names."""
        sha = hashlib.sha256()
        got = 0
        req = urllib.request.Request(url, headers={"User-Agent": f"Glowstage/{VERSION}"})
        with urllib.request.urlopen(req, timeout=30) as r, open(zip_path, "wb") as f:
            while chunk := r.read(256 * 1024):
                got += len(chunk)
                if got > size:                  # (more than GitHub lists: stop now, not after filling the disk)
                    break
                f.write(chunk)
                sha.update(chunk)
                if size and not quiet:
                    self.progress = min(0.99, got / size)
                    self.message = f"Getting the new version… {got / 1e6:.0f} of {size / 1e6:.0f} MB"
        if not quiet:
            self._set("checking", 1.0, "Checking the download…")
        problem = ("the download isn't the size it should be" if got != size
                   else "the download doesn't match its signature"
                   if sha.hexdigest() != digest.removeprefix("sha256:").lower() else "")
        if problem:
            raise ValueError(problem)

# ---- the new copy's side: put itself in place of the old one ------------------------------------

def _files(folder: Path) -> list[Path]:
    return [p.relative_to(folder) for p in folder.rglob("*") if p.is_file()]


MARKER = "INSTALLING.json"      # in _old while an install is under way: what moves, so a cut-off one can be undone


def _replace(src: Path, dst: Path, attempts: int) -> None:
    """Move a file (over what is there), a few tries: a virus scanner may hold it for a moment."""
    for i in range(attempts):
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.replace(src, dst)
            return
        except OSError:
            if i == attempts - 1:
                raise
            time.sleep(0.5)


def _still_running(pid: int, marker: Path) -> bool:
    """Another process is busy installing right now (its marker is fresh and it is alive): hands off."""
    try:
        if pid == os.getpid() or time.time() - marker.stat().st_mtime > 15 * 60:    # (an old marker: the pid may be reused)
            return False
        import ctypes
        from ctypes import wintypes as wt
        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.restype = wt.HANDLE
        handle = k32.OpenProcess(0x00100000, False, pid)        # SYNCHRONIZE
        if not handle:
            return False
        alive = k32.WaitForSingleObject(handle, 0) == 0x102     # WAIT_TIMEOUT: it hasn't ended
        k32.CloseHandle(handle)
        return alive
    except Exception:
        return False


def recover_interrupted(target: Path = INSTALL_DIR, attempts: int = 10) -> str | None:
    """An install that was cut off (power cut, process killed) leaves _old with its marker: put the old
    files back and take the half-placed new ones away. Safe to run again if this is cut off too: the
    marker goes last. Returns the version that was cut off, or None (nothing to do, or it didn't work)."""
    old_dir = target / "_old"
    marker = old_dir / MARKER
    try:
        info = json.loads(marker.read_text(encoding="utf-8"))
        if _still_running(int(info.get("pid", 0)), marker):
            return None
        replaces, adds = [Path(r) for r in info["replaces"]], [Path(r) for r in info["adds"]]
        if any(r.is_absolute() or ".." in r.parts for r in replaces + adds):
            raise ValueError("odd file name")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as e:
        log.error("Update: _old holds an install marker that can't be read (%s); leaving it alone", e)
        return None
    log.warning("Update %s was cut off halfway; putting the old version back", info.get("version", "?"))
    try:
        for rel in adds:
            (target / rel).unlink(missing_ok=True)
        for rel in replaces:
            if (old_dir / rel).is_file():       # (not there: it never moved, the old one is still in place)
                _replace(old_dir / rel, target / rel, attempts)
    except OSError as e:
        log.error("Update: couldn't put the old version back (%s); will try again at the next start", e)
        return None
    marker.unlink(missing_ok=True)
    shutil.rmtree(old_dir, ignore_errors=True)
    return str(info.get("version", ""))


def install(source: Path, target: Path, attempts: int = 10) -> bool:
    """Copy the app in `source` over the one in `target`. The old files move aside into
    target/_old first, and come back if anything fails or the install is cut off (see
    recover_interrupted). True when the new version is in place."""
    old_dir = target / "_old"
    recover_interrupted(target, attempts)        # (an earlier cut-off install comes first)
    if (old_dir / MARKER).exists():
        log.error("Update: the old version of an earlier install can't be put back yet; not installing")
        return False
    shutil.rmtree(old_dir, ignore_errors=True)
    # (the exe moves last: until then the old app can still start)
    files = sorted(_files(source), key=lambda r: r.parts == (EXE,))
    replaces = [r for r in files if (target / r).exists()]
    adds = [r for r in files if r not in replaces]
    try:
        old_dir.mkdir(parents=True, exist_ok=True)
        tmp = old_dir / (MARKER + ".tmp")
        tmp.write_text(json.dumps({"version": VERSION, "pid": os.getpid(), "replaces": [r.as_posix() for r in replaces],
                                   "adds": [r.as_posix() for r in adds]}), encoding="utf-8")
        os.replace(tmp, old_dir / MARKER)        # (all or nothing: a half-written marker never counts)
        for rel in files:
            dst = target / rel
            if rel in replaces:
                _replace(dst, old_dir / rel, attempts)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / rel, dst)
    except OSError as e:
        log.error("Update: couldn't install (%s); putting the old version back", e)
        recover_interrupted(target, attempts)
        return False
    (old_dir / MARKER).unlink(missing_ok=True)   # (done: now _old is just leftovers)
    shutil.rmtree(old_dir, ignore_errors=True)
    return True


def extract_update(zip_path: Path, target: Path) -> Path:
    """Unpack a checked update zip into `target` with the rules prepare() uses (nothing may land outside
    the folder, the unpacked size has a limit, Glowstage/Glowstage.exe must be in it). Returns that
    Glowstage.exe. ValueError (or BadZipFile) when the zip isn't an update; the folder is gone then.
    The service (service.py) unpacks the copy of an update it has made and checked in its own folder with this."""
    shutil.rmtree(target, ignore_errors=True)
    try:
        with zipfile.ZipFile(zip_path) as z:
            root = target.resolve()
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise ValueError("the download unpacks to far more than an update should")
            for member in z.namelist():
                if member.startswith(("/", "\\")) or ":" in member or not (target / member).resolve().is_relative_to(root):
                    raise ValueError("the download has unexpected contents")
            z.extractall(target)
        if not (target / "Glowstage" / EXE).is_file():
            raise ValueError("the download has no Glowstage.exe")
    except BaseException:
        shutil.rmtree(target, ignore_errors=True)
        raise
    return target / "Glowstage" / EXE


RELAUNCH_FILE = "relaunch.json"     # in SERVICE_DIR: who the new service starts Glowstage for, and how


def write_relaunch(session: int, args: list[str], directory: Path | None = None, now=time.time) -> None:
    """Leave a note for the service that starts after the install: start Glowstage in this session, with these
    options. Written aside and moved into place, so the service never reads half of it."""
    directory = directory or SERVICE_DIR
    tmp = directory / (RELAUNCH_FILE + ".tmp")
    tmp.write_text(json.dumps({"session": session, "args": args, "at": now()}), encoding="utf-8")
    os.replace(tmp, directory / RELAUNCH_FILE)


def _service_control():
    from . import winsvc
    return winsvc


def run_install(argv: list[str], control=None) -> None:
    """`Glowstage.exe --install-update <folder> --after <pid> [--minimized]`, run from the update folder.

    With --from-service (started by Glowstage Service as SYSTEM, in Windows' session 0, to install into Program
    Files): after the old copy has closed, stop the service (it holds Glowstage.exe and _internal open),
    install, then leave the service a note about which session to start Glowstage in (--session) and start
    the service again, which starts it. This copy never starts the app itself in that mode: it would
    run as SYSTEM, in a session nobody sees. `control` is where the service is stopped and started (winsvc)."""
    from . import winutil
    target = Path(argv[argv.index("--install-update") + 1])
    from_service = "--from-service" in argv
    if "--after" in argv:
        winutil.wait_for_exit(int(argv[argv.index("--after") + 1]), timeout=30)
    source = Path(sys.executable).resolve().parent
    control = control or (_service_control() if from_service else None)
    if from_service:
        try:
            stopped = control.stop_service(SERVICE_NAME, 30)
        except OSError as e:
            stopped = False
            log.warning("Update: couldn't stop the service (%s)", e)
        if not stopped:
            log.warning("Update: the service isn't stopped; trying the install anyway")
    ok = install(source, target)
    log.info("Update %s: %s", "installed" if ok else "failed, the old version is back", target)
    if from_service:
        _hand_back_to_service(argv, ok, control)
        return
    if "--stay-closed" in argv:     # swapped in while Glowstage was being quit: it stays quit, the next start is the new one
        return
    args = [str(target / EXE), *(["--minimized"] if "--minimized" in argv else []), "--updated" if ok else "--update-failed"]
    subprocess.Popen(args, cwd=str(target), creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


def note_version_for_windows(version: str = VERSION, registry=None) -> bool:
    """Windows Settings → Apps shows the version the setup wrote into its uninstall entry. An update that
    Glowstage Service put in place (as SYSTEM, so it may) writes the new one there too, or Apps would keep
    showing the version the setup installed. True when it was written; nothing happens without that entry
    (a copy from the zip has none)."""
    import winreg
    registry = registry or winreg
    key_path = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{SETUP_APP_ID}_is1"
    try:
        with registry.OpenKey(registry.HKEY_LOCAL_MACHINE, key_path, 0,
                              registry.KEY_SET_VALUE | registry.KEY_WOW64_64KEY) as key:
            registry.SetValueEx(key, "DisplayVersion", 0, registry.REG_SZ, version)
        return True
    except OSError as e:
        log.warning("Update: couldn't tell Windows' list of apps about version %s (%s)", version, e)
        return False


def _hand_back_to_service(argv: list[str], ok: bool, control) -> None:
    """The install is over (it worked, or the old version is back): note where Glowstage starts again, then start the service."""
    if ok:
        note_version_for_windows()
    try:
        if "--stay-closed" not in argv:
            session = int(argv[argv.index("--session") + 1]) if "--session" in argv else None
            if session is None:
                log.warning("Update: no session to start Glowstage in")
            else:
                write_relaunch(session, [*(["--minimized"] if "--minimized" in argv else []),
                                         "--updated" if ok else "--update-failed"])
    except (OSError, ValueError, IndexError) as e:
        log.error("Update: couldn't leave the service its note (%s)", e)
    try:
        if not control.start_service(SERVICE_NAME):
            log.error("Update: the service didn't start again")
    except OSError as e:
        log.error("Update: the service didn't start again (%s)", e)


def clean_up() -> None:
    """Remove what earlier updates left (the app runs from its own folder again)."""
    try:
        here = Path(sys.executable).resolve()
        if UPDATE_DIR.is_dir() and UPDATE_DIR.resolve() not in here.parents:
            ready = ready_update()      # a download waiting for its moment stays; everything else goes
            if ready is None:
                shutil.rmtree(UPDATE_DIR, ignore_errors=True)
            else:
                exe = ready["exe"].resolve()
                # (the unpacked folder, or the zip and its signature: a leftover of either kind that isn't it goes)
                keep = {(UPDATE_DIR / READY_FILE).resolve(),
                        *({exe, sig_file(exe)} if exe.suffix.lower() == ".zip" else {exe.parents[1]})}
                for item in UPDATE_DIR.iterdir():
                    if item.resolve() not in keep:
                        shutil.rmtree(item, ignore_errors=True) if item.is_dir() else item.unlink(missing_ok=True)
        if not (INSTALL_DIR / "_old" / MARKER).exists():      # (marked: a cut-off install, kept to be put back)
            shutil.rmtree(INSTALL_DIR / "_old", ignore_errors=True)
    except OSError:
        pass


# ---- installing by itself ---------------------------------------------------------------------

class AutoUpdate:
    """"New versions: Install by themselves" (Setup > App, off unless chosen). Once a new version is known
    it is downloaded and checked quietly, and put in place at a moment that bothers nobody:

    - when Glowstage is quit from the tray (the new copy swaps in after this one has closed, and
      stays closed: you quit it, so it doesn't start up again),
    - at the next start, when Windows shut down while it was waiting (a shutdown gives a couple of
      seconds: too little to move a whole app, and a swap cut short would break it),
    - or after 20 minutes without a key or mouse move, when no light show, game or app look, call
      or focus timer runs, nobody is away, and the lights come back by themselves after a restart.
    Never while the window is in use: that is what the 20 minutes without input rule means.
    """

    def __init__(self, config, online, updater: Updater, busy, away=lambda: False, idle=idle_seconds,
                 now=time.time):
        self.config, self.online, self.updater = config, online, updater
        self.busy = busy              # () -> bool: a light show, game look, call, focus timer... is running
        self.away = away              # () -> bool: nobody is watching (the PC is locked, the screen off)
        self.idle, self.now = idle, now
        self._stop = threading.Event()

    @property
    def enabled(self) -> bool:
        return bool(self.config["settings"].get("auto_update", False)) and can_install()

    def start(self) -> None:
        threading.Thread(target=self._run, name="auto-update", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        if self._stop.wait(60):          # let the app start first
            return
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("Automatic update failed")
            if self._stop.wait(TICK):
                return

    def tick(self) -> str:
        """Look at the situation once. Returns what it started: "download", "install" or "" (nothing)."""
        if not self.enabled:
            return ""
        latest = self.online.update()
        up = self.updater
        if not latest or up.state in ("downloading", "checking", "installing"):
            return ""
        ready = ready_update()
        if ready is None or _version(ready["version"]) < _version(latest["version"]):
            tried = self.online.cache.get("auto_tried") or {}
            if tried.get("version") == latest["version"] and self.now() - float(tried.get("at", 0)) < RETRY_AFTER:
                return ""            # it didn't work lately: tomorrow
            self.online.cache["auto_tried"] = {"version": latest["version"], "at": self.now()}
            self.config.save_soon()
            up.start_quiet()
            return "download"
        if not self.may_restart():
            return ""
        if self.cut_off_lately(ready["version"]):
            return ""
        tried = self.online.cache.get("install_tried") or {}
        if tried.get("version") == ready["version"] and self.now() - float(tried.get("at", 0)) < RETRY_AFTER:
            return ""                # (it was put in and this is still the old version: it didn't take. Not again today)
        self.online.cache["install_tried"] = {"version": ready["version"], "at": self.now()}
        self.config.save_now()       # (the restart for the install comes right after: keep this first)
        up.start(show_window=False)
        return "install"

    def may_restart(self) -> bool:
        """The moment is right for a restart right now, with nobody looking."""
        idle = self.idle()
        return (idle is not None and idle >= IDLE_AFTER and not self.busy() and not self.away()
                and bool(self.config["settings"].get("restore_on_launch", True)))

    def note_cut_off(self, version: str) -> None:
        """An install of this version was cut off and the old one is back: not again today (it can't loop)."""
        self.online.cache["install_cut_off"] = {"version": version, "at": self.now()}
        self.config.save_now()

    def cut_off_lately(self, version: str) -> bool:
        cut = self.online.cache.get("install_cut_off") or {}
        return cut.get("version") == version and self.now() - float(cut.get("at", 0)) < RETRY_AFTER

    def install_on_quit(self, windows_shutdown: bool = False) -> bool:
        """Glowstage is being quit: when a checked download is waiting, let it swap in once we have
        closed. Not in a Windows shutdown: that one waits for the next start."""
        ready = ready_update()
        if not self.enabled or windows_shutdown or ready is None or self.updater.state == "installing":
            return False
        if self.cut_off_lately(ready["version"]):
            return False
        log.info("Automatic update: installing %s while Glowstage quits", ready["version"])
        try:
            self.updater.launch_install(ready["exe"], show_window=False, stay_closed=True)
        except RuntimeError as e:       # (Glowstage Service said no: Glowstage just quits, the update waits)
            log.warning("Automatic update: the service didn't take it (%s)", e)
            return False
        return True

    def install_at_start(self, show_window: bool, after_update: bool = False) -> bool:
        """Glowstage has just started and a checked download is waiting (Windows shut down before it
        could swap): put it in now, before the window. One try per version, so it never loops."""
        ready = ready_update()
        if not self.enabled or ready is None or after_update:
            return False
        if self.online.cache.get("auto_start_tried") == ready["version"]:
            return False
        self.online.cache["auto_start_tried"] = ready["version"]
        self.config.save_now()
        log.info("Automatic update: installing %s at the start", ready["version"])
        try:
            self.updater.launch_install(ready["exe"], show_window=show_window)
        except RuntimeError as e:       # (Glowstage Service said no: start as usual; one try per version)
            log.warning("Automatic update: the service didn't take it (%s)", e)
            return False
        return True
