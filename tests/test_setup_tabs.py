"""Setup shows one topic at a time: six tabs, and only the sections of the chosen tab are shown. The code is cut out of
glowstage/ui/setup.js and app.js and run with Node against a small stand-in for the page (tests/setup_tabs_runner.js)."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_tabs_runner.js"
UI = ROOT / "glowstage" / "ui"
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")

GROUPS = {
    "lights": ["set-lights", "set-hubs", "add-section", "set-pc", "set-razer", "set-steelseries"],
    "games": ["set-games", "set-genre"],
    "automatic": ["set-automatic"],
    "schedule": ["set-schedule"],
    "phone": ["set-phone", "set-mqtt"],
    "app": ["set-app", "set-backups"],
}
TITLES = ["Lights", "Games", "Automatic", "Schedule", "Phone & home", "App"]


def run(case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def shown(r):
    return [id for id, hidden in r["hidden"] if not hidden]


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Grouping(unittest.TestCase):
    def test_the_table_is_the_six_tabs_in_order(self):
        r = run({"case": "draw"})
        self.assertEqual({t["id"]: t["sections"] for t in r["table"]}, GROUPS)
        self.assertEqual([t["title"] for t in r["table"]], TITLES)
        self.assertEqual([b["text"] for b in r["tabs"]], TITLES)

    def test_every_section_the_page_draws_is_in_a_tab(self):
        drawn = re.findall(r'h\("section", \{ class: "set-section", id: "([\w-]+)"', SETUP)
        self.assertEqual(sorted(drawn), sorted(sum(GROUPS.values(), [])))

    def test_the_sections_are_drawn_in_the_order_of_the_tabs(self):
        fill = SETUP[SETUP.index("  fill(body, lightsSection()"):]
        fill = fill[:fill.index(");")]
        names = re.findall(r"(\w+)Section\(\)", fill)
        self.assertEqual(names, ["lights", "hubs", "add", "openrgb", "razer", "steelseries", "games", "genre", "automatic",
                                 "schedule", "phone", "mqtt", "app", "backup"])

    def test_the_first_tab_shows_by_default_and_the_others_are_hidden_not_removed(self):
        r = run({"case": "draw"})
        self.assertEqual(r["tab"], "lights")
        self.assertEqual(shown(r), GROUPS["lights"])
        self.assertEqual(len(r["hidden"]), 14)                          # (all drawn: Ctrl+K and the code look them up)
        self.assertEqual(r["order"][0], "set-tabbar")                   # (the bar on top, the sections direct children under it)
        self.assertEqual(r["order"][1:], sum(GROUPS.values(), []))

    def test_a_click_shows_the_sections_of_that_tab_only(self):
        for tab, ids in GROUPS.items():
            with self.subTest(tab):
                r = run({"case": "click", "tab": tab})
                self.assertEqual(shown(r), ids)
                self.assertEqual(r["tab"], tab)

    def test_a_tab_whose_sections_are_all_missing_is_not_shown(self):
        # (no Razer, no Genre AI, no Home Assistant on this PC: those sections draw nothing; the others stay)
        r = run({"case": "draw", "sections": ["set-lights", "set-games", "set-automatic", "set-app"]})
        self.assertEqual([b["id"] for b in r["tabs"]], ["lights", "games", "automatic", "app"])
        r = run({"case": "draw", "sections": ["set-lights", "set-hubs", "set-schedule"]})
        self.assertEqual([b["id"] for b in r["tabs"]], ["lights", "schedule"])

    def test_the_chosen_tab_that_is_missing_falls_back_to_the_first_there_is(self):
        r = run({"case": "draw", "sections": ["set-games", "set-app"], "tab": "automatic"})
        self.assertEqual(shown(r), ["set-games"])

    def test_a_section_in_no_tab_stays_shown(self):
        r = run({"case": "draw", "sections": ["set-lights", "set-app", "set-newthing"], "tab": "app"})
        self.assertEqual(shown(r), ["set-app", "set-newthing"])

    def test_one_tab_alone_has_no_bar(self):
        r = run({"case": "draw", "sections": ["set-app", "set-backups"]})
        self.assertEqual(r["tabs"], [])
        self.assertEqual(shown(r), ["set-app", "set-backups"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class RememberedTab(unittest.TestCase):
    def test_setup_opens_where_you_left_it(self):
        r = run({"case": "draw", "stored": "schedule"})
        self.assertEqual(r["tab"], "schedule")
        self.assertEqual(shown(r), GROUPS["schedule"])

    def test_a_stored_name_that_is_no_tab_is_the_first_tab(self):
        r = run({"case": "draw", "stored": "nonsense"})
        self.assertEqual(shown(r), GROUPS["lights"])

    def test_a_click_is_kept_in_storage(self):
        r = run({"case": "click", "tab": "games"})
        self.assertEqual(r["stored"], "games")

    def test_blocked_storage_does_not_break_it(self):
        r = run({"case": "draw", "storage": "throws"})
        self.assertEqual(shown(r), GROUPS["lights"])
        r = run({"case": "click", "tab": "phone", "storage": "throws"})
        self.assertEqual(shown(r), GROUPS["phone"])                      # (it stays chosen while the window is open)

    def test_a_redraw_shows_the_same_tab(self):
        r = run({"case": "redraw", "tab": "automatic"})
        self.assertEqual(shown(r), GROUPS["automatic"])
        self.assertEqual([t["id"] for t in r["tabs"] if t["selected"] == "true"], ["automatic"])

    def test_storage_is_only_touched_inside_try(self):
        for m in re.finditer(r"localStorage\.", SETUP):
            before = SETUP[max(0, m.start() - 80):m.start()]
            self.assertIn("try {", before)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class JumpsSwitchTheTab(unittest.TestCase):
    def test_unfold_to_switches_to_the_tab_of_the_row_and_opens_its_fold(self):
        r = run({"case": "unfold"})                                      # (the row sits in a fold in set-app, the tab shown is Lights)
        self.assertEqual(r["tab"], "app")
        self.assertEqual(shown(r), GROUPS["app"])
        self.assertTrue(r["open"])
        self.assertEqual(r["stored"], "app")

    def test_unfold_to_leaves_the_tab_when_the_row_is_already_shown(self):
        r = run({"case": "unfold", "tab": "app", "stored": "lights"})
        self.assertEqual(shown(r), GROUPS["app"])
        self.assertEqual(r["stored"], "lights")                          # (nothing to switch: nothing written)

    def test_a_section_name_gives_its_section_on_its_own_tab(self):
        for tab, ids in GROUPS.items():
            for id in ids:
                with self.subTest(id):
                    r = run({"case": "section", "id": id})
                    self.assertTrue(r["found"])
                    self.assertFalse(r["hiddenNow"])
                    self.assertEqual(r["tab"], tab)

    def test_go_to_section_switches_before_it_scrolls(self):
        r = run({"case": "goto", "id": "set-backups"})
        self.assertEqual(r["went"], ["setup"])
        self.assertEqual(r["tab"], "app")
        self.assertFalse(r["hiddenNow"])
        self.assertTrue(r["scrolled"])
        r = run({"case": "goto", "id": "add-section"})
        self.assertEqual(r["tab"], "lights")
        self.assertTrue(r["scrolled"])

    def test_the_setup_jumps_and_the_genre_link_switch_the_tab_too(self):
        branch = APP[APP.index('if (where.startsWith("setup:"))'):]
        branch = branch[:branch.index('if (where.startsWith("presets:"))')]
        self.assertEqual(branch.count("showSetupSection("), 2)           # (before the page opens, and when it is drawn)
        self.assertLess(branch.index("showSetupSection("), branch.index("scrollIntoView"))
        link = APP[APP.index('$("#show-ai-get")'):]
        link = link[:link.index("bindSetup();")]
        self.assertIn('showSetupSection("set-genre")', link)
        self.assertNotIn('$("#set-', APP)                                # (nothing looks a section up without its tab)

    def test_land_on_goes_through_unfold_to(self):
        land = APP[APP.index("function landOn("):APP.index("function jumpToEffect")]
        self.assertLess(land.index("unfoldTo(el)"), land.index("scrollIntoView"))

    def test_a_switch_does_not_draw_the_page_again(self):
        body = SETUP[SETUP.index("function showSetupTab("):SETUP.index("function showSetupSection(")]
        self.assertNotIn("renderSettings", body)
        self.assertNotIn("fill(", body)
        self.assertIn("paintSetupTabs(body)", body)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Accessibility(unittest.TestCase):
    def test_a_tab_list_of_tab_buttons_that_control_their_sections(self):
        r = run({"case": "sections"})
        self.assertEqual(r["list"], {"role": "tablist", "label": "Setup topics"})
        self.assertEqual([b["role"] for b in r["buttons"]], ["tab"] * 6)
        self.assertEqual({b["type"] for b in r["buttons"]}, {"button"})
        d = run({"case": "draw"})
        for b in d["tabs"]:
            self.assertEqual(b["controls"], " ".join(GROUPS[b["id"]]))
            self.assertEqual(b["elementId"], "set-tab-" + b["id"])

    def test_aria_controls_only_names_sections_that_are_drawn(self):
        r = run({"case": "draw", "sections": ["set-lights", "set-pc", "set-games", "set-app"]})
        self.assertEqual({b["id"]: b["controls"] for b in r["tabs"]}, {"lights": "set-lights set-pc", "games": "set-games", "app": "set-app"})

    def test_the_sections_are_panels_labelled_by_their_tab(self):
        r = run({"case": "sections"})
        for id, role, label in r["roles"]:
            own = next(t for t, ids in GROUPS.items() if id in ids)
            self.assertEqual((role, label), ("tabpanel", "set-tab-" + own), id)

    def test_selected_and_roving_tabindex_follow_the_chosen_tab(self):
        for tab in GROUPS:
            r = run({"case": "click", "tab": tab})
            with self.subTest(tab):
                self.assertEqual([(t["id"], t["selected"], t["index"]) for t in r["tabs"]],
                                 [(t, "true" if t == tab else "false", 0 if t == tab else -1) for t in GROUPS])

    def test_the_arrow_keys_home_and_end_move_and_select(self):
        steps = [{"key": "ArrowRight", "from": 0}, {"key": "ArrowLeft", "from": 0}, {"key": "End", "from": 2}, {"key": "Home", "from": 4},
                 {"key": "ArrowRight", "from": 5}, {"key": "ArrowDown", "from": 1}]
        r = run({"case": "keys", "steps": steps})
        self.assertEqual([(s["tab"], s["selected"], s["focused"]) for s in r[:5]],
                         [("games", ["games"], ["games"]), ("app", ["app"], ["app"]), ("app", ["app"], ["app"]),
                          ("lights", ["lights"], ["lights"]), ("lights", ["lights"], ["lights"])])
        self.assertEqual([s["prevented"] for s in r], [True] * 5 + [False])   # (other keys are left alone)
        self.assertEqual(r[5]["tab"], "lights")

    def test_a_key_with_ctrl_or_alt_is_left_alone(self):
        r = run({"case": "keys", "steps": [{"key": "ArrowRight", "from": 0, "mods": {"ctrlKey": True}}]})
        self.assertEqual((r[0]["prevented"], r[0]["tab"]), (False, "lights"))

    def test_a_click_or_a_key_scrolls_to_the_top_of_the_tab(self):
        self.assertEqual(run({"case": "click", "tab": "games", "scroll": 900})["top"], 0)
        r = run({"case": "keys", "scroll": 900, "steps": [{"key": "ArrowRight", "from": 0}]})
        self.assertEqual(r[0]["top"], 0)

    def test_a_jump_to_a_row_does_not_scroll_to_the_top(self):
        r = run({"case": "unfold", "scroll": 900})
        self.assertEqual(r["top"], 900)

    def test_the_tabs_have_a_focus_ring_inside_the_bar(self):
        self.assertRegex(CSS, r"\.set-tabs button:focus-visible\s*\{[^}]*outline-offset: -2px")
        self.assertRegex(CSS, r"(?m)^:focus-visible\s*\{\s*outline:\s*2px solid")


class Look(unittest.TestCase):
    def test_it_is_the_tabs_row_of_the_color_panel_sticky_and_scrolling_sideways(self):
        self.assertRegex(CSS, r"\.set-tabbar\s*\{[^}]*position: sticky[^}]*background: var\(--bg\)")
        self.assertRegex(CSS, r"\.set-tabs\s*\{[^}]*overflow-x: auto")
        self.assertRegex(CSS, r"\.set-tabs button\s*\{[^}]*white-space: nowrap")
        self.assertIn('class: "tabs set-tabs"', SETUP)                    # (the .tabs look of the color panel)
        self.assertRegex(CSS, r"\.set-section\[hidden\]\s*\{\s*display: none")

    def test_the_old_index_is_gone(self):
        for name in ("IntersectionObserver", "indexWatch", "indexNow", "markIndex", "buildIndex", "sectionTitle"):
            self.assertNotIn(name, SETUP)
        self.assertNotIn("set-index", CSS)

    def test_the_layout_and_window_checks_walk_every_tab(self):
        from tools import layout_check as lc
        ids = [t for t in re.findall(r'id: "([a-z]+)", title:', SETUP)]
        self.assertEqual(list(lc.SETUP_TAB_IDS), ids)
        views = [v for v in lc.LAYOUT_VIEWS if v.startswith("setup")]
        self.assertEqual(len(views), 6)
        for tab in ids:
            self.assertIn(f"showSetupTab('{tab}')", lc.LAYOUT_VIEWS[f"setup: {tab}"])
        self.assertIn("showSetupTab", APP + SETUP)


if __name__ == "__main__":
    unittest.main()
