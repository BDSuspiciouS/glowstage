"""Setup -> Automatic is grouped under short sub-headings. The rows, their marks (Ctrl+K and "What's switched on" jump to
them by the key of their data-find) and their order inside each group are read from setup.js, commands.js and overview.py."""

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
# the function alone: the order of its groups and of the calls that build the rows
BODY = between(SETUP, "function automaticSection()", "/* \"When you're idle: dim the lights\"")

# every mark the section had before it was grouped: key -> how its row is written
MARKS = {
    "auto_game": r'pick\("auto_game"', "auto_video": r'pick\("auto_video"', "auto_call": r'pick\("auto_call"',
    "auto_live": r'pick\("auto_live"', "auto_show": r'pick\("auto_show"', "away_lights": r'pick\("away_lights"',
    "idle_dim": r'pick\("idle_dim"', "battery": r'\), "battery"\)',
    "attention": r'\), "attention"\)', "sound-alerts": r'\), "sound-alerts"\)', "clap": r'\), "clap"\)',
    "net-watch": r'"data-find": "net-watch"', "rain-watch": r'"data-find": "rain-watch"', "air-watch": r'"data-find": "air-watch"', "busy": r'"data-find": "busy"',
    "app-looks": r'"data-find": "app-looks"',
    "obs": r'\), "obs"\)', "obs-scenes": r'\), "obs-scenes"\)',
}

# (heading, the first thing under it in automaticSection, in the order they must appear)
GROUPS = [
    ("Games, videos and calls", ['pick("auto_game"', 'pick("auto_video"', 'pick("auto_call"']),
    ("Music and apps", ['pick("auto_show"', "appLooks()"]),
    ("Signals", ["attentionRows()", "soundAlertRows()", "clapRows()", "netWatchRows()", "rainWatchRows()", "airWatchRows()", "busyRows()"]),
    ("When you're away or idle", ['pick("away_lights"', "idleDimRows(pick)"]),
]


class AutomaticLayout(unittest.TestCase):
    def test_the_section_keeps_its_id_and_its_title(self):
        self.assertIn('id: "set-automatic"', BODY)
        self.assertIn('h3", { text: "Automatic" }', BODY)

    def test_the_headings_are_there_in_order_and_are_real_headings(self):
        at = -1
        for title, _ in GROUPS:
            m = re.search(r'h\("h4", \{ class: "set-sub", text: "%s" \}\)' % re.escape(title), BODY)
            self.assertIsNotNone(m, title)
            self.assertGreater(m.start(), at, f"{title} is out of order")
            at = m.start()
        # (all sub-headings of the page are h4 and get aria-level 3 in refresh)
        self.assertIn('querySelectorAll("h4")) hd.setAttribute("aria-level", "3")', SETUP)
        self.assertRegex(CSS, r"\.set-sub \{")

    def test_the_pause_row_and_the_intro_stay_above_the_first_group(self):
        first = BODY.index('text: "Games, videos and calls"')
        for needle in ["Your lights change by themselves", "pauseAutomatic(60)", "resumeAutomatic"]:
            self.assertLess(BODY.index(needle), first, needle)

    def test_each_row_sits_under_its_heading(self):
        heads = [(BODY.index(f'text: "{t}"'), t) for t, _ in GROUPS]
        end_of_groups = BODY.index("obsLooks(pick)")
        bounds = [p for p, _ in heads] + [end_of_groups]
        for i, (title, rows) in enumerate(GROUPS):
            lo, hi = bounds[i], bounds[i + 1]
            last = lo
            for row in rows:
                at = BODY.find(row, lo)
                self.assertTrue(lo < at < hi, f"{row} is not under {title}")
                self.assertGreater(at, last, f"{row} is out of order under {title}")
                last = at

    def test_the_obs_block_comes_last_with_its_own_headings(self):
        self.assertGreater(BODY.index("obsLooks(pick)"), BODY.index("idleDimRows(pick)"))
        obs = between(SETUP, "function obsLooks(pick)", "/* A look while an app is open")
        titles = re.findall(r'h\("h4", \{ class: "set-sub", text: "([^"]+)" \}\)', obs)
        self.assertEqual(titles, ["When you stream or record in OBS", "A look for each OBS scene"])
        self.assertLess(obs.index(titles[0]), obs.index('pick("auto_live"'))
        self.assertLess(obs.index('pick("auto_live"'), obs.index(titles[1]))

    def test_every_mark_is_still_there_exactly_once(self):
        for key, pattern in MARKS.items():
            self.assertEqual(len(re.findall(pattern, WHOLE)), 1, key)

    def test_the_group_headings_are_not_marked(self):
        # (a mark on a heading is a jump target: the groups are only for reading)
        for title, _ in GROUPS:
            self.assertNotRegex(BODY, r'mark\(h\("h4", \{ class: "set-sub", text: "%s"' % re.escape(title))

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
