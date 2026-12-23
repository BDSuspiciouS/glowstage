"""The phone page's tab bar (phone.html): Home, Lights and More, which sections each shows, the tab that is remembered (and
storage that is blocked), the #home / #lights / #more address, the "running" line with its Stop, and the ARIA of the tabs."""
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from glowstage.paths import UI_DIR

PHONE = (UI_DIR / "phone.html").read_text(encoding="utf-8").replace("\r\n", "\n")
STYLE = PHONE[PHONE.index("<style>"):PHONE.index("</style>")]
RUNNER = Path(__file__).parent / "phone_tabs_runner.js"
NODE = shutil.which("node") or (r"C:\Program Files\nodejs\node.exe" if os.path.exists(r"C:\Program Files\nodejs\node.exe") else None)


def panel(name: str) -> str:
    """The markup of one tab's panel (the three panels sit one after the other inside <main>)."""
    start = PHONE.index(f'<div id="panel-{name}"')
    ends = [PHONE.find(f'<div id="panel-{n}"', start + 1) for n in ("lights", "more")] + [PHONE.index("</main>")]
    return PHONE[start:min(e for e in ends if e > start)]


def titles(name: str) -> list[str]:
    return re.findall(r"<h2[^>]*>([^<]+)</h2>", panel(name))


class Markup(unittest.TestCase):
    def test_home_has_status_power_and_the_everyday_controls(self):
        home = panel("home")
        for needle in ('id="sub"', 'id="power"', 'id="bright"', 'id="presets"', 'id="colors"', 'id="undo"', 'id="redo"'):
            self.assertIn(needle, home)
        self.assertEqual(titles("home"), ["Why did my lights change?", "Brightness", "Presets", "Color"])

    def test_lights_has_the_groups_and_the_lights(self):
        lights = panel("lights")
        for needle in ('id="groups-box"', 'id="groups"', 'id="lights-box"', 'id="lights"'):
            self.assertIn(needle, lights)
        self.assertEqual(titles("lights"), ["Lights"])

    def test_more_has_everything_else_in_the_order_people_use_it(self):
        self.assertEqual(titles("more"), ["Looks", "Light show", "Busy", "Sound alerts", "From a photo", "Find my lights", "Pause automatic looks",
                                          "Countdown", "Focus timer", "Sleep timer", "Breathe"])
        more = panel("more")
        for needle in ('id="looks"', 'id="show"', 'id="photo-btn"', 'id="find"', 'id="auto-box"', 'id="sleep"', 'id="busy"', 'id="sound"'):
            self.assertIn(needle, more)
        self.assertLess(more.index('id="looks"'), more.index('id="show"'))
        self.assertLess(more.index('id="show"'), more.index('id="countdown-list"'))
        self.assertLess(more.index(">Lights and looks<"), more.index(">Timers<"))

    def test_every_section_sits_in_exactly_one_panel(self):
        self.assertEqual(PHONE.count("<section"), sum(panel(n).count("<section") for n in ("home", "lights", "more")))
        for pid in re.findall(r'<(?:button|input|div|span)[^>]* id="([a-z-]+)"', PHONE[PHONE.index("<main>"):PHONE.index("</main>")]):
            self.assertEqual(PHONE.count(f'id="{pid}"'), 1, pid)

    def test_what_is_outside_the_panels_shows_on_every_tab(self):
        top = PHONE[PHONE.index("<main>"):PHONE.index('<div id="panel-home"')]
        for needle in ('id="banner"', 'id="toast"', 'id="countdown-ring"', 'id="notes"', 'id="running"'):
            self.assertIn(needle, top)

    def test_the_hints_are_one_short_line(self):
        for hint in re.findall(r'<p class="hint"[^>]*>([^<]+)</p>', PHONE):
            self.assertLessEqual(len(hint), 80, hint)
            self.assertNotIn("!", hint)


class Aria(unittest.TestCase):
    def test_a_tablist_with_three_tabs_that_control_their_panels(self):
        self.assertEqual(len(re.findall(r'role="tablist"', PHONE)), 1)
        tabs = re.findall(r'<button class="tab" id="(tab-\w+)"[^>]*role="tab"[^>]*aria-selected="(\w+)"[^>]*aria-controls="(panel-\w+)"', PHONE)
        self.assertEqual([t[0] for t in tabs], ["tab-home", "tab-lights", "tab-more"])
        self.assertEqual([t[1] for t in tabs], ["true", "false", "false"])
        for tab, _sel, controls in tabs:
            self.assertRegex(PHONE, rf'<div id="{controls}" role="tabpanel" aria-labelledby="{tab}"')
        self.assertEqual(PHONE.count('role="tabpanel"'), 3)

    def test_the_only_tab_stop_is_the_chosen_tab(self):
        self.assertNotRegex(re.search(r'<button class="tab" id="tab-home"[^>]*>', PHONE).group(0), "tabindex")
        for name in ("lights", "more"):
            self.assertIn('tabindex="-1"', re.search(rf'<button class="tab" id="tab-{name}"[^>]*>', PHONE).group(0))

    def test_each_tab_has_an_icon_and_a_word(self):
        for name, word in (("home", "Home"), ("lights", "Lights"), ("more", "More")):
            tab = re.search(rf'<button class="tab" id="tab-{name}".*?</button>', PHONE, re.S).group(0)
            self.assertIn('<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">', tab)
            self.assertIn(f"<span>{word}</span>", tab)

    def test_the_bar_is_a_labelled_nav_fixed_to_the_bottom_and_safe_area_aware(self):
        self.assertRegex(PHONE, r'<nav class="tabbar" id="tabbar" aria-label="[^"]+">')
        rule = re.search(r"\.tabbar\s*\{([^}]*)\}", STYLE).group(1)
        self.assertIn("position: fixed", rule)
        self.assertIn("bottom: 0", rule)
        self.assertIn("env(safe-area-inset-bottom)", rule)

    def test_a_tab_is_a_touch_target_and_has_the_pages_focus_ring(self):
        tab = re.search(r"\.tab\s*\{([^}]*)\}", STYLE).group(1)
        self.assertGreaterEqual(int(re.search(r"min-height:\s*(\d+)px", tab).group(1)), 44)
        self.assertRegex(STYLE, r"(?m)^\s*:focus-visible\s*\{\s*outline:\s*2px solid")

    def test_the_last_section_and_the_toast_clear_the_bar(self):
        self.assertRegex(STYLE, r"main \{[^}]*padding:[^;]*var\(--bar\)")
        self.assertRegex(STYLE, r"\.toast \{[^}]*bottom: calc\(var\(--bar\)")

    def test_the_selected_tab_is_not_told_by_color_alone(self):
        self.assertRegex(STYLE, r"\.tab\[aria-selected=true\]\s*\{[^}]*box-shadow")


@unittest.skipUnless(NODE, "needs Node")
class PageRuns(unittest.TestCase):
    def run_page(self, **options) -> list[dict]:
        out = subprocess.run([NODE, str(RUNNER), str(UI_DIR / "phone.html"), json.dumps(options)], capture_output=True, text=True,
                             encoding="utf-8", timeout=60)
        result = json.loads(out.stdout)
        self.assertNotIn("crash", result)
        return result["snapshots"]

    def shown(self, snap) -> list[str]:
        return [t for t, hidden in snap["hidden"].items() if not hidden]

    def test_it_opens_on_home_and_only_that_panel_shows(self):
        start = self.run_page()[0]
        self.assertEqual(self.shown(start), ["home"])
        self.assertEqual(start["selected"], {"home": "true", "lights": "false", "more": "false"})
        self.assertEqual(start["tabIndex"], {"home": 0, "lights": -1, "more": -1})
        self.assertEqual(start["replaced"], [])                  # (opening it writes nothing)

    def test_each_tab_shows_only_its_panel_and_goes_to_the_top_without_redrawing(self):
        snaps = self.run_page(steps=["click:lights", "click:more", "click:home"])
        self.assertEqual([self.shown(s) for s in snaps], [["home"], ["lights"], ["more"], ["home"]])
        self.assertEqual([s["scrolls"] for s in snaps], [0, 1, 2, 3])
        self.assertEqual({s["lightsDrawn"] for s in snaps}, {1})                       # (the list was drawn once, not again)
        self.assertEqual([r for s in snaps for r in s["requests"]], [])               # (and nothing was asked of the PC)
        self.assertEqual(snaps[1]["selected"]["lights"], "true")
        self.assertEqual(snaps[1]["tabIndex"], {"home": -1, "lights": 0, "more": -1})

    def test_arrow_keys_home_and_end_move_between_the_tabs(self):
        snaps = self.run_page(steps=["key:home:ArrowRight", "key:lights:ArrowRight", "key:more:ArrowRight", "key:home:ArrowLeft",
                                     "key:home:End", "key:more:Home", "key:home:a"])
        self.assertEqual([self.shown(s) for s in snaps[1:]], [["lights"], ["more"], ["home"], ["more"], ["more"], ["home"], ["home"]])
        self.assertEqual(snaps[1]["focused"]["lights"], 1)

    def test_the_chosen_tab_is_remembered_and_the_address_follows(self):
        snaps = self.run_page(steps=["click:more"])
        self.assertEqual(snaps[1]["stored"], "more")
        self.assertEqual(snaps[1]["hash"], "#more")
        self.assertEqual(self.shown(self.run_page(stored="more")[0]), ["more"])
        self.assertEqual(self.shown(self.run_page(stored="lights")[0]), ["lights"])
        self.assertEqual(self.shown(self.run_page(stored="nonsense")[0]), ["home"])

    def test_blocked_storage_does_not_break_the_tabs(self):
        snaps = self.run_page(stored="blocked", steps=["click:lights", "click:more"])
        self.assertEqual([self.shown(s) for s in snaps], [["home"], ["lights"], ["more"]])
        self.assertIsNone(snaps[-1]["stored"])

    def test_a_hash_opens_its_tab_before_the_remembered_one(self):
        self.assertEqual(self.shown(self.run_page(hash="#lights", stored="more")[0]), ["lights"])
        self.assertEqual(self.shown(self.run_page(hash="#more")[0]), ["more"])
        self.assertEqual(self.shown(self.run_page(hash="#home", stored="more")[0]), ["home"])
        self.assertEqual(self.shown(self.run_page(hash="#elsewhere", stored="more")[0]), ["more"])

    def test_a_hash_change_while_the_page_is_open_switches_tab(self):
        snaps = self.run_page(steps=["hash:#lights", "hash:#nonsense"])
        self.assertEqual([self.shown(s) for s in snaps], [["home"], ["lights"], ["lights"]])

    RUNNING = dict(
        focus={"phase": "work", "label": "Work, round 1 of 4", "text": "18:00 left", "last": ""},
        breathe={"phase": "in", "label": "Box: breathe in", "text": "2:00 left", "last": "", "minutes": 3, "lengths": [1, 3], "patterns": []},
        countdown={"items": [{"id": 7, "name": "Tea", "state": "running", "clock": "4:59", "left": 299},
                             {"id": 8, "name": "Egg", "state": "ringing", "clock": "0:00", "left": 0}], "choices": [3], "full": False},
        busy={"on": True, "state": "busy", "text": "Busy until 14:00"}, show=True)

    def test_nothing_running_means_no_line(self):
        snap = self.run_page()[0]
        self.assertTrue(snap["runningHidden"])
        self.assertEqual(snap["running"], [])

    def test_what_runs_shows_above_home_and_lights_with_its_stop(self):
        snaps = self.run_page(state=self.RUNNING, steps=["click:lights", "click:more", "click:home"])
        self.assertEqual([s["runningHidden"] for s in snaps], [False, False, True, False])     # (More says it on its rows)
        for snap in snaps:
            self.assertEqual([r["key"] for r in snap["running"]], ["focus", "breathe", "cd7", "busy", "show"])
        row = {r["key"]: r for r in snaps[0]["running"]}
        self.assertEqual(row["focus"]["text"], "Focus: Work, round 1 of 4")
        self.assertEqual(row["cd7"]["text"], "Tea 4:59")
        self.assertEqual(row["busy"]["text"], "Busy until 14:00")
        self.assertEqual(row["cd7"]["stop"], "Stop Tea")
        self.assertNotIn("cd8", row)                        # (one that rings has its own card at the top)

    def test_stop_in_the_line_sends_the_same_actions_as_the_sections(self):
        keys = ["focus", "breathe", "cd7", "busy", "show"]
        snaps = self.run_page(state=self.RUNNING, steps=[f"stop:{k}" for k in keys])
        self.assertEqual(snaps[-1]["requests"], [
            {"do": "focus", "action": "stop"}, {"do": "breathe", "action": "stop"}, {"do": "countdown", "action": "stop", "id": 7},
            {"do": "busy", "action": "free"}, {"do": "show", "on": False}])

    def test_a_breathe_that_just_ended_is_not_running(self):
        state = dict(self.RUNNING, breathe={"phase": "done", "label": "Done", "text": "", "last": "", "minutes": 3, "lengths": [1], "patterns": []})
        keys = [r["key"] for r in self.run_page(state=state)[0]["running"]]
        self.assertNotIn("breathe", keys)

    def test_a_sleep_timer_shows_and_stops_like_its_section(self):
        snaps = self.run_page(state={"sleep": {"until": 1_900_000_000}}, steps=["stop:sleep"])
        row = {r["key"]: r for r in snaps[0]["running"]}
        self.assertTrue(row["sleep"]["text"].startswith("Sleep timer: lights off at "))     # (the clock is local time)
        self.assertEqual(snaps[-1]["requests"], [{"do": "sleep", "minutes": 0}])

    def test_a_free_or_unset_busy_is_not_running(self):
        state = {"busy": {"on": True, "state": "free", "text": "Free"}}
        self.assertEqual(self.run_page(state=state)[0]["running"], [])


if __name__ == "__main__":
    unittest.main()
