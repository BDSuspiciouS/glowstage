"""Setup → App is short: what few change sits in folds that say what is inside and what is on, the hotkeys are a list only
while they are on, and "Check for updates" looks right there and says what came of it.

The page is drawn from the real glowstage/ui/setup.js with Node (tests/setup_app_short_runner.js); the check itself is
tested on online.py with the network faked."""

import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import api as api_module
from glowstage import online
from glowstage.config import Config

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_app_short_runner.js"

KEYS = [{"id": "power", "label": "All lights on or off", "key": "Ctrl+Alt+Shift+L"},
        {"id": "show", "label": "The light show on or off", "key": "Ctrl+Alt+Shift+S"}]
MANY = KEYS + [{"id": f"x{i}", "label": f"Thing {i}", "key": f"Ctrl+Alt+{i}"} for i in range(8)]
UP = {"version": "0.9.16", "url": "https://example.test/releases/tag/v0.9.16"}
# every setting Setup → App could jump to before it was made shorter (hotkey-glow: only while hotkeys are on)
MARKS = ["theme", "ui_zoom", "show_strobe", "soft_flashes", "colorblind_signals", "close_to_tray", "autostart", "start_minimized",
         "restore_on_launch", "lights_on_at_startup", "pc_lights_off_at_shutdown", "room_lights_off_at_shutdown", "check_updates",
         "auto-update", "hotkeys", "change-keys", "lock-keys", "mic-mute", "signal-keys", "volume-keys", "timer-keys",
         "game-keys", "command-line"]


def draw(**case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Folds(unittest.TestCase):
    def test_every_target_is_still_there_once_with_hotkeys_off_and_on(self):
        for settings, more in (({}, []), ({"hotkeys": True}, ["hotkey-glow"])):
            with self.subTest(settings=settings):
                r = draw(settings=settings, keys=KEYS)
                self.assertEqual(sorted(r["visible"] + r["folded"]), sorted(MARKS + more))

    def test_hotkeys_off_show_the_switch_only_and_change_keys_in_a_fold(self):
        r = draw(keys=MANY, taken=[{"key": "Ctrl+Alt+1", "label": "Thing 1"}])
        self.assertIn("hotkeys", r["visible"])
        self.assertIn("change-keys", r["folded"])
        self.assertEqual((r["keys"], r["warning"]), ([], ""))
        self.assertTrue(any(f.startswith("Keyboard keys: change hotkeys, ") for f in r["folds"]), r["folds"])

    def test_hotkeys_on_show_the_keys_as_a_list_and_the_warning(self):
        r = draw(settings={"hotkeys": True}, keys=KEYS, taken=[{"key": "Ctrl+Alt+Shift+S", "label": "The light show"}])
        self.assertIn("change-keys", r["visible"])
        self.assertEqual(r["keys"], [["Ctrl+Alt+Shift+L", "All lights on or off"], ["Ctrl+Alt+Shift+S", "The light show on or off"]])
        self.assertFalse(r["keysFolded"])
        self.assertIn("Ctrl+Alt+Shift+S (The light show)", r["warning"])

    def test_a_long_list_of_keys_is_behind_one_line(self):
        r = draw(settings={"hotkeys": True}, keys=MANY)
        self.assertEqual(len(r["keys"]), 10)
        self.assertTrue(r["keysFolded"])
        self.assertIn("Show what each of your 10 hotkeys does", r["folds"])

    def test_the_fold_lines_say_what_is_on(self):
        r = draw(settings={"restore_on_launch": True, "lights_on_at_startup": True, "volume_keys": True, "mic_mute_light": "a"})
        self.assertIn("More: start hidden, restore my lights (on), lights when Windows starts and shuts down (on)", r["folds"])
        keys = next(f for f in r["folds"] if f.startswith("Keyboard keys"))
        for part in ("volume (on)", "microphone mute (on)"):
            self.assertIn(part, keys)
        self.assertNotIn("timers (on)", keys)

    def test_a_changed_setting_is_in_view_and_no_longer_named_on_the_fold(self):
        r = draw(settings={"colorblind_signals": True, "start_minimized": True, "restore_on_launch": False,
                           "room_lights_off_at_shutdown": False})
        for key in ("colorblind_signals", "start_minimized", "restore_on_launch", "room_lights_off_at_shutdown"):
            self.assertIn(key, r["visible"])
        self.assertNotIn("More: color-blind friendly signals", r["folds"])
        self.assertIn("More: lights when Windows starts and shuts down", r["folds"])

    def test_a_row_stays_where_it_was_when_the_tab_opened(self):
        # (switched on in its fold: it stays in the fold, whose line says so; switched back in view: it stays in view)
        r = draw(opened={}, settings={"start_minimized": True})
        self.assertIn("start_minimized", r["folded"])
        self.assertTrue(any("start hidden (on)" in f for f in r["folds"]), r["folds"])
        r = draw(opened={"colorblind_signals": True}, settings={"colorblind_signals": False})
        self.assertIn("colorblind_signals", r["visible"])
        r = draw(opened={"hotkeys": True}, settings={"hotkeys": False}, keys=KEYS)
        self.assertIn("change-keys", r["visible"])
        self.assertEqual(r["keys"], [])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class UpdateRow(unittest.TestCase):
    def test_it_says_nothing_until_asked_and_is_a_status(self):
        row = draw()["row"]
        self.assertEqual(row, {"text": "", "button": "", "role": "status"})

    def test_looking_then_the_latest_version(self):
        r = draw(press="check", check=[{"looking": True}, {"looking": False, "failed": False, "version": ""}])
        self.assertIn("Looking for a new version…", r["said"])
        self.assertEqual(r["row"]["text"], "You have the latest version.")
        self.assertEqual([c[0] for c in r["calls"]], ["check_online", "online_check_state", "online_check_state"])

    def test_a_newer_version_gets_the_button_that_installs_it(self):
        found = {"looking": False, "failed": False, "version": "0.9.16", "update": UP}
        r = draw(press="check", check=[found])
        self.assertEqual((r["row"]["text"], r["row"]["button"]), ("Version 0.9.16 is out.", "Update now"))
        self.assertEqual(draw(update=UP, updating={"ready": "0.9.16"})["row"]["button"], "Install now")
        self.assertEqual(draw(update=UP, updating={"ready": "0.9.16"})["row"]["text"], "Version 0.9.16 is ready.")
        self.assertEqual(draw(update=UP, press="get")["calls"], [["install_update"]])

    def test_a_copy_that_cannot_install_downloads_instead(self):
        r = draw(update=UP, updating={"canInstall": False}, press="get")
        self.assertEqual(r["row"]["button"], "Download")
        self.assertEqual(r["calls"], [["open_link", UP["url"]]])

    def test_it_says_when_it_could_not_look(self):
        for answers in ([{"looking": False, "failed": True, "version": ""}], [{"fail": True}], []):      # ([]: never done)
            with self.subTest(answers=answers):
                r = draw(press="check", check=answers)
                self.assertEqual(r["row"]["text"], "Couldn't look for a new version. Check that this PC is online.")

    def test_an_update_under_way_and_a_failed_one(self):
        row = draw(update=UP, updating={"state": "downloading", "message": "Getting the new version… 3 of 20 MB"})["row"]
        self.assertEqual((row["text"], row["button"]), ("Getting the new version… 3 of 20 MB", ""))
        row = draw(update=UP, updating={"state": "failed", "message": "The update didn't work: x."})["row"]
        self.assertEqual((row["text"], row["button"]), ("The update didn't work: x.", "Try again"))

    def test_progress_is_written_into_the_row_without_drawing_setup_again(self):
        setup = (ROOT / "glowstage" / "ui" / "setup.js").read_text(encoding="utf-8")
        render = setup[setup.index("function renderSettings("):]
        self.assertLess(render.index("paintUpdateRow();"), render.index("sig === S.settingsSig) return;"))

    def test_a_second_press_while_looking_asks_nothing(self):
        self.assertEqual(draw(look="looking", press="check")["calls"], [])


class LookNow(unittest.TestCase):
    """online.py: what "Check for updates" hears, with GitHub faked."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = Config(Path(folder.name) / "config.json")
        self.addCleanup(lambda: setattr(self.config, "closed", True))
        self.online = online.Online(self.config, lambda: None)
        self.asked = []

    def github(self, version=None):
        def get(url):
            self.asked.append(url)
            if version is None:
                raise OSError("offline")
            if url == online.FUNDING_URL:
                return b""
            return json.dumps({"tag_name": "v" + version, "html_url": f"https://github.com/{online.REPO}/releases/tag/v{version}"}).encode()
        self.online._get = get

    def look(self):
        self.online.check_now()
        self.online._now.join(5)
        return self.online.check_state()

    def test_newer_same_and_offline(self):
        self.github("99.0.0")
        self.assertEqual(self.look(), {"looking": False, "failed": False, "version": "99.0.0"})
        self.config.data["online"] = {}
        self.github(online.VERSION)
        self.assertEqual(self.look(), {"looking": False, "failed": False, "version": ""})
        self.github(None)
        self.assertTrue(self.look()["failed"])
        self.assertEqual(set(self.asked), {online.LATEST_URL, online.FUNDING_URL})     # (no other address)

    def test_it_says_looking_and_never_asks_beside_the_daily_check(self):
        release, started, running, most = threading.Event(), threading.Event(), [], []

        def check():
            running.append(1)
            most.append(len(running))
            started.set()
            release.wait(5)
            running.pop()

        self.online._check = check
        daily = threading.Thread(target=self.online._check_alone)       # (what the daily loop calls)
        daily.start()
        self.assertTrue(started.wait(5))
        self.online.check_now()                                        # (returns at once: the window never waits)
        self.assertTrue(self.online.check_state()["looking"])
        release.set()
        daily.join(5)
        self.online._now.join(5)
        self.assertEqual(most, [1, 1])

    def test_the_window_asks_through_the_api_and_the_mock_knows_it(self):
        api = api_module.Api.__new__(api_module.Api)
        api._app = SimpleNamespace(online=self.online)
        self.assertEqual(api.online_check_state()["result"], {"looking": False, "failed": False, "version": ""})
        self.assertIn("online_check_state:", (ROOT / "glowstage" / "ui" / "mock.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
