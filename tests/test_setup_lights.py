"""Setup -> Lights: every light is one line that opens (its name and a word for what it is, its place and Find), and
everything about that one light is behind it. The code is cut out of glowstage/ui/setup.js and run with Node over a small
stand-in for the page (tests/setup_lights_runner.js)."""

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
        self.assertEqual(sum(r["nameBoxes"] for r in self.r), 0)    # (renaming is behind the line)
        self.assertIn(".dev-name { min-width: 0; font-weight: 600; overflow-wrap: anywhere; }", STYLE)

    def test_the_line_says_what_it_is_and_only_what_is_out_of_the_ordinary(self):
        self.assertEqual(self.r[4]["sub"], "OpenRGB")
        self.assertEqual(self.r[0]["sub"], "WLED · Left alone")
        self.assertEqual(self.r[0]["title"], "WLED · Left alone · Address 192.168.1.50")
        self.assertIn("Hidden", self.r[1]["sub"])

    def test_model_leds_channels_and_address_are_not_on_the_line(self):
        for r in self.r:
            for word in ("192.168", "LEDs", "channel", "Strip"):
                self.assertNotIn(word, r["sub"])

    def test_every_light_is_one_closed_line_that_opens_and_holds_no_controls(self):
        for r, d in zip(self.r, DEVICES):
            with self.subTest(d["name"]):
                self.assertEqual((r["fold"], r["open"], r["inLine"]), ("light:" + d["id"], False, 0))

    def test_beside_the_line_are_its_place_and_find(self):
        for r, d in zip(self.r, DEVICES):
            with self.subTest(d["name"]):
                want = (["Pair"] if d["paired"] is False else []) + ["Find"]
                self.assertEqual([b[0] for b in r["side"]], want)
                self.assertEqual(r["side"][-1][1], f"Find {d['name']}: flash it for a few seconds")
                self.assertIn(r["tape"], ("In front of you", "In your PC"))
        self.assertEqual(self.r[4]["tape"], "In your PC")

    def test_a_light_that_needs_pairing_keeps_pair_on_the_row_and_says_why(self):
        self.assertEqual(self.r[2]["side"][0][1], "Pair Lamp")
        self.assertIn("has-pair", self.r[2]["cls"])                   # (the line leaves room for the button)
        self.assertEqual((self.r[2]["sub"], self.r[2]["why"]), ("Philips Hue", "Not paired"))
        self.assertIn("is-warn", self.r[2]["dot"])

    def test_an_offline_light_says_why_on_a_line_of_its_own(self):
        self.assertEqual(self.r[3]["why"], "Not answering")
        self.assertEqual([r["why"] for r in (self.r[0], self.r[4], self.r[5])], ["", "", ""])

    def test_an_open_line_holds_everything_about_that_light_in_order(self):
        parts = self.r[0]["parts"]                                   # (the WLED strip: a place, the two switches, its segments)
        self.assertEqual([p["cls"] for p in parts],
                         ["light-actions", "light-place", "toggle-row", "toggle-row", "light-part", "hint light-details", "light-forget"])
        self.assertEqual(parts[0]["labels"], ["Rename Desk strip", "Balance Desk strip: its white and its brightness at full",
                                              "Color & effects of Desk strip"])
        self.assertEqual(parts[1]["labels"], ["Desk strip: Left", "Desk strip: Middle", "Desk strip: Right", "Desk strip: Back wall"])
        self.assertEqual(parts[2]["labels"], ["Leave this light alone, Desk strip"])
        self.assertIn("All lights, groups, presets and everything automatic skip it.", parts[2]["text"])
        self.assertEqual(parts[3]["labels"], ["Hide Desk strip"])
        self.assertIn("Home, the stage, your phone and the tray", parts[3]["text"])
        self.assertEqual(parts[4]["labels"], ["Use the segments of Desk strip as separate lights"])
        self.assertEqual(parts[6]["labels"], ["Forget Desk strip"])
        self.assertEqual(self.r[0]["details"], "WLED · Strip · 60 LEDs · Address 192.168.1.50")

    def test_the_balance_hint_shows_only_when_there_is_one(self):
        self.assertIn("Balanced: warmer, 70% at full", [p["text"] for p in self.r[4]["parts"]])
        self.assertFalse(any("Balanced" in p["text"] for p in self.r[0]["parts"]))

    def test_a_light_from_openrgb_cannot_be_forgotten_and_one_channel_needs_no_fold(self):
        self.assertNotIn("light-forget", [p["cls"] for p in self.r[4]["parts"]])
        self.assertEqual(self.r[4]["folds"], [])
        self.assertIn("LEDs per channel", " ".join(p["text"] for p in self.r[4]["parts"]))
        self.assertEqual(self.r[4]["details"], "PC · OpenRGB · Cooler · 135 LEDs · 1 channel, 1 in use")

    def test_a_hidden_light_waits_off_the_stage_without_moving_anything(self):
        parts = self.r[1]["parts"]
        self.assertEqual([p["cls"] for p in parts][:2], ["light-actions", "light-place"])
        self.assertEqual([p["cls"] for p in parts], [p["cls"] for p in row_of("wled:long", hidden=False)["parts"]])


def row_of(dev_id, settings=None, **change):
    devices = [{**d, **change} if d["id"] == dev_id else d for d in DEVICES]
    name = change.get("name") or next(d["name"] for d in devices if d["id"] == dev_id)
    return next(r for r in run({"case": "rows"}, devices=devices, settings=settings or {})["rows"] if r["name"] == name)


def press(dev_id, label, value=None, devices=DEVICES, **extra):
    case = {"case": "press", "id": dev_id, "label": label, **extra}
    if value is not None:
        case["value"] = value
    return run(case, devices=devices)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class WhatItIs(unittest.TestCase):
    def test_the_thing_when_glowstage_knows_it_else_the_brand(self):
        cases = [({"deviceType": "COOLER"}, "Cooler"), ({"deviceType": "MOUSEMAT"}, "Mouse mat"), ({"deviceType": "GPU"}, "Graphics card"),
                 ({"kind": "asrock_gpu"}, "Graphics card"), ({"kind": "qmk"}, "Keyboard"), ({"deviceType": "UNKNOWN"}, "OpenRGB"),
                 ({"deviceType": "MOTHERBOARD", "label": "Motherboard · 8 LEDs"}, "Motherboard"),
                 ({"deviceType": "MOTHERBOARD", "label": "ARGB 1 · 24 LEDs"}, "Motherboard header"),
                 ({"kind": "nanoleaf", "label": "Nanoleaf Shapes · 9 panels"}, "Nanoleaf Shapes"),
                 ({"kind": "hue", "label": "Hue color lamp"}, "Philips Hue")]
        for change, word in cases:
            with self.subTest(word=word, **change):
                self.assertEqual(row_of("openrgb:cooler", name="Pump", **change)["sub"], word)

    def test_a_light_called_what_it_is_does_not_say_it_twice(self):
        self.assertEqual(row_of("openrgb:cooler", deviceType="COOLER")["sub"], "")

    def test_the_details_say_the_leds_once_and_the_firmware_but_the_brand_not_twice(self):
        r = row_of("wled:desk", label="WLED 0.15.3", pixels=60)
        self.assertEqual(r["sub"], "WLED")
        self.assertEqual(r["details"], "WLED · 60 LEDs · Address 192.168.1.50 · Firmware 0.15.3")
        self.assertEqual(row_of("wled:desk", label="WLED strip 9")["details"], "WLED · strip 9 · Address 192.168.1.50")
        self.assertEqual(row_of("wled:desk", pixels=60)["details"].count("LEDs"), 1)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class WhatARowSays(unittest.TestCase):
    def test_touch_actions_that_are_on_show_without_opening_anything(self):
        r = row_of("nano:1", touch={"on": True, "actions": {"tap": "none"}})
        self.assertEqual(r["sub"], "WLED · Touch actions on")
        self.assertEqual(r["folds"], [["touch:nano:1", False, "Taps and swipes"]])     # (six choices: folded)
        self.assertEqual(row_of("nano:1")["folds"], [])

    def test_switching_touch_actions_on_shows_their_choices(self):
        r = press("nano:1", "Touch actions on Panels", True)
        self.assertIn("touch:nano:1", r["unfolded"])
        self.assertEqual(r["calls"][0][:4], ["callRaw", "set_nanoleaf_touch", "nano:1", True])

    def test_a_fan_on_a_channel_set_to_nothing_shows_without_opening_anything(self):
        zone = {"name": "Channel 1", "index": 0, "resizable": True, "min": 0, "max": 60, "leds": 0, "detected": 30}
        self.assertEqual(row_of("openrgb:cooler", zones=[zone])["why"], "A fan is found on Channel 1, which is set to 0 LEDs")
        self.assertEqual(row_of("openrgb:cooler", zones=[{**zone, "detected": -1}])["why"], "No LEDs are set on its channels")

    def test_many_channels_are_a_fold_that_is_open_when_one_needs_you(self):
        zones = [{"name": f"Channel {i}", "index": i, "resizable": True, "min": 0, "max": 60, "leds": 8, "detected": -1} for i in range(1, 7)]
        r = row_of("openrgb:cooler", zones=zones)
        self.assertEqual(r["folds"], [["zones:openrgb:cooler", False, "LEDs per channel · 6 channels, 6 in use"]])
        zones[0] = {**zones[0], "leds": 0, "detected": 8}
        self.assertTrue(row_of("openrgb:cooler", zones=zones)["folds"][0][1])

    def test_a_light_that_keeps_dropping_off_says_so_comes_first_and_keeps_its_advice(self):
        drops = {"count": 7, "last": 1, "today": True, "until": 9_999_999_999}
        devices = [DEVICES[0], {**DEVICES[5], "drops": drops}]
        out = run({"case": "rows"}, devices=devices)["rows"]
        self.assertEqual(out[0]["name"], "Panels")
        self.assertEqual(out[0]["why"], "Dropped 7 times today, last at 14:20")
        self.assertIn("is-warn", out[0]["dot"])
        self.assertIn("has-advice", out[0]["cls"])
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
class WhatItsControlsDo(unittest.TestCase):
    @staticmethod
    def calls(r):
        return [[c[0]] + [a["id"] if isinstance(a, dict) else a for a in c[1:]] for c in r["calls"]]

    def test_each_button_and_switch_does_its_thing(self):
        cases = [
            ("Rename Desk strip", None, [["openRenameDialog", "wled:desk"]]),
            ("Balance Desk strip: its white and its brightness at full", None, [["openBalanceDialog", "wled:desk"]]),
            ("Color & effects of Desk strip", None, [["go", "home"], ["selectStrip", "wled:desk"]]),
            ("Leave this light alone, Desk strip", True, [["toggleLock", "wled:desk"]]),
            ("Hide Desk strip", True, [["call", "set_hidden", "wled:desk", True]]),
            ("Use the segments of Desk strip as separate lights", True, [["callRaw", "set_wled_segments", "wled:desk", True]]),
            ("Forget Desk strip", None, [["call", "forget", "wled:desk"]]),
        ]
        for label, value, want in cases:
            with self.subTest(label):
                self.assertEqual(self.calls(press("wled:desk", label, value)), want)

    def test_where_it_is_marks_the_place_and_writes_the_one_you_pick(self):
        self.assertEqual(row_of("wled:desk")["pressed"], ["Middle"])       # (no place on the stage yet: it spans the front)
        r = press("wled:desk", "Desk strip: Back wall")
        self.assertEqual(r["calls"], [["setStage", "wled:desk", [0, 1, "back"]]])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Folded(unittest.TestCase):
    def test_a_line_stays_open_and_a_jump_to_it_or_into_it_opens_it(self):
        for dev_id, find in (("nano:1", "nanoleaf_touch"), ("wled:desk", "wled_segments"), ("hue:1", "")):
            with self.subTest(dev_id):
                r = run({"case": "open", "id": dev_id, "find": find})
                self.assertFalse(r["before"])
                self.assertTrue(r["kept"] and r["redrawn"])
                self.assertTrue(r["landed"] and r["jumped"])
                self.assertTrue(r["stayed"])            # (Pair is on the line: the line stays shut)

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
    """The small menu that a group's and a bridge's More button open."""

    def test_it_says_it_is_a_menu_runs_the_item_and_gives_the_focus_back(self):
        r = run({"case": "menu"})
        self.assertEqual((r["haspopup"], r["label"], r["expanded"]), ("menu", "More for Desk", "true"))
        self.assertEqual(r["menu"], [{"label": "More for Desk"}])
        self.assertTrue(r["focusOnFirst"] and r["closed"] and r["focus"])
        self.assertEqual(r["calls"], [["up"]])
        self.assertEqual(r["open"], 1)                                   # (only one menu is open at a time)

    def test_the_keyboard_opens_moves_and_closes_it(self):
        r = run({"case": "keys"})
        for what in ("opened", "first", "second", "wrapsToLast", "home", "closed", "focusBack", "escStopped", "reopened", "outsideCloses",
                     "insideStays", "toggles"):
            self.assertTrue(r[what], what)
        self.assertEqual(r["expandedAfter"], "false")
        self.assertEqual((r["windowListeners"], r["docListeners"]), (0, 0))      # (nothing is left listening once it is closed)


class Source(unittest.TestCase):
    def test_the_rename_window_saves_through_the_same_call_as_the_box_did(self):
        body = SETUP[SETUP.index("function openRenameDialog"):]
        self.assertIn('callRaw("rename", d.id, input.value)', body)

    def test_the_more_button_of_a_light_is_gone_and_the_lock_goes_through_toggle_lock(self):
        for gone in ("function lockButton", "function lightActions", "function rowFold", "moreButton(d.name"):
            self.assertNotIn(gone, SETUP)
        self.assertIn("() => toggleLock(d.id)", SETUP)

    def test_a_redraw_leaves_the_page_where_it_was(self):
        # (the tab bar is put back after the sections: without this the page crept down at every switch in an open line)
        body = SETUP[SETUP.index("function renderSettings"):SETUP.index("function isTextLike")]
        self.assertLess(body.index("buildSetupTabs(body);"), body.index("page.scrollTop = pageTop;"))
        self.assertLess(body.index("const page = $(\".main\"), pageTop"), body.index("fill(body,"))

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
        self.assertIn(".light-words { flex: 1; min-width: 0; display: flex; flex-wrap: wrap;", STYLE)

    def test_groups_use_the_same_row(self):
        body = SETUP[SETUP.index("function groupsPart"):SETUP.index("function confirmDeleteGroup")]
        for need in ('class: "dev-head"', 'class: "dev-side"', "moreButton(g.name", '"Edit"', '"Move up"', '"Move down"', '"Delete…"'):
            self.assertIn(need, body)


if __name__ == "__main__":
    unittest.main()
