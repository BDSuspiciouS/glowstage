"""Setup -> Automatic is one list of lines. Their marks (Ctrl+K and "What's switched on" jump to them by the key of their
data-find) and their order are read from setup.js, commands.js and overview.py."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
COMMANDS = (UI / "commands.js").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
OVERVIEW = (ROOT / "glowstage" / "overview.py").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")


def between(text, start, end):
    a = text.index(start)
    return text[a:text.index(end, a)]


# the whole Automatic section: the function and the helpers that build its rows
WHOLE = between(SETUP, "function automaticSection()", "function scheduleSection()")
# the function alone: the order of the lines
BODY = between(SETUP, "/** The lines of a list in its two groups", "/* \"When you're idle: dim the lights\"")

# every mark the section has: key -> how its line or row is written
MARKS = {
    "auto_game": r'choice\("auto_game"', "auto_video": r'choice\("auto_video"', "auto_call": r'choice\("auto_call"',
    "auto_live": r'pick\("auto_live"', "auto_show": r'choice\("auto_show"', "away_lights": r'choice\("away_lights"',
    "idle_dim": r'autoLine\("idle_dim"', "battery": r'autoLine\("battery"',
    "attention": r'autoLine\("attention", name, main', "sound-alerts": r'return autoLine\("sound-alerts", name, main, \{ body',
    "clap": r'return autoLine\("clap", "Clap twice", main, \{ body', "net-watch": r'autoLine\("net-watch"',
    "rain-watch": r'autoLine\("rain-watch"', "air-watch": r'autoLine\("air-watch"', "busy": r'autoLine\("busy"',
    "app-looks": r'autoLine\("app-looks"',
    "obs": r'autoLine\("obs"', "obs-scenes": r'\), "obs-scenes"\)',
}

# (the lines, in the order they are listed)
LINES = ["auto_game", "auto_video", "auto_call", "auto_show", "app-looks", "attention", "sound-alerts", "clap", "net-watch",
         "rain-watch", "air-watch", "busy", "away_lights", "idle_dim", "battery", "obs"]


class AutomaticLayout(unittest.TestCase):
    def test_the_section_keeps_its_id_and_its_title(self):
        self.assertIn('id: "set-automatic"', BODY)
        self.assertIn('h3", { text: "Automatic" }', BODY)

    def test_the_two_headings_are_real_headings(self):
        for title in ('"On"', '"You can also switch on"'):
            self.assertIn(title, BODY)
        self.assertIn('h("h4", { class: "set-sub", text: title })', BODY)
        # (all sub-headings of the page are h4 and get aria-level 3 in refresh)
        self.assertIn('querySelectorAll("h4")) hd.setAttribute("aria-level", "3")', SETUP)
        self.assertRegex(CSS, r"\.set-sub \{")

    def test_the_pause_row_and_the_intro_stay_above_the_list(self):
        first = BODY.index("...autoGroups(")
        for needle in ["Your lights change by themselves", "pauseAutomatic(60)", "resumeAutomatic"]:
            self.assertLess(BODY.rindex(needle), BODY.rindex("...autoGroups("), needle)
        self.assertGreater(first, 0)

    def test_the_lines_are_listed_in_order(self):
        items = between(BODY, "const items = [", "\n  ];")
        self.assertEqual(re.findall(r'^    \["([^"]+)", \(\) =>', items, re.M), LINES)

    def test_the_scenes_of_obs_have_their_own_heading(self):
        obs = between(SETUP, "function obsLooks(pick)", "/* What the lines of Automatic do")
        self.assertEqual(re.findall(r'h\("h4", \{ class: "set-sub", text: "([^"]+)" \}\)', obs), ["A look for each OBS scene"])
        self.assertLess(obs.index('pick("auto_live"'), obs.index("A look for each OBS scene"))

    def test_every_mark_is_still_there_exactly_once(self):
        for key, pattern in MARKS.items():
            self.assertEqual(len(re.findall(pattern, WHOLE)), 1, key)

    def test_the_rows_keep_their_handlers_and_labels(self):
        for needle in ["callRaw(\"set_sound_alerts\"", "callRaw(\"set_app_looks\"", "callRaw(\"obs_set\"",
                       '"aria-label": "OBS WebSocket port"', '"aria-label": "What counts as on air"',
                       '"aria-label": `Look while ${a.name} is open`', 'save("net_watch"', 'save("rain_watch"']:
            self.assertIn(needle, WHOLE, needle)
        self.assertIn('callRaw("set_setting", key, value)', WHOLE)

    def test_ctrl_k_jumps_to_this_section_land_on_a_row(self):
        keys = re.findall(r'where: "Setup · Automatic", go: "([^"]+)"', COMMANDS)
        self.assertGreaterEqual(len(keys), 13)
        for key in keys:
            self.assertIn(key, MARKS, f"Ctrl+K jumps to {key}")

    def test_whats_switched_on_change_links_land_on_a_row(self):
        wanted = ["auto_game", "auto_video", "auto_call", "auto_live", "obs-scenes", "app-looks", "auto_show", "away_lights",
                  "idle_dim", "attention", "sound-alerts", "net-watch", "rain-watch", "busy"]
        for key in wanted:
            self.assertIn(f'"{key}"', OVERVIEW, f"overview.py no longer goes to {key}")
            self.assertIn(key, MARKS, key)
        self.assertIn("if (!on) return findSetting(where);", APP)

    def test_the_marked_rows_are_found_by_key_in_the_page(self):
        # (findSetting looks a row up by its data-find, wherever it sits in the section)
        self.assertRegex(APP, r"function findSetting\(")
        self.assertIn("data-find", APP)

    def test_an_app_look_is_one_line_though_a_schedule_entry_is_two(self):
        # (both rows are .sched-row; a schedule entry stacks its two lines, an app look keeps name, look and remove side by side)
        self.assertRegex(CSS, r"\.sched-row \{[^}]*flex-direction: column")
        self.assertRegex(CSS, r"\.app-looks \.sched-row \{[^}]*flex-direction: row")
        self.assertIn('h("div", { class: "sched-row" },\n    h("span", { class: "app-look-name"', SETUP)


if __name__ == "__main__":
    unittest.main()
