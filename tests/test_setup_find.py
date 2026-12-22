"""Setup's index and Ctrl+K's settings: every setting that was added lately is found by a few words, and what it
jumps to exists. The search itself (glowstage/ui/commands.js) runs with Node; the rows and controls it jumps to are
read from setup.js and index.html."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "setup_find_runner.js"
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
INDEX = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
MOCK = (UI / "mock.js").read_text(encoding="utf-8")


def search(texts):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(texts), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return {text: found for text, found in json.loads(out)}


# what people type -> where the first result must jump (the "go" of the setting)
FINDS = {
    "razer": "set-razer",
    "steelseries": "set-steelseries",
    "openrgb": "set-pc",
    "ram": "set-pc",
    "hue bridge": "set-hubs",
    "pair": "set-hubs",
    "dmx": "set-hubs",
    "forget": "set-hubs",
    "add a light": "add-section",
    "ip address": "add-section",
    "volume": "volume-keys",
    "volume number keys": "volume-keys",
    "f1 f12": "timer-keys",
    "timers f1": "timer-keys",
    "hold ctrl alt shift": "hotkey-glow",
    "keys light up": "hotkey-glow",
    "wasd": "game-keys",
    "light up wasd while i play": "game-keys",
    "mic mute": "mic-mute",
    "mute microphone": "mic-mute",
    "microphone muted": "mic-mute",
    "attention": "attention",
    "pulse when a program": "attention",
    "listen spotify only": "show:#show-listen-app,#show-listen-pc",
    "one program": "show:#show-listen-app,#show-listen-pc",
    "black bars": "fx:screen",
    "letterbox": "fx:screen",
    "film": "fx:screen",
    "weather": "fx:weather",
    "weather town": "fx:weather",
    "app color": "fx:app_color",
    "the app you're in": "fx:app_color",
    "home assistant": "mqtt",
    "mqtt": "mqtt",
    "obs scene": "obs-scenes",
    "scene look": "obs-scenes",
    "elite dangerous": "game-elite",
    "war thunder": "game-wt",
    "gran turismo": "game-gt7",
    "gt7": "game-gt7",
    "ps5": "game-gt7",
    "playstation": "game-gt7",
    "automobilista": "game-racing",
    "command line": "command-line",
    "--flash": "command-line",
    "flash": "command-line",
    "desktop shortcut": "shortcut",
    "auto update": "auto-update",
    "updates": "auto-update",
    "stream deck": "phone-links",
    "doorbell": "sound-alerts",
    "smoke alarm": "sound-alerts",
    "deaf": "sound-alerts",
    "new year": "newyear",
    "quiet hours": "quiet-hours",
    "do not disturb": "quiet-hours",
    "ok to wake": "ok-to-wake",
    "child bedside lamp": "ok-to-wake",
    "stay in bed": "ok-to-wake",
}
# (what must be among the results, though not first)
ALSO = [("stream deck", "command-line"), ("ams2", "game-racing"), ("caps lock", "lock-keys"), ("epilepsy", "soft_flashes"),
        ("mute", "change-keys"), ("pulse", "pulse"), ("doorbell", "command-line"), ("notification", "attention"),
        ("hotkey", "change-keys"), ("shut down", "pc_lights_off_at_shutdown"), ("netflix", "auto_video")]
SPECIAL = {"pulse", "shortcut", "paste-colors"}


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class FoundByWords(unittest.TestCase):
    def test_the_first_result_is_the_setting_meant(self):
        got = search(list(FINDS))
        for text, go in FINDS.items():
            with self.subTest(typed=text):
                self.assertTrue(got[text], "nothing found")
                self.assertEqual(got[text][0]["go"], go, [r["name"] for r in got[text]][:4])

    def test_these_are_among_the_results(self):
        got = search([text for text, _ in ALSO])
        for text, go in ALSO:
            with self.subTest(typed=text):
                self.assertIn(go, [r["go"] for r in got[text]])

    def test_a_single_letter_finds_no_settings(self):
        self.assertEqual(search(["a"])["a"], [])

    def test_nonsense_finds_nothing(self):
        self.assertEqual(search(["zzzqqq"])["zzzqqq"], [])


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class JumpsLandSomewhere(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = subprocess.run(["node", "-e", "process.stdout.write(JSON.stringify(require('./glowstage/ui/commands.js').SETTINGS))"],
                             capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
        cls.settings = json.loads(out)

    def test_each_setting_has_a_name_a_place_words_and_a_jump(self):
        for s in self.settings:
            with self.subTest(name=s.get("name")):
                self.assertTrue(all(s.get(k) for k in ("name", "where", "words", "go")))

    def test_no_setting_is_listed_twice_under_one_name(self):
        names = [s["name"] for s in self.settings]
        self.assertEqual(len(names), len(set(names)))

    def test_a_setup_row_is_marked_for_each_jump(self):
        for s in self.settings:
            go = s["go"]
            if go in SPECIAL or go.startswith(("fx:", "show:")):
                continue
            with self.subTest(go=go):
                self.assertIn(f'"{go}"', SETUP)       # (as data-find, or as the key of a row that marks itself)

    def test_the_connections_mark_themselves_and_ctrl_k_lists_them_once(self):
        self.assertIn('id, "data-find": id || "set-hubs" }', SETUP)
        self.assertEqual({s["go"] for s in self.settings if s.get("setup")}, {"set-pc", "set-razer", "set-steelseries", "set-hubs", "add-section"})
        self.assertIn("for (const s of Commands.SETTINGS) if (!s.setup) ", APP)       # (Ctrl+K has "Setup: PC lighting" and "Setup: Add a light")
        self.assertIn('where === "set-hubs" ? at("add-section")', APP)                  # (no bridge yet: where you add one)

    def test_the_rows_that_mark_themselves_by_key_do(self):
        self.assertRegex(SETUP, r'const settingRow = \(key, label, sub\) => h\("label", \{ class: "toggle-row", "data-find": key \}')
        self.assertRegex(SETUP, r'const pick = \(key, label, options, value\) => h\("label", \{ class: "toggle-row", "data-find": key \}')

    def test_the_controls_a_jump_goes_to_exist(self):
        for ident in ("show-listen-app", "show-listen-pc", "fx-weather-town", "fx-screen-bars", "fx-appcolor-other"):
            with self.subTest(id=ident):
                self.assertIn(f'id="{ident}"', INDEX)
        for fx in ("weather", "screen", "app_color"):
            with self.subTest(effect=fx):
                self.assertIn(f'"{fx}"', MOCK)

    def test_the_jump_knows_every_kind(self):
        jump = APP[APP.index("function findSetting"):]
        for kind in ('where === "pulse"', 'where === "shortcut"', 'where === "paste-colors"','startsWith("fx:")', 'startsWith("show:")'):
            self.assertIn(kind, jump)

    def test_a_jump_highlights_and_respects_reduced_motion(self):
        self.assertIn("smoothScroll()", APP[APP.index("function landOn"):APP.index("function jumpToEffect")])
        self.assertRegex(CSS, r"\.is-found\s*\{[^}]*outline:")
        self.assertRegex(CSS, r"@media \(prefers-reduced-motion: reduce\)\s*\{\s*\.is-found\s*\{\s*animation: none")


class TabsOfSetup(unittest.TestCase):
    """Setup shows one topic at a time (setup.js, buildSetupTabs): the behaviour has its own tests in test_setup_tabs.py."""

    def test_a_named_tab_list_of_buttons(self):
        build = SETUP[SETUP.index("function buildSetupTabs"):]
        self.assertIn('role: "tablist"', build)
        self.assertIn('"aria-label": "Setup topics"', build)
        self.assertIn('role: "tab"', build)

    def test_the_old_scroll_watching_index_is_gone(self):
        for name in ("IntersectionObserver", "markIndex", "indexWatch", "buildIndex"):
            self.assertNotIn(name, SETUP)
        self.assertNotIn(".set-index", CSS)

    def test_only_sections_that_are_drawn_have_a_tab(self):
        # (a tab is made from the sections drawn, so a Razer or Genre AI section that returns nothing doesn't get one)
        self.assertIn('el.tagName === "SECTION"', SETUP)
        self.assertIn("body.children", SETUP)

    def test_it_looks_like_the_rest_in_both_looks(self):
        css = CSS[CSS.index(".set-tabbar {"):CSS.index(".is-found")]
        self.assertNotRegex(css, r"#[0-9a-fA-F]{3,8}\b")          # (only the colors of the look, which has a dark and a light one)
        self.assertNotIn("outline: none", css)                      # (the page-wide focus ring covers the tabs)
        self.assertRegex(CSS, r"(?m)^:focus-visible\s*\{\s*outline:\s*2px solid")
        self.assertRegex(css, r"\.set-tabs\s*\{[^}]*overflow-x: auto")     # (a narrow window scrolls the bar, not the page)


if __name__ == "__main__":
    unittest.main()
