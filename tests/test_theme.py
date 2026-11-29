"""The look of the window: dark (as it always was), light, or like Windows."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import winutil
from glowstage.api import Api
from glowstage.config import DEFAULTS, Config
from glowstage.manager import DeviceManager

UI = Path(__file__).parent.parent / "glowstage" / "ui"


class Choices(unittest.TestCase):
    def test_a_new_install_and_an_old_one_stay_dark(self):
        self.assertEqual(DEFAULTS["settings"]["theme"], "dark")

    def test_only_the_three_looks_are_known(self):
        for value in ("dark", "light", "system"):
            self.assertEqual(winutil.clean_theme(value), value)
        for value in ("", None, "auto", "Light", 3, ["light"]):
            self.assertEqual(winutil.clean_theme(value), "dark")

    def test_like_windows_follows_the_app_mode(self):
        self.assertTrue(winutil.theme_is_light("system", windows_light=True))
        self.assertFalse(winutil.theme_is_light("system", windows_light=False))
        self.assertTrue(winutil.theme_is_light("light", windows_light=False))
        self.assertFalse(winutil.theme_is_light("dark", windows_light=True))

    def test_the_title_bar_only_changes_for_a_chosen_light(self):
        # (dark and like Windows leave it to Windows' own mode, as before; a light window never gets a dark bar)
        self.assertFalse(winutil.frame_is_dark("light", windows_light=False))
        self.assertTrue(winutil.frame_is_dark("dark", windows_light=False))
        self.assertFalse(winutil.frame_is_dark("dark", windows_light=True))
        self.assertTrue(winutil.frame_is_dark("system", windows_light=False))
        self.assertFalse(winutil.frame_is_dark("system", windows_light=True))

    def test_the_window_color_before_the_page_paints_matches(self):
        self.assertEqual(winutil.WINDOW_BG["dark"], "#16171b")     # (what it always was)
        self.assertNotEqual(winutil.WINDOW_BG["light"], winutil.WINDOW_BG["dark"])


class FromTheWindow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.cfg)
        self.api = Api(SimpleNamespace(config=self.cfg, manager=self.m))

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def test_each_look_can_be_saved_and_sets_the_title_bar(self):
        for value in ("light", "system", "dark"):
            with mock.patch.object(winutil, "set_frame_theme") as frame:
                self.assertTrue(self.api.set_setting("theme", value)["ok"], value)
            self.assertEqual(self.cfg["settings"]["theme"], value)
            frame.assert_called_once_with(value)

    def test_nothing_else_can_be_saved(self):
        for value in ("", None, "auto", "Light", "blue", 1):
            with mock.patch.object(winutil, "set_frame_theme") as frame:
                answer = self.api.set_setting("theme", value)
            self.assertFalse(answer["ok"], value)
            self.assertEqual(answer["error"], "Choose a look from the list")
            self.assertEqual(self.cfg["settings"]["theme"], "dark")
            frame.assert_not_called()


class Page(unittest.TestCase):
    def test_the_preview_understands_theme_flags(self):
        mock_js = (UI / "mock.js").read_text(encoding="utf-8")
        self.assertIn("theme=(light|system|dark)", mock_js)

    def test_the_window_follows_the_setting_and_the_phone_page_stays_dark(self):
        app = (UI / "app.js").read_text(encoding="utf-8")
        self.assertIn("applyTheme(S.data.settings && S.data.settings.theme)", app)
        phone = (UI / "phone.html").read_text(encoding="utf-8")
        self.assertNotIn("data-theme", phone)
        self.assertNotIn("prefers-color-scheme: light", phone)



class TheWindowsAddress(unittest.TestCase):
    """The window opens index.html as a file: nothing may follow it in the address, or the "?" becomes
    part of the file's name and the window stays empty (as it did once, with ?theme=)."""

    def test_the_window_opens_the_plain_file(self):
        app = (Path(__file__).resolve().parent.parent / "glowstage" / "app.py").read_text(encoding="utf-8")
        self.assertIn('url=(UI_DIR / "index.html").as_uri(),', app)
        self.assertNotIn('as_uri() +', app)

    def test_the_page_remembers_the_look_itself(self):
        ui = Path(__file__).resolve().parent.parent / "glowstage" / "ui"
        self.assertIn('localStorage.getItem("glowstage.theme")', (ui / "index.html").read_text(encoding="utf-8"))
        self.assertIn('localStorage.setItem("glowstage.theme"', (ui / "app.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
