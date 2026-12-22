"""Setup -> Lights: every light is one compact row (its name and a muted line, its place, Find and More), and the rest of what
it can do is in its More menu. The code is cut out of glowstage/ui/setup.js and run with Node over a small stand-in for the
page (tests/setup_lights_runner.js)."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_lights_runner.js"
SETUP = (ROOT / "glowstage" / "ui" / "setup.js").read_text(encoding="utf-8")
STYLE = (ROOT / "glowstage" / "ui" / "style.css").read_text(encoding="utf-8")

LONG = "Desk strip with a name that is much too long to fit on one line of a narrow window, behind the monitor"
DEVICES = [
    {"id": "wled:desk", "name": "Desk strip", "kind": "wled", "online": True, "paired": True, "hidden": False, "label": "Strip · 60 LEDs",
     "host": "192.168.1.50", "controller": "wled:desk", "segments": False, "zones": [], "state": {"on": False}},
    {"id": "wled:long", "name": LONG, "kind": "wled", "online": True, "paired": True, "hidden": True, "label": "Strip · 30 LEDs",
     "controller": "wled:long", "zones": [], "state": {"on": False}},
    {"id": "hue:1", "name": "Lamp", "kind": "hue", "online": False, "paired": False, "hidden": False, "zones": [], "state": {"on": False}},
    {"id": "wled:gone", "name": "Shelf", "kind": "wled", "online": False, "paired": True, "hidden": False, "error": "Not answering",
     "controller": "wled:gone", "zones": [], "state": {"on": False}},
    {"id": "openrgb:cooler", "name": "Cooler", "kind": "openrgb", "online": True, "paired": True, "hidden": False, "group": "pc",
     "label": "Cooler · 135 LEDs", "balance": {"warmth": 10, "max": 70},
     "zones": [{"name": "Channel 1", "index": 0, "resizable": True, "min": 0, "max": 60, "leds": 30, "detected": 30}], "state": {"on": False}},
    {"id": "nano:1", "name": "Panels", "kind": "wled", "online": True, "paired": True, "hidden": False, "label": "Panels",
     "touch": {"on": False, "actions": {}}, "zones": [], "state": {"on": False}},
]


def run(case, **extra):
    case = {"devices": DEVICES, **case, **extra}
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Rows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rows = run({"case": "rows", "locked": ["wled:desk"]})["rows"]
        cls.listed = [r["name"] for r in rows]
        cls.r = [next(r for r in rows if r["name"] == d["name"]) for d in DEVICES]   # (back in the fixture's order: the page lists lights that need you first)

    def test_lights_that_need_you_are_listed_first(self):
        self.assertEqual(self.listed[:2], ["Lamp", "Shelf"])

    def test_one_row_per_light(self):
        self.assertEqual([r["name"] for r in self.r], [d["name"] for d in DEVICES])

    def test_the_name_is_text_in_full_not_a_box_that_cuts_it(self):
        self.assertEqual(self.r[1]["name"], LONG)
        self.assertEqual(sum(r["nameBoxes"] for r in self.r), 0)    # (renaming is in the More menu)
        self.assertIn(".dev-name { min-width: 0; font-weight: 600; overflow-wrap: anywhere; }", STYLE)

    def test_the_muted_line_has_the_brand_and_what_matters(self):
        self.assertEqual(self.r[4]["sub"], "PC · OpenRGB · Cooler · 135 LEDs · 1 channel, 1 in use")
        self.assertEqual(self.r[0]["sub"], "WLED · Left alone · Strip · 60 LEDs")
        self.assertEqual(self.r[0]["title"], "WLED · Left alone · Strip · 60 LEDs · Address 192.168.1.50")

    def test_what_a_light_is_set_to_stays_on_that_line(self):
        self.assertIn("Left alone", self.r[0]["sub"])                # (before the model: the end is what gets cut off)
        self.assertIn("Hidden", self.r[1]["sub"])

    def test_the_address_and_the_version_are_not_on_the_line(self):
        for r in self.r:
            self.assertNotIn("192.168", r["sub"])

    def test_a_row_has_its_place_find_and_more(self):
        opens = {"wled:desk": ["Segments"], "openrgb:cooler": ["LEDs"], "nano:1": ["Touch"], "wled:gone": ["Segments"], "wled:long": ["Segments"]}
        for r, d in zip(self.r, DEVICES):
            if d["paired"] is False:
                continue
            with self.subTest(d["name"]):
                extra = opens.get(d["id"], [])
                self.assertEqual([b[0] for b in r["side"]], extra + ["Find", "More"])
                self.assertEqual(r["side"][-2][1], f"Find {d['name']}: flash it for a few seconds")
                self.assertEqual(r["side"][-1][1], f"More for {d['name']}")
                self.assertIn(r["tape"], ("In front of you", "In your PC"))
        self.assertEqual(self.r[4]["tape"], "In your PC")

    def test_a_light_that_needs_pairing_keeps_pair_on_the_row_and_says_why(self):
        self.assertEqual([b[0] for b in self.r[2]["side"]], ["Pair", "Find", "More"])
        self.assertEqual(self.r[2]["side"][0][1], "Pair Lamp")
        self.assertEqual((self.r[2]["sub"], self.r[2]["why"]), ("Philips Hue", "Not paired"))
        self.assertIn("is-warn", self.r[2]["dot"])

    def test_an_offline_light_says_why_on_a_line_of_its_own(self):
        self.assertEqual(self.r[3]["why"], "Not answering")
        self.assertEqual([r["why"] for r in (self.r[0], self.r[4], self.r[5])], ["", "", ""])

    def test_what_opens_is_a_button_on_the_row_that_says_which_light(self):
        self.assertEqual(self.r[4]["opens"], [["LEDs", "LEDs per channel of Cooler", "false", "btn btn-quiet light-open"]])
        self.assertEqual(self.r[0]["opens"], [["Segments", "Segments of Desk strip", "false", "btn btn-quiet light-open"]])
        self.assertEqual(self.r[5]["opens"], [["Touch", "Touch actions of Panels (beta)", "false", "btn btn-quiet light-open"]])
        self.assertEqual(self.r[2]["opens"], [])
        self.assertIn('.fold.light-fold > summary, .fold.light-fold:not([open]) { display: none; }', STYLE)   # (closed, they take no line)


def row_of(dev_id, settings=None, **change):
    devices = [{**d, **change} if d["id"] == dev_id else d for d in DEVICES]
    name = next(d["name"] for d in devices if d["id"] == dev_id)
    return next(r for r in run({"case": "rows"}, devices=devices, settings=settings or {})["rows"] if r["name"] == name)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class WhatARowSays(unittest.TestCase):
    def test_touch_actions_that_are_on_show_without_opening_anything(self):
        r = row_of("nano:1", touch={"on": True, "actions": {"tap": "none"}})
        self.assertEqual(r["sub"], "WLED · Touch actions on · Panels")
        self.assertEqual(r["opens"], [["Touch on", "Touch on: touch actions of Panels (beta)", "false", "btn btn-quiet light-open is-on"]])

    def test_a_fan_on_a_channel_set_to_nothing_shows_without_opening_anything(self):
        zone = {"name": "Channel 1", "index": 0, "resizable": True, "min": 0, "max": 60, "leds": 0, "detected": 30}
        r = row_of("openrgb:cooler", zones=[zone])
        self.assertEqual(r["why"], "A fan is found on Channel 1, which is set to 0 LEDs")
        self.assertEqual(r["opens"][0][:2], ["Set LEDs", "Set LEDs per channel of Cooler"])
        self.assertIn("is-warn", r["opens"][0][3])
        r = row_of("openrgb:cooler", zones=[{**zone, "detected": -1}])
        self.assertEqual(r["why"], "No LEDs are set on its channels")

    def test_the_brand_is_not_said_twice_and_the_firmware_is_under_more(self):
        r = row_of("wled:desk", label="WLED 0.15.3")
        self.assertEqual(r["sub"], "WLED")
        self.assertEqual(r["title"], "WLED · Address 192.168.1.50 · Firmware 0.15.3")
        self.assertEqual(row_of("wled:desk", label="WLED strip 9")["sub"], "WLED · strip 9")
        m = run({"case": "menu", "id": "wled:desk"}, devices=[{**DEVICES[0], "label": "WLED 0.15.3"}])
        self.assertEqual(m["note"], ["Address 192.168.1.50 · Firmware 0.15.3"])
        self.assertEqual(m["items"][0][0], "Rename…")                 # (the words above are not an item)
        self.assertEqual(run({"case": "menu", "id": "openrgb:cooler"})["note"], [])

    def test_a_light_that_keeps_dropping_off_says_so_comes_first_and_keeps_its_advice(self):
        drops = {"count": 7, "last": 1, "today": True, "until": 9_999_999_999}
        devices = [DEVICES[0], {**DEVICES[5], "drops": drops}]
        out = run({"case": "rows"}, devices=devices)["rows"]
        self.assertEqual(out[0]["name"], "Panels")
        self.assertEqual(out[0]["why"], "Dropped 7 times today, last at 14:20")
        self.assertIn("is-warn", out[0]["dot"])
        r = run({"case": "what", "id": "nano:1"}, devices=devices)
        self.assertEqual(r["label"], "What to do about Panels dropping off")
        self.assertEqual(r["calls"], [["openDropAdvice", "nano:1"]])

    def test_no_text_is_a_broken_value(self):
        drops = {"count": 3, "last": 1, "today": False, "until": 9_999_999_999}
        devices = DEVICES + [{"id": "x:1", "name": "Bare", "kind": "lifx", "online": True, "paired": True, "drops": drops, "zones": [], "state": {"on": True}}]
        for settings in ({}, {"glide": "slow", "white_leds": False}):
            out = run({"case": "rows"}, devices=devices, settings=settings)
            for bad in ("[object", "undefined", "NaN"):
                self.assertNotIn(bad, out["text"] + out["names"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Folded(unittest.TestCase):
    def test_the_button_opens_the_block_it_stays_open_and_a_search_jump_opens_it(self):
        for dev_id, find in (("nano:1", "nanoleaf_touch"), ("wled:desk", "wled_segments")):
            with self.subTest(dev_id):
                r = run({"case": "open", "id": dev_id, "find": find})
                self.assertEqual(r["before"], [False, "false"])
                self.assertEqual(r["clicked"], [True, "true"])
                self.assertTrue(r["kept"] and r["redrawn"])
                self.assertEqual(r["closed"], [False, "false"])
                self.assertTrue(r["landed"] and r["focused"])
                self.assertEqual(r["jumped"], [True, "true"])

    def test_the_settings_at_their_default_are_behind_one_line(self):
        r = run({"case": "settings"})
        self.assertEqual(r["shown"], [])
        self.assertEqual(r["summary"], "More: how lights change, white LEDs, how it works")
        self.assertEqual(r["folded"], ["When a light changes to a new color or preset", "Use the white LEDs of lights that have them"])
        self.assertEqual(r["how"][-1], "How it works")

    def test_a_setting_you_changed_stays_in_view(self):
        r = run({"case": "settings"}, settings={"glide": "slow"})
        self.assertEqual(r["shown"], ["When a light changes to a new color or preset"])
        self.assertEqual(r["summary"], "More: white LEDs, how it works")
        r = run({"case": "settings"}, settings={"white_leds": False, "glide": "instant"})
        self.assertEqual(len(r["shown"]), 2)
        self.assertEqual(r["summary"], "More: how it works")

    def test_the_settings_are_there_with_no_lights_too(self):
        r = run({"case": "settings"}, devices=[])
        self.assertIn("No lights found yet.", r["text"])
        self.assertIn("More: how lights change", r["summary"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Menu(unittest.TestCase):
    def test_the_menu_lists_what_the_row_no_longer_has_and_says_it_is_a_menu(self):
        r = run({"case": "menu", "id": "wled:desk", "locked": []})
        self.assertEqual(r["haspopup"], "menu")
        self.assertEqual(r["label"], "More for Desk strip")
        self.assertEqual(r["expanded"], "true")
        self.assertEqual(r["menu"], [{"label": "More for Desk strip"}])
        self.assertEqual([i[0] for i in r["items"]], ["Rename…", "Balance…", "Leave alone", "Hide", "Forget"])
        self.assertTrue(all(i[2] == "menuitem" for i in r["items"]))
        self.assertEqual([i[1] for i in r["items"]][1:], [
            "Balance Desk strip: its white and its brightness at full", "Leave this light alone, Desk strip", "Hide Desk strip", "Forget Desk strip"])
        self.assertTrue(r["focusOnFirst"])
        self.assertEqual(r["sideAfter"], ["Segments", "Find", "More"])# (the menu is not part of the row)

    def test_the_menu_follows_the_state_of_the_light(self):
        r = run({"case": "menu", "id": "wled:long", "locked": ["wled:long"]})
        names = [i[0] for i in r["items"]]
        self.assertIn("Stop leaving alone", names)
        self.assertIn("Show again", names)
        self.assertNotIn("Hide", names)
        self.assertIn(["Show again", "Show " + LONG + " again", "menuitem", False], r["items"])

    def test_a_light_from_a_bridge_cannot_be_forgotten_here(self):
        r = run({"case": "menu", "id": "openrgb:cooler"})
        self.assertNotIn("Forget", [i[0] for i in r["items"]])
        self.assertTrue(any("Balanced: warmer, 70% at full" in i[0] for i in r["items"]))

    def test_the_keyboard_opens_moves_and_closes_it(self):
        r = run({"case": "keys", "id": "wled:desk"})
        for what in ("opened", "first", "second", "wrapsToLast", "home", "closed", "focusBack", "escStopped", "reopened", "outsideCloses",
                     "insideStays", "toggles"):
            self.assertTrue(r[what], what)
        self.assertEqual(r["expandedAfter"], "false")
        self.assertEqual((r["windowListeners"], r["docListeners"]), (0, 0))      # (nothing is left listening once it is closed)

    def test_only_one_menu_is_open_at_a_time(self):
        self.assertEqual(run({"case": "twoMenus", "id": "wled:desk", "other": "wled:long"})["open"], 1)

    def test_each_item_does_what_its_button_did(self):
        want = {
            "Rename": [["openRenameDialog", "wled:desk"]], "Balance": [["openBalanceDialog", "wled:desk"]],
            "Leave alone": [["toggleLock", "wled:desk"]], "Hide": [["call", "set_hidden", "wled:desk", True]],
            "Forget": [["call", "forget", "wled:desk"]],
        }
        for item, calls in want.items():
            with self.subTest(item):
                r = run({"case": "pick", "id": "wled:desk", "item": item})
                self.assertEqual([c[:1] + [c[1]["id"] if isinstance(c[1], dict) else c[1]] + c[2:] for c in r["calls"]], calls)
                self.assertTrue(r["closed"])
                self.assertTrue(r["focus"])                          # (the focus is back on More before the action runs)


class Source(unittest.TestCase):
    def test_the_rename_window_saves_through_the_same_call_as_the_box_did(self):
        body = SETUP[SETUP.index("function openRenameDialog"):]
        self.assertIn('callRaw("rename", d.id, input.value)', body)

    def test_the_old_lock_button_is_gone_and_the_lock_goes_through_toggle_lock(self):
        self.assertNotIn("function lockButton", SETUP)
        self.assertIn("run: () => toggleLock(d.id)", SETUP)

    def test_the_menu_is_over_the_page_in_the_colors_of_a_card(self):
        rule = re.search(r"\.pop-menu \{[^}]*\}", STYLE).group(0)
        for need in ("position: fixed", "z-index: 24", "var(--card)", "var(--shadow-pop)"):
            self.assertIn(need, rule)

    def test_the_menu_places_itself_on_the_zoomed_page(self):
        body = SETUP[SETUP.index("function openActionMenu"):SETUP.index("function moreButton")]
        self.assertIn("uiZoom()", body)
        self.assertIn("r.right / z", body)

    @unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
    def test_the_menu_never_hangs_over_the_side_bar(self):
        body = SETUP[SETUP.index("function openActionMenu"):SETUP.index("function moreButton")]
        lines = body[body.index("  const page = $("):body.index("  const below =")]
        js = ("const place = (r, w, vw, z, side) => { const $ = () => ({ getBoundingClientRect: () => ({ left: side }) });\n"
              + lines + "return left; };\nconsole.log(JSON.stringify([place({left: 264, right: 402}, 244, 1280, 1, 212), "
              "place({left: 1000, right: 1040}, 244, 1280, 1, 212), place({left: 396, right: 603}, 244, 853, 1.5, 318), "
              "place({left: 80, right: 200}, 244, 300, 1, 60)]))")
        out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", check=True).stdout)
        self.assertEqual(out[0], 264)            # (a button at the left: the menu starts where the button does)
        self.assertEqual(out[1], 1040 - 244)     # (one at the right: they end together)
        self.assertEqual(out[2], 396 / 1.5)      # (the same in a zoomed window)
        self.assertEqual(out[3], 300 - 244 - 8)  # (and never off the right of a narrow one)

    def test_the_row_wraps_instead_of_scrolling_sideways(self):
        self.assertIn(".dev-head { display: flex; flex-wrap: wrap;", STYLE)
        self.assertIn(".dev-side { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; margin-left: auto;", STYLE)
        self.assertIn(".dev-main { flex: 1 1 230px; min-width: 0;", STYLE)

    def test_groups_use_the_same_row(self):
        body = SETUP[SETUP.index("function groupsPart"):SETUP.index("function confirmDeleteGroup")]
        for need in ('class: "dev-head"', 'class: "dev-side"', "moreButton(g.name", '"Edit"', '"Move up"', '"Move down"', '"Delete…"'):
            self.assertIn(need, body)


if __name__ == "__main__":
    unittest.main()
