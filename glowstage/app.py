"""Wires the config, device manager, window and tray icon together."""

from __future__ import annotations

import datetime
import faulthandler
import logging
import os
import subprocess
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

import webview

from . import commandline, restarted, servicelink, webfix, whatsnew, winutil
from .api import Api
from .config import Config
from .hotkeys import Hotkeys
from .lightsync import LightsSync
from .online import Online
from .remote import Remote
from .updater import AutoUpdate, Updater, recover_interrupted
from .icon import icon_file
from .manager import DeviceManager
from .paths import APP_DIR, APP_NAME, CRASH_EXIT_CODE, FROZEN, INSTALL_DIR, SERVICE_DIR, UI_DIR, VERSION, launch_command
from .tray import Tray

log = logging.getLogger(__name__)


class App:
    lightsync: LightsSync | None = None     # (the plan for Glowstage Service: lightsync.py)

    def __init__(self, start_minimized: bool, autostart: bool = False):
        self.config = Config()
        self.manager = DeviceManager(self.config)
        self.lightsync = LightsSync(self.manager)
        self.manager.force_on = autostart and bool(self.config["settings"].get("lights_on_at_startup", True))
        self.tray = Tray(self)
        self.hotkeys = Hotkeys(self.manager)
        self.online = Online(self.config, self.manager._changed)
        self.updater = Updater(self.manager._changed, self.quit)
        self.autoupdate = AutoUpdate(self.config, self.online, self.updater, self._busy_for_update,
                                     away=lambda: bool(self.manager.away.active))
        self.remote = Remote(self.manager, self.config, self.manager._changed)
        # ("--updated" / "--update-failed": the update that just ran, for a word in the window)
        self.update_result = next((a[2:] for a in sys.argv if a in ("--updated", "--update-failed")), "")
        # ("--restarted=frozen@<time>" or "=crash@<time>": Glowstage started this copy again by itself; Home says so once)
        self.restarted_after = restarted.parse(sys.argv[1:])
        settings = self.config["settings"]
        if not settings.get("first_run"):
            settings["first_run"] = datetime.date.today().isoformat()
            self.config.save_soon()
        if whatsnew.first_run(settings):
            self.config.save_soon()
        self.window: webview.Window | None = None
        self.start_minimized = start_minimized or bool(self.config["settings"].get("start_minimized"))
        self._quitting = False
        self._restarting = False
        self._show_asked = False        # (another start asked for the window before it was there)
        self._windows_shutdown = False
        self._said_bye = False          # (Glowstage Service was told this is a deliberate quit)
        self._preset_names: tuple = ()
        self._watch_stop = threading.Event()
        self._window_closed = threading.Event()  # (the window is gone: webview.start returned)
        self._lights_ready = threading.Event()   # the saved lights have had their chance to connect (commands wait for it)
        self.manager.listeners.append(self._on_change)

    def _busy_for_update(self) -> bool:
        """Something the lights are doing that a restart would cut short: the light show, a game, app or
        call look (or any other automatic look), a focus timer, a countdown, a breathing exercise or a sleep timer."""
        m = self.manager
        return bool(m.show_running() or m.automations.active or m.focus.active or m.breathe.active or m.newyear.active or m.sleep.until or m.countdown.active)

    def run(self) -> None:
        # An install that was cut off (power cut, killed) is undone first: the old files come back.
        cut = recover_interrupted()
        if cut is not None:
            self.autoupdate.note_cut_off(cut)
        # A new version that was waiting when Windows shut down goes in before anything else starts.
        if self.autoupdate.install_at_start(show_window=not self.start_minimized,
                                            after_update=bool(self.update_result)):
            return
        winutil.set_app_id()
        winutil.watch_windows(self._on_windows_shutdown, self.manager.away.set, self._on_shutdown_cancelled, self.manager.battery.power_changed)
        self.manager.start()
        threading.Thread(target=self._settle, name="settle", daemon=True).start()
        self.tray.start()
        self.hotkeys.set_enabled(bool(self.config["settings"].get("hotkeys")))
        self.online.start()
        self.autoupdate.start()
        self.remote.start()
        self._say_hello()
        # Straight from the files (file://), not through pywebview's own web server: that one listens
        # on a fixed port, and WebView2 kept its pages in a cache, so after an update the window
        # could get an old index.html with the new scripts, and stay empty.
        # The look (dark, light or like Windows): the page keeps the last one in its own storage and sets
        # it before its first paint (index.html); the window's own color matches it from the start. (Not
        # as ?theme= in the address: a file:// address takes the "?" as part of the file's name.)
        theme = winutil.clean_theme(self.config["settings"].get("theme"))
        self.window = webview.create_window(
            APP_NAME, url=(UI_DIR / "index.html").as_uri(), js_api=Api(self),
            width=1240, height=820, min_size=(980, 680),
            background_color=winutil.WINDOW_BG["light" if winutil.theme_is_light(theme) else "dark"],
            hidden=self.start_minimized,
        )
        self.window.events.shown += lambda: winutil.set_frame_theme(self.config["settings"].get("theme"))
        self.window.events.loaded += self._on_loaded
        self.window.events.closing += self._on_closing
        threading.Thread(target=webfix.watch, args=(self.window, self._watch_stop, self._window_stuck), name="watchdog", daemon=True).start()
        webview.start(gui="edgechromium", icon=str(icon_file(APP_DIR)), private_mode=False,
                      storage_path=str(APP_DIR / "webview"))
        self._window_closed.set()
        self._watch_stop.set()
        self._say_bye()         # (a close with "keep running in the tray" off ends up here, not in quit())
        try:
            self.hotkeys.set_enabled(False)
            self.online.stop()
            self.autoupdate.stop()
            self.remote.stop()
            self.tray.stop()
        except Exception:
            log.exception("Stopping a part of the app failed")
        finally:
            self.manager.stop()         # (always: it puts the lights to rest and saves the settings)
        if not self._restarting:    # (the settings are saved by now; the new copy swaps itself in as we close)
            self.autoupdate.install_on_quit(windows_shutdown=self._windows_shutdown)

    def _say_hello(self) -> None:
        """Tell Glowstage Service (the installed app's helper) that this copy runs, so it starts it again after a
        crash. From its own thread: the service may be slow, and a copy without one never gets that far."""
        # Again every HELLO_EVERY seconds: a service that started again since (an update, its own recovery after a
        # crash, a restart in Services) has forgotten this copy, and would not start it again after a crash.
        if not FROZEN:
            return
        with App._hello_guard:
            loop = getattr(self, "_hello_loop", None)
            if loop is not None and loop[0].is_alive():
                loop[1].set()           # (the loop that runs says hello now)
                return
            wake = threading.Event()
            t = threading.Thread(target=self._say_hello_now_and_then, args=(wake,), name="service-hello", daemon=True)
            self._hello_loop = (t, wake)
            t.start()

    HELLO_EVERY = 60.0
    _hello_guard = threading.Lock()
    _service_order = threading.Lock()   # (a hello and the bye never cross: a hello after the bye would make a quit a crash)

    def _say_hello_now_and_then(self, wake: threading.Event) -> None:
        told = False
        while True:
            with App._service_order:
                if self._said_bye:
                    return
                ok = servicelink.available() and servicelink.hello(beat=self.HELLO_EVERY)
            if ok and not told:
                log.info("Glowstage Service watches this copy")
            told = told or bool(ok)
            wake.wait(self.HELLO_EVERY)
            wake.clear()

    def _say_bye(self) -> None:
        """Tell the service this copy quits on purpose (once), so it isn't started again. Waits a moment for the
        answer: the service must hear it before it sees this process end. The lights plan goes with it (the colors
        the lights are on now: made here, before they go off, and sent next to the bye), and the same moment is all
        the two get together."""
        self._join(self._start_bye(), 2.5)

    def _start_bye(self) -> list:
        """The bye and the last lights plan on threads of their own (the plan is made here, from the lights as they
        are now); the threads, to wait for as long as there is time."""
        if self._said_bye or not FROZEN:
            return []
        got = App._service_order.acquire(timeout=1.0)     # (a hello on its way first; never long: Windows may be shutting down)
        try:
            self._said_bye = True
        finally:
            if got:
                App._service_order.release()
        if not servicelink.available():
            return []
        sync = getattr(self, "lightsync", None)          # (a stand-in app of the tests may have none)
        plan = sync.final() if sync else None
        t = threading.Thread(target=servicelink.bye, name="service-bye", daemon=True)
        t.start()
        return [x for x in (t, plan) if x is not None]

    @staticmethod
    def _join(threads: list, seconds: float) -> None:
        end = time.monotonic() + seconds
        for thread in threads:
            thread.join(max(0.0, end - time.monotonic()))

    def _settle(self) -> None:
        try:
            commandline.wait_until_ready(self.manager)
        finally:
            self._lights_ready.set()

    def run_command(self, command: commandline.Command) -> None:
        """A light command from the command line (--preset, --off, ...), once the lights are there."""
        self._lights_ready.wait(commandline.READY_WAIT + 10)
        log.info("Command: %s", command.to_dict())
        commandline.run(self.manager, command)

    def _on_change(self) -> None:
        sync = getattr(self, "lightsync", None)
        if sync:
            sync.changed()              # (a setting, the lights you leave alone or the lights there are: the service's plan for them)
        self.hotkeys.sync(wait=False)   # (a preset renamed or deleted moves or drops its key)
        self.tray.refresh_look()   # (the icon's color; it decides itself if that changed)
        # The tray menu shows the presets, the one that's on and whether the show runs.
        sig = (self.manager.preset_names(), self.config["settings"].get("active_preset", ""),
               self.manager.show_running(), self.manager.sleep.until, self.manager.cycle.active, self.manager.focus.active, self.manager.countdown.signature(), self.manager.breathe.active, self.manager.wallpaper.active, self.manager.automations.paused_until(), self.manager.can_undo(),
               self.manager.brightness_on(), self.manager.groups_present(), self.manager.can_redo(),
               tuple((g["name"], g["lights"] > 0) for g in self.manager.groups_info()), repr(self.manager.breathe.last()))
        if sig != self._preset_names:
            self._preset_names = sig
            self.tray.refresh()

    def _on_windows_shutdown(self) -> None:
        self._quitting = True  # let the window close instead of hiding to the tray
        self._windows_shutdown = True
        # The bye (Windows ends the process its own way: that is not a crash to start again) and the last lights plan
        # go out first, made from the lights as they are; the lights don't wait for them, Windows gives a few seconds.
        started, bye = time.monotonic(), self._start_bye()
        trace = None
        try:
            try:        # (if this ever takes too long, where every thread was is written down so it can be fixed)
                trace = open(APP_DIR / "shutdown-trace.txt", "w", encoding="utf-8")
                faulthandler.dump_traceback_later(6, exit=False, file=trace)
            except OSError:
                trace = None
            settings = self.config["settings"]
            pc = settings.get("pc_lights_off_at_shutdown", True)
            room = settings.get("room_lights_off_at_shutdown", True)
            if pc or room:
                self.manager.lights_off_now(pc=pc, room=room)
            self.config.save_now()
        finally:
            if trace is not None:
                faulthandler.cancel_dump_traceback_later()
                trace.close()
            self._join(bye, max(0.0, 2.5 - (time.monotonic() - started)))

    def _on_shutdown_cancelled(self) -> None:
        """Windows didn't shut down after all (another program said no, or you did): the lights went off
        and the effects stopped when it asked, so bring them back and carry on as before."""
        log.info("Windows didn't shut down after all: carrying on")
        self._quitting = False
        self._windows_shutdown = False
        if self._said_bye:      # (we stay: the service watches this copy again)
            self._said_bye = False
            sync = getattr(self, "lightsync", None)
            if sync:
                sync.thaw()
            self._say_hello()
        self.manager.resume_after_shutdown_called_off()

    def _on_loaded(self) -> None:
        """The page is there: what was asked before it was (Quit from the tray, a second start) happens now."""
        if self._quitting:
            self.window.destroy()
        elif self._show_asked:
            self._show_asked = False
            threading.Thread(target=self.show_window, daemon=True).start()

    def _on_closing(self):
        if self._quitting or winutil.shutting_down() or not self.config["settings"].get("close_to_tray", True):
            self._quitting = True
            return True
        threading.Thread(target=self.hide_window, daemon=True).start()
        return False  # keep running in the tray

    def show_window(self) -> None:
        if not self.window:
            self._show_asked = True     # (shown as soon as the page is there: _on_loaded)
            return
        try:
            self.window.show()
            self.window.restore()
            winutil.set_frame_theme(self.config["settings"].get("theme"))   # (a window started in the tray was never set)
            # Windows may refuse to activate a background app's window; a brief topmost flip still raises it
            # above everything else. Not with pywebview's `on_top`: that sets the window's TopMost from this
            # thread through pythonnet, which keeps Python's lock while it waits for the window's thread; when
            # that thread needs Python just then (a call from the page, an event), both wait for good and the
            # whole app freezes (it did, after a window that had been in the tray a while was opened).
            winutil.bring_to_front()
        except Exception:               # (not ready yet, or closing: the next ask tries again)
            log.warning("The window couldn't be shown just now", exc_info=True)

    def show_window_soon(self) -> None:
        """show_window from a thread of its own, for callers that must never wait for the window's thread: the
        tray's menu (its thread runs the icon) and the "show yourself" of a second start."""
        threading.Thread(target=self.show_window, name="show-window", daemon=True).start()

    def hide_window(self) -> None:
        if self.window:
            self.window.hide()

    def quit(self) -> None:
        self._quitting = True
        self._say_bye()
        if self.window:
            # (from a thread of its own, with a last resort: closing goes through the window's thread, and a
            # window that is stuck would otherwise keep Glowstage, and the tray's menu that asked, there for good)
            threading.Thread(target=self.window.destroy, name="close-window", daemon=True).start()
            threading.Thread(target=self._quit_last_resort, name="quit-last-resort", daemon=True).start()

    QUIT_GIVE_UP = 20.0     # seconds the window may take to close after Quit before Glowstage ends without it

    def _quit_last_resort(self) -> None:
        if self._window_closed.wait(self.QUIT_GIVE_UP):
            return
        log.error("The window didn't close within %.0f s of Quit: ending Glowstage without it", self.QUIT_GIVE_UP)
        stopper = threading.Thread(target=self.manager.stop, name="stop-lights", daemon=True)    # (puts the lights to rest, saves)
        stopper.start()
        stopper.join(8)
        logging.shutdown()
        os._exit(0)

    def restart(self, show: bool = False) -> None:
        """Start a fresh copy that waits for this one to close, then close this one."""
        log.info("Restarting")
        args = launch_command("--after", str(os.getpid()), *([] if show else ["--minimized"]))
        subprocess.Popen(args, cwd=str(INSTALL_DIR),
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        self._restarting = True         # (only once the new copy is on its way)
        self.quit()

    def _window_stuck(self) -> None:
        """The window has been frozen ("Not responding") for a minute and a half (webfix.watch): rather than leave a
        dead window on the screen, Glowstage starts again, with its window. hang.log has where it was stuck. Not more
        than FREEZE_RESTARTS times in FREEZE_WINDOW seconds, so a window that freezes again at once isn't started over
        and over. No quit() here: that goes through the frozen window's thread."""
        if not may_restart_after_freeze(APP_DIR):
            log.error("The window froze again soon after Glowstage started again for that: leaving it as it is (hang.log)")
            return
        saver = threading.Thread(target=self.config.save_now, name="save-before-restart", daemon=True)
        saver.start()
        saver.join(3)                   # (a stuck save must not keep the frozen copy alive)
        try:
            subprocess.Popen(launch_command("--after", str(os.getpid()), restarted.argument("frozen")), cwd=str(INSTALL_DIR),
                             creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        except OSError:
            log.exception("Couldn't start a new copy after the window froze")
            return
        log.error("Started a new copy of Glowstage after the window froze; this one ends now")
        logging.shutdown()
        os._exit(0)                     # (0: not a crash, so Glowstage Service doesn't start a second copy too)


FREEZE_RESTARTS = 3
FREEZE_WINDOW = 1800.0


def may_restart_after_freeze(folder, now: float | None = None) -> bool:
    """True when Glowstage may start again after a frozen window, and notes it (frozen-restarts.json: when it did)."""
    import json
    now = time.time() if now is None else now
    path = folder / "frozen-restarts.json"
    try:
        times = [t for t in json.loads(path.read_text(encoding="utf-8")) if isinstance(t, (int, float)) and now - t < FREEZE_WINDOW]
    except (OSError, ValueError, TypeError):
        times = []
    if len(times) >= FREEZE_RESTARTS:
        return False
    try:
        path.write_text(json.dumps(times + [now]), encoding="utf-8")
    except OSError:
        pass
    return True


def main() -> None:
    if "--service" in sys.argv:     # Glowstage Service (service.py): before anything touches %APPDATA%, which here is SYSTEM's own
        from . import service
        code = service.main()
        if code:
            sys.exit(code)
        return
    # (An install that Glowstage Service started runs as SYSTEM, too: its log goes to the service's folder.)
    log_dir = SERVICE_DIR if "--from-service" in sys.argv else APP_DIR
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [RotatingFileHandler(log_dir / "glowstage.log", maxBytes=1_000_000,
                                                           backupCount=2, encoding="utf-8")]
    if sys.stderr:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers)
    logging.getLogger("pywebview").setLevel(logging.WARNING)
    # pythonw has no console: make sure crashes end up in the log instead of vanishing.
    sys.excepthook = lambda *exc: log.critical("Uncaught error", exc_info=exc)
    threading.excepthook = lambda a: log.critical("Uncaught error in thread %s", a.thread and a.thread.name,
                                                  exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    log.info("%s %s starting (%s)", APP_NAME, VERSION, " ".join(sys.argv[1:]) or "no options")
    if "--from-service" not in sys.argv:
        webfix.enable_crash_log()
    if "--install-update" in sys.argv:   # the new version, started from the update folder: swap and go
        from . import updater
        updater.run_install(sys.argv)
        return
    if "--after" in sys.argv:  # restarting: let the old copy finish closing first
        winutil.wait_for_exit(int(sys.argv[sys.argv.index("--after") + 1]), timeout=20)

    # Light commands (--preset "Movie night", --off, ...): a copy that is already running does them
    # and this one ends at once, without a window; with none running this one starts in the tray and does them.
    asked = commandline.parse(sys.argv[1:])
    for problem in asked.problems:
        log.warning("Command: %s", problem)
    holder: dict[str, App] = {}
    box = commandline.CommandBox()
    if not winutil.claim_single_instance(lambda: holder["app"].show_window_soon() if "app" in holder else None,
                                         show_when_running=not asked.asked):
        if asked.asked:
            if not asked.command.is_empty():
                box.send(asked.command)
            log.info("Already running; gave the command to the running copy")
        else:
            log.info("Already running; asked the running copy to show its window")
        return
    winutil.migrate_legacy()
    webfix.install()
    threading.Thread(target=winutil.ensure_shortcut, name="shortcut", daemon=True).start()
    from . import updater
    threading.Thread(target=updater.clean_up, name="update-cleanup", daemon=True).start()
    app = holder["app"] = App(start_minimized="--minimized" in sys.argv or asked.asked, autostart="--autostart" in sys.argv)
    box.serve(app.run_command)      # (commands that came in while this copy started are waiting in the folder)
    if not asked.command.is_empty():
        box.send(asked.command)
    try:
        app.run()
    except Exception:
        log.critical("%s stopped because of an error", APP_NAME, exc_info=True)
        # An exit code of its own: Glowstage Service starts the app again after it (and after a native crash).
        sys.exit(CRASH_EXIT_CODE)
    log.info("%s closed", APP_NAME)
