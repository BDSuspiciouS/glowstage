"""The app's name, version and where things live, the same whether it runs from a source
checkout (python -m glowstage) or as the installed app built by PyInstaller."""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Glowstage"
APP_ID = "Glowstage.App"            # Windows AppUserModelID: taskbar grouping and Start menu pins
VERSION = "0.9.13"
REPO = "BDSuspiciouS/glowstage"
DONATE = {                          # shown as "Support Glowstage" in the app when set
    "GitHub Sponsors": "https://github.com/sponsors/BDSuspiciouS",
    "Ko-fi": "",
}

FROZEN = bool(getattr(sys, "frozen", False))
# Where the program is: the folder of Glowstage.exe, or the source checkout.
INSTALL_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parents[1]
# Where read-only resources are unpacked (PyInstaller puts them next to the exe in _internal).
RES_DIR = Path(getattr(sys, "_MEIPASS", INSTALL_DIR))
# Put there by Glowstage's setup (its uninstaller, unins000.exe, is next to the app), not unpacked from the zip.
# That folder is under Program Files: the app writes nothing into it, and the setup made the Start menu entry.
SETUP_INSTALLED = FROZEN and (INSTALL_DIR / "unins000.exe").exists()
PKG_DIR = Path(__file__).resolve().parent
UI_DIR = PKG_DIR / "ui"
MODEL_DIR = RES_DIR / "tools" / "yamnet"

_roaming = Path(os.environ.get("APPDATA", Path.home()))
_local = Path(os.environ.get("LOCALAPPDATA", _roaming))
APP_DIR = _roaming / APP_NAME           # settings, lights, presets, log
DATA_DIR = _local / APP_NAME            # downloads the app manages itself (OpenRGB)
COMMAND_DIR = APP_DIR / "commands"      # light commands waiting for the running copy (commandline.py)
LEGACY_APP_DIR = _roaming / "RGBControl"   # where the app kept its settings before it was renamed

# Glowstage Service (service.py): a Windows service the setup installs next to the app. It starts
# OpenRGB with administrator rights, installs updates into Program Files and starts Glowstage again
# after a crash. The app talks to it through one named pipe (servicelink.py).
SERVICE_NAME = "GlowstageService"
SERVICE_PIPE = r"\\.\pipe\Glowstage.Service"
# The service's own files (its log, updates it checks, what to start after an update): only SYSTEM
# and administrators may change them, so nothing in there can be swapped by another program.
SERVICE_DIR = Path(os.environ.get("ProgramData") or r"C:\ProgramData") / APP_NAME / "Service"
CRASH_EXIT_CODE = 70        # the app's exit code after an error it couldn't survive: the service starts it again
# The setup's AppId (tools/glowstage.iss): Windows keeps the setup's entry in Settings → Apps under it.
SETUP_APP_ID = "{174EE261-6506-4EB0-871C-2CE0CA6EB685}"


def launch_command(*args: str) -> list[str]:
    """How to start this app again (autostart, restart), without a console window."""
    if FROZEN:
        return [sys.executable, *args]
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return [str(pythonw if pythonw.exists() else sys.executable), str(INSTALL_DIR / "Glowstage.pyw"), *args]
