"""Setup -> App and Setup -> Keyboard are grouped under short sub-headings. The rows, their marks (Ctrl+K jumps to them by the key of their
data-find) and their order inside each group are read from setup.js and commands.js."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
COMMANDS = (UI / "commands.js").read_text(encoding="utf-8")
APPJS = (UI / "app.js").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")


def between(text, start, end):
    a = text.index(start)
    return text[a:text.index(end, a)]


# the function alone: the order of the groups and of the calls that build the rows
BODY = between(SETUP, "function appSection()", "/* \"Change keys\": every hotkey action")
# the whole section: the function and the helpers that build its rows
WHOLE = between(SETUP, "/* Setup → Keyboard is one list", "function appSection()")
SETTING_ROW = between(SETUP, "const settingRow = ", "const appChanged")
KEYBOARD = between(SETUP, "function hotkeysLine(", "function appSection()")

# every mark of the two sections, but for the plain toggles: key -> how its row is written
MARKS = {
    "theme": r'"data-find": "theme"', "ui_zoom": r'"data-find": "ui_zoom"',
    "lock-keys": r'keyRow\("lock-keys"', "mic-mute": r'autoLine\("mic-mute"', "signal-keys": r'keyRow\("signal-keys"',
    "volume-keys": r'keyRow\("volume-keys"', "timer-keys": r'keyRow\("timer-keys"',
    "game-keys": r'keyRow\("game-keys"', "hotkey-glow": r'"data-find": "hotkey-glow"', "paint-keys": r'autoLine\("paint-keys"',
    "auto-update": r'"data-find": "auto-update"', "change-keys": r'"data-find": "change-keys"',
    "command-line": r'openCommandLine \}\), "command-line"\)',
    "pc_lights_off_at_shutdown": r'"data-find": "pc_lights_off_at_shutdown"',
}
# the plain toggles of App, made by row(key, label): their data-find is the key itself
ROWS = ["close_to_tray", "autostart", "start_minimized", "restore_on_launch", "lights_on_at_startup", "soft_flashes",
        "colorblind_signals"]

# (heading, what is under it in appSection, in the order they must appear)
GROUPS = [
    ("Look and comfort", ['"data-find": "theme"', '"data-find": "ui_zoom"', 'row("soft_flashes"',
                          'row("colorblind_signals"']),
    ("Starting and closing", ['row("close_to_tray"', 'row("autostart"', 'row("start_minimized"', 'row("restore_on_launch"',
                              'row("lights_on_at_startup"', "shutdownRow()"]),
    ("Updates", ["versionRow()", "autoUpdateRows(s)"]),
    # (the command line and the checks that look into problems are one fold, "Advanced", at the end)
    ("Help and about", ['text: "Show the welcome tour"', 'text: "Keyboard shortcuts"', 'text: "Project page"', "btn-support",
                        'foldable("app-advanced"', 'text: "Check my setup"',
                        'text: "Report a problem"', 'text: "Restart Glowstage"', 'text: "Command line"']),
]

# what is on Setup -> Keyboard, in order: the hotkeys' line and what it opens, the lines of the list, then what is drawn
KEYBOARD_ORDER = ['autoLine("hotkeys"', '"data-find": "change-keys"', "hotkeyList()", "hotkeyGlowRows()", "function keyboardSection()",
                  "lockKeysRows]", "micMuteRows]", "signalKeysRows]", "volumeRows]", "timerKeysRows]", "gameKeysRows]",
                  'h("h3", { text: "Keyboard" })', "hotkeysLine(shows(", "paintRow(boards)", "autoGroups(items", '"data-find": "no-keyboard"']


class AppLayout(unittest.TestCase):
    def test_the_section_keeps_its_id_and_its_title(self):
        self.assertIn('id: "set-app"', BODY)
        self.assertIn('h("h3", { text: "App" })', BODY)

    def test_the_headings_are_there_in_order_and_are_real_headings(self):
        at = -1
        for title, _ in GROUPS:
            ms = re.findall(r'h\("h4", \{ class: "set-sub", text: "%s" \}\)' % re.escape(title), BODY)
            self.assertEqual(len(ms), 1, title)
            m = re.search(r'h\("h4", \{ class: "set-sub", text: "%s" \}\)' % re.escape(title), BODY)
            self.assertGreater(m.start(), at, f"{title} is out of order")
            at = m.start()
        # (all sub-headings of the page are h4 and get aria-level 3 in refresh)
        self.assertIn('querySelectorAll("h4")) hd.setAttribute("aria-level", "3")', SETUP)
        self.assertRegex(CSS, r"\.set-sub \{")

    def test_the_first_heading_follows_the_section_title_directly(self):
        self.assertLess(BODY.index('h("h3", { text: "App" })'), BODY.index('text: "Look and comfort"'))
        between_them = BODY[BODY.index('h("h3", { text: "App" })'):BODY.index('text: "Look and comfort"')]
        self.assertNotIn("toggle-row", between_them)

    def test_each_row_sits_under_its_heading_in_order(self):
        heads = [BODY.index(f'text: "{t}"') for t, _ in GROUPS] + [len(BODY)]
        for i, (title, rows) in enumerate(GROUPS):
            lo, hi = heads[i], heads[i + 1]
            last = lo
            for row in rows:
                at = BODY.find(row, lo)
                self.assertTrue(lo < at < hi, f"{row} is not under {title}")
                self.assertGreater(at, last, f"{row} is out of order under {title}")
                last = at

    def test_every_row_of_the_section_is_in_a_group(self):
        # (nothing sits between the title and the first heading, and every row() call is one of the known ones)
        called = re.findall(r'\brow\("([a-z_]+)"', BODY)
        self.assertEqual(sorted(called), sorted(ROWS))

    def test_the_keyboard_section_holds_the_hotkeys_and_then_the_keys(self):
        self.assertIn('id: "set-keyboard"', KEYBOARD)
        self.assertIn('h("h3", { text: "Keyboard" })', KEYBOARD)
        at = [KEYBOARD.index(needle) for needle in KEYBOARD_ORDER]
        self.assertEqual(at, sorted(at))
        for needle in ('"hotkeys"', "lockKeysRows", "hotkeyList"):
            self.assertNotIn(needle, BODY, needle)

    def test_every_mark_is_still_there_exactly_once(self):
        for key, pattern in MARKS.items():
            self.assertEqual(len(re.findall(pattern, BODY + WHOLE)), 1, key)
        self.assertIn('autoLine("paint-keys"', WHOLE)
        self.assertIn('const row = settingRow;', BODY)
        self.assertIn('"data-find": key', SETTING_ROW)      # (the toggles' own mark is their setting key)

    def test_the_group_headings_are_not_marked(self):
        for title, _ in GROUPS:
            self.assertNotRegex(BODY, r'mark\(h\("h4", \{ class: "set-sub", text: "%s"' % re.escape(title))

    def test_the_rows_keep_their_handlers_and_labels(self):
        for needle in ['callRaw("set_setting", "theme"', 'callRaw("set_setting", "ui_zoom"',
                       '"aria-label": "Look of the window"', '"aria-label": "Text and control size"',
                       "onclick: openCheck",
                       "onclick: openReport", "onclick: openKeys", 'call("restart_app")', "openWizard()",
                       "onclick: openSupport", 'call("open_link", about.repo)']:
            self.assertIn(needle, BODY, needle)
        self.assertIn("onclick: openHotkeys", KEYBOARD)
        self.assertIn('call("set_setting", key, e.target.checked)', SETTING_ROW)
        self.assertIn('`Key for ${sig.label.toLowerCase()}`', WHOLE)

    def test_the_command_line_opens_its_own_window_from_the_advanced_fold(self):
        window = between(SETUP, "function openCommandLine()", "/** Setup → App → \"Lights when")
        self.assertIn('openModal({ title: "Command line"', window)
        self.assertIn("wide: true, top: true", window)
        self.assertNotIn("commandLineRows(", BODY)
        self.assertGreater(BODY.index("onclick: openCommandLine"), BODY.index('foldable("app-advanced"'))

    def test_ctrl_k_jumps_into_these_sections_land_on_a_row(self):
        for tab, at_least in (("App", 15), ("Keyboard", 11)):
            keys = re.findall(r'where: "Setup · %s", go: "([^"]+)"' % tab, COMMANDS)
            self.assertGreaterEqual(len(keys), at_least, tab)
            known = set(MARKS) | set(ROWS) | {"hotkeys", "check_updates", "room_lights_off_at_shutdown"}   # (the last two share a row: SETUP_SAME_ROW)
            for key in keys:
                self.assertIn(key, known, f"Ctrl+K jumps to {key}")

    def test_the_other_jumps_into_app_still_land_somewhere(self):
        self.assertIn('["Setup: App", "set-app"]', APPJS)
        self.assertIn('["Setup: Keyboard", "set-keyboard"]', APPJS)
        self.assertRegex(APPJS, r"function findSetting\(")
        whatsnew = (ROOT / "glowstage" / "whatsnew.py").read_text(encoding="utf-8")
        # (those go to the section itself, by its id: no row key follows "setup:app")
        self.assertNotRegex(whatsnew, r'"setup:app:')
        self.assertIn('id: "set-app"', BODY)

    def test_the_mock_flags_still_show_their_rows(self):
        mock = (UI / "mock.js").read_text(encoding="utf-8")
        for flag in ["signalkeys", "zoom=", "theme="]:
            self.assertIn(flag, mock)
        self.assertIn("signalKeysRows]", KEYBOARD)


if __name__ == "__main__":
    unittest.main()
