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

With "Install updates by themselves" on (AutoUpdate below) steps 1 and 2 run quietly in the
background as soon as a new version is known, and step 3 waits for a moment that bothers nobody.
"""

from __future__ import annotations

import hashlib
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

from . import signing
from .paths import DATA_DIR, FROZEN, INSTALL_DIR, REPO, VERSION

log = logging.getLogger(__name__)

LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
UPDATE_DIR = DATA_DIR / "update"
EXE = "Glowstage.exe"
READY_FILE = "ready.json"       # in UPDATE_DIR: written once a download is checked and unpacked
IDLE_AFTER = 20 * 60            # seconds without a key or mouse move before it may restart by itself
TICK = 60                       # how often the automatic update looks at the situation
RETRY_AFTER = 24 * 3600         # a download that failed is tried again a day later
MAX_UNPACKED = 1_500_000_000    # the unpacked app is a few hundred MB at most: a zip claiming more is a bomb
SAFE_VERSION = re.compile(r"\d+(\.\d+){1,3}([-+][0-9A-Za-z.]{1,20})?")   # (it ends up in file and folder names)


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3]) or (0,)


def can_install(folder: Path = INSTALL_DIR) -> bool:
    """The built app, in a folder it may write to."""
    if not FROZEN:
        return False
    probe = folder / ".glowstage-write-test"
    try:
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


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
    """A download that was checked and unpacked and is newer than this app: {"version", "exe"}, else None.
    The files are looked at again here, so a folder somebody cleaned out is never offered."""
    try:
        info = json.loads((UPDATE_DIR / READY_FILE).read_text(encoding="utf-8"))
        version, exe = str(info["version"]), Path(info["exe"])
        if _version(version) > _version(VERSION) and exe.is_file() and exe.resolve().is_relative_to(UPDATE_DIR.resolve()):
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

    def describe(self) -> dict:
        ready = ready_update()
        return {"state": self.state, "progress": round(self.progress, 3), "message": self.message,
                "canInstall": can_install(), "ready": ready["version"] if ready else ""}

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
        """Start the new copy so it swaps itself in once this one has closed."""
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
        signed = self._signature(sig_url)
        if signed["version"] != version or signed["file"] != name:
            raise ValueError("the signature is for another download")
        size, sha = signed["size"], signed["sha256"]
        listed_size, digest = int(asset.get("size") or 0), str(asset.get("digest") or "")
        if listed_size != size or (digest and digest.lower() != "sha256:" + sha):
            raise ValueError("the download doesn't match its signature")

        UPDATE_DIR.mkdir(parents=True, exist_ok=True)
        zip_path = UPDATE_DIR / name
        target = UPDATE_DIR / version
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
        return exe


    def _signature(self, url: str) -> dict:
        """The release's signature file, checked against the maker's key (signing.check)."""
        req = urllib.request.Request(url, headers={"User-Agent": f"Glowstage/{VERSION}"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = r.read(signing.MAX_SIG_FILE + 1)
        return signing.check(data)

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


def run_install(argv: list[str]) -> None:
    """`Glowstage.exe --install-update <folder> --after <pid> [--minimized]`, run from the update folder."""
    from . import winutil
    target = Path(argv[argv.index("--install-update") + 1])
    if "--after" in argv:
        winutil.wait_for_exit(int(argv[argv.index("--after") + 1]), timeout=30)
    source = Path(sys.executable).resolve().parent
    ok = install(source, target)
    log.info("Update %s: %s", "installed" if ok else "failed, the old version is back", target)
    if "--stay-closed" in argv:     # swapped in while Glowstage was being quit: it stays quit, the next start is the new one
        return
    args = [str(target / EXE), *(["--minimized"] if "--minimized" in argv else []), "--updated" if ok else "--update-failed"]
    subprocess.Popen(args, cwd=str(target), creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


def clean_up() -> None:
    """Remove what earlier updates left (the app runs from its own folder again)."""
    try:
        here = Path(sys.executable).resolve()
        if UPDATE_DIR.is_dir() and UPDATE_DIR.resolve() not in here.parents:
            ready = ready_update()      # a download waiting for its moment stays; everything else goes
            if ready is None:
                shutil.rmtree(UPDATE_DIR, ignore_errors=True)
            else:
                keep = {ready["exe"].resolve().parents[1], (UPDATE_DIR / READY_FILE).resolve()}
                for item in UPDATE_DIR.iterdir():
                    if item.resolve() not in keep:
                        shutil.rmtree(item, ignore_errors=True) if item.is_dir() else item.unlink(missing_ok=True)
        if not (INSTALL_DIR / "_old" / MARKER).exists():      # (marked: a cut-off install, kept to be put back)
            shutil.rmtree(INSTALL_DIR / "_old", ignore_errors=True)
    except OSError:
        pass


# ---- installing by itself ---------------------------------------------------------------------

class AutoUpdate:
    """"Install updates by themselves" (Setup > App, off unless chosen). Once a new version is known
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
        self.updater.launch_install(ready["exe"], show_window=False, stay_closed=True)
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
        self.updater.launch_install(ready["exe"], show_window=show_window)
        return True
