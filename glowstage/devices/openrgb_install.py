"""Gets OpenRGB for the user: the official portable build, straight from the OpenRGB project
(codeberg.org), unpacked into %LOCALAPPDATA%\\Glowstage\\OpenRGB. Only when the user asks for it
(the setup wizard or Settings → PC lighting): OpenRGB drives the PC's own RGB, so it's needed
for motherboards, RAM, coolers and peripherals, but not for network lights.

Glowstage doesn't ship OpenRGB itself: the user gets it from its makers, under its own license
(GPL-2.0), and can update or remove it like any portable app.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import threading
import urllib.request
import zipfile
from pathlib import Path

from ..paths import APP_NAME, DATA_DIR, VERSION

log = logging.getLogger(__name__)

OPENRGB_VERSION = "1.1"
OPENRGB_URL = ("https://codeberg.org/OpenRGB/OpenRGB/releases/download/release_1.1/"
               "OpenRGB_1.1_Windows_64_8e16de2.zip")
# The zip exactly as the OpenRGB project published it (codeberg lists no checksum of its own, so this
# one was taken from the official download once): any other file, however it got here, is refused.
OPENRGB_SIZE = 22_019_605
OPENRGB_SHA256 = "63291726c6fc84eb479ef2ee752e97e1187f6ce9c49fd27eee40ded588a8172a"
TARGET = DATA_DIR / "OpenRGB"
MAX_UNPACKED = 1_500_000_000      # what the zip may unpack to (a zip bomb stays far above the real thing)

_lock = threading.Lock()


class _SecureRedirects(urllib.request.HTTPRedirectHandler):
    """Codeberg sends the download on to where the file is kept: only ever to another https address
    (the checksum below catches a swapped copy too, but nothing travels in the clear)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith("https://"):
            raise ValueError("the download was sent on to an address that isn't secure")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_SecureRedirects)
_status = {"state": "idle", "progress": 0.0, "message": ""}   # idle | downloading | unpacking | done | failed


def describe() -> dict:
    with _lock:
        return {**_status, "version": OPENRGB_VERSION}


def _set(**kw) -> None:
    with _lock:
        _status.update(kw)


def start(on_done=None) -> None:
    """Download and unpack OpenRGB on a background thread; on_done() runs after a success."""
    with _lock:
        if _status["state"] in ("downloading", "unpacking"):
            return
        _status.update(state="downloading", progress=0.0, message="Downloading OpenRGB…")
    threading.Thread(target=_run, args=(on_done,), name="openrgb-install", daemon=True).start()


def _run(on_done) -> None:
    tmp = DATA_DIR / "OpenRGB-download.zip"
    fresh = DATA_DIR / "OpenRGB-new"
    aside = DATA_DIR / "OpenRGB-old"
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if aside.exists() and not TARGET.exists():
            os.replace(aside, TARGET)       # (the last install was cut off between its two steps: that copy is the only one)
        req = urllib.request.Request(OPENRGB_URL, headers={"User-Agent": f"{APP_NAME}/{VERSION}"})
        sha = hashlib.sha256()
        with _opener.open(req, timeout=30) as resp, open(tmp, "wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while chunk := resp.read(256 * 1024):
                out.write(chunk)
                sha.update(chunk)
                done += len(chunk)
                if done > OPENRGB_SIZE:     # (stop right there, before it fills the disk)
                    raise ValueError("the download is bigger than OpenRGB")
                _set(progress=min(0.99, done / OPENRGB_SIZE),
                     message=f"Downloading OpenRGB… {done / 1e6:.0f} of {OPENRGB_SIZE / 1e6:.0f} MB")
        if total and done != total:     # (a dropped connection can end a read quietly, with part of the file)
            raise ValueError("the download stopped halfway")
        if done != OPENRGB_SIZE or sha.hexdigest() != OPENRGB_SHA256 or not zipfile.is_zipfile(tmp):
            raise ValueError("the download isn't the OpenRGB zip its makers published")
        _set(state="unpacking", progress=1.0, message="Unpacking OpenRGB…")
        shutil.rmtree(fresh, ignore_errors=True)
        with zipfile.ZipFile(tmp) as z:
            root = fresh.resolve()
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise ValueError("the zip unpacks to far more than OpenRGB should")
            for name in z.namelist():   # never write outside the target folder
                if name.startswith(("/", "\\")) or ".." in Path(name).parts \
                        or not (fresh / name).resolve().is_relative_to(root):
                    raise ValueError(f"unexpected path in the zip: {name}")
            z.extractall(fresh)
        if not any(fresh.glob("**/OpenRGB.exe")):
            raise ValueError("OpenRGB.exe isn't in the zip")
        # The old copy moves aside as a whole first (Windows refuses while OpenRGB runs from it), so a
        # copy that can't be replaced stays complete, and one that fails to arrive is put back.
        shutil.rmtree(aside, ignore_errors=True)
        had_old = TARGET.exists()
        if had_old:
            try:
                os.replace(TARGET, aside)
            except PermissionError:
                raise ValueError("OpenRGB is still running from its folder. Stop it first "
                                 "(Setup → PC lighting → Stop OpenRGB), then try again") from None
        try:
            fresh.rename(TARGET)
        except OSError:
            if had_old:
                os.replace(aside, TARGET)
            raise
        log.info("Installed OpenRGB %s into %s", OPENRGB_VERSION, TARGET)
        _set(state="done", message=f"OpenRGB {OPENRGB_VERSION} is installed")
        if on_done:
            on_done()
    except Exception as e:
        log.warning("Installing OpenRGB failed: %s", e)
        _set(state="failed", message=f"Couldn't install OpenRGB: {e}")
    finally:
        tmp.unlink(missing_ok=True)
        shutil.rmtree(fresh, ignore_errors=True)    # (what is left of a failed unpack; after a success it's gone)
        if TARGET.exists():     # (only then the old copy is of no use any more)
            shutil.rmtree(aside, ignore_errors=True)
