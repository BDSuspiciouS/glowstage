"""Setup -> Lights -> Connections: one section, one row per connection (name, status, one short line, its control on the right),
the long parts folded under the row, and the fold open from the start only when the connection needs the user."""
import copy
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_connections_runner.js"
TABS_RUNNER = Path(__file__).parent / "setup_tabs_runner.js"
SETUP = (ROOT / "glowstage" / "ui" / "setup.js").read_text(encoding="utf-8")
CSS = (ROOT / "glowstage" / "ui" / "style.css").read_text(encoding="utf-8")

DRIVERS = [
    {"kind": "wled", "title": "WLED", "fields": [{"key": "host", "label": "IP address", "placeholder": "192.168.1.50"}]},
    {"kind": "hue", "title": "Philips Hue", "fields": [{"key": "host", "label": "Bridge address"}], "pairing": "Press the link button."},
    {"kind": "dmx", "title": "DMX", "fields": []},
]
BASE = {
    "devices": [{"id": "openrgb:a", "kind": "openrgb", "online": True}, {"id": "openrgb:b", "kind": "openrgb", "online": True}],
    "drivers": DRIVERS,
    "hubs": [
        {"id": "hue:1", "kind": "hue", "name": "Hue bridge", "host": "192.168.1.41", "online": True, "paired": True, "lights": 3},
        {"id": "dmx:0", "kind": "dmx", "name": "Art-Net universe 0", "host": "", "online": True, "paired": True, "lights": 2},
    ],
    "openrgb": {"status": "connected", "message": "Connected · 2 devices", "path": "C:\\Glowstage\\OpenRGB.exe", "pawnio": True,
                "autoLaunch": True, "install": {"state": "idle", "progress": 0, "message": "", "version": "1.1"},
                "port": 6743, "portNote": "Windows keeps port 6742 for itself since it started, so OpenRGB uses port 6743 for now."},
    "razer": {"on": False, "types": ["keyboard"], "status": "off", "text": "", "lights": 0,
              "kinds": [{"id": "keyboard", "name": "Razer keyboard"}, {"id": "mouse", "name": "Razer mouse"}]},
    "steelseries": {"on": False, "types": ["keyboard"], "status": "off", "message": "",
                    "available": [{"id": "keyboard", "title": "SteelSeries keyboard"}, {"id": "mouse", "title": "SteelSeries mouse"}]},
    "settings": {},
}


def draw(change=None, **extra):
    data = copy.deepcopy(BASE)
    for key, value in (change or {}).items():
        if isinstance(value, dict) and isinstance(data.get(key), dict):
            data[key].update(value)
        else:
            data[key] = value
    case = {"data": data, **extra}
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def row(r, id):
    return next(x for x in r["rows"] if x["id"] == id)


HUE_UNPAIRED = {"id": "hue:1", "kind": "hue", "name": "Hue bridge", "host": "192.168.1.41", "paired": False, "online": False, "lights": 0}
ALL_ON = {"razer": {"on": True, "status": "connected", "text": "Connected", "lights": 1},
          "steelseries": {"on": True, "status": "connected", "message": "Connected"}}
NOT_INSTALLED = {"openrgb": {"path": "", "status": "offline", "message": "OpenRGB isn't installed yet."}}


def names(r, more=False):
    return [x["name"] for x in r["rows"] if x["more"] is more]


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class OneRowPerConnection(unittest.TestCase):
    def test_one_section_called_connections_with_a_row_each(self):
        r = draw(ALL_ON)
        self.assertEqual((r["tag"], r["section"], r["heading"]), ("section", "set-connections", "Connections"))
        self.assertEqual(r["nestedSections"], 0)
        self.assertEqual([x["id"] for x in r["rows"]], ["set-hubs", None, "set-pc", "set-razer", "set-steelseries"])
        self.assertEqual(names(r), ["Hue bridge", "Art-Net universe 0", "PC lighting (OpenRGB)", "Razer devices (beta)",
                                    "SteelSeries devices (beta)"])
        self.assertIsNone(r["more"])

    def test_every_row_has_a_name_a_status_and_a_control(self):
        for x in draw()["rows"]:
            with self.subTest(x["name"]):
                self.assertTrue(x["name"])
                self.assertTrue(x["status"])
                if x["id"] != "set-pc":                              # (a connected OpenRGB has no button on its line)
                    self.assertGreaterEqual(len(x["controls"]), 1)

    def test_the_statuses_say_what_is_going_on(self):
        r = draw()
        self.assertEqual(row(r, "set-hubs")["status"], "Connected · 3 lights")
        self.assertEqual(row(r, "set-pc")["status"], "Connected · 2 PC devices")
        self.assertEqual(row(r, "set-razer")["status"], "Off")
        self.assertEqual(row(r, "set-steelseries")["status"], "Off")
        self.assertIn("no PC devices found yet", row(draw({"devices": []}), "set-pc")["status"])
        self.assertEqual(row(draw(NOT_INSTALLED), "set-pc")["status"], "Not installed")
        self.assertEqual(row(draw({"hubs": [HUE_UNPAIRED]}), "set-hubs")["status"], "Not paired · Philips Hue · 192.168.1.41")
        self.assertEqual(row(draw({"hubs": [dict(HUE_UNPAIRED, paired=True, error="No answer")]}), "set-hubs")["status"],
                         "No answer · Philips Hue · 192.168.1.41")

    def test_the_main_controls_are_one_button_and_forget_is_in_the_menu(self):
        r = draw()
        self.assertEqual(r["rows"][0]["controls"], ["More for Hue bridge"])
        self.assertEqual(r["rows"][1]["controls"], ["Edit fixtures of Art-Net universe 0", "More for Art-Net universe 0"])
        self.assertEqual(row(r, "set-pc")["controls"], [])                        # (Stop OpenRGB is in the fold)
        self.assertEqual(row(r, "set-razer")["controls"], ["Light my Razer devices through Synapse"])
        self.assertEqual(row(r, "set-steelseries")["controls"], ["Light my SteelSeries devices through GG"])
        self.assertEqual(draw({"hubs": [HUE_UNPAIRED]})["rows"][0]["controls"], ["Pair Hue bridge", "More for Hue bridge"])

    def test_adding_a_light_is_a_line_on_the_lights_card_without_a_dot(self):
        add = draw()["add"]
        self.assertEqual((add["words"], add["controls"], add["dots"]), ("Missing a light?Add by address", ["Add by address"], 0))
        self.assertEqual((add["key"], add["open"]), ("conn:add", False))
        lights = SETUP[SETUP.index("function lightsSection()"):SETUP.index("function groupsPart")]
        self.assertLess(lights.index('rows.length ? rows'), lights.index("addSection(),"))     # (right under the last light)
        self.assertLess(lights.index("addSection(),"), lights.index("groupsPart()"))
        self.assertIn('"add-section": "set-lights"', SETUP)

    def test_openrgb_has_the_button_that_fits_its_state(self):
        self.assertEqual(row(draw({"openrgb": {"status": "offline"}}), "set-pc")["controls"], ["Start OpenRGB"])
        self.assertEqual(row(draw(NOT_INSTALLED), "set-pc")["controls"], ["Get OpenRGB 1.1"])
        failed = {"path": "", "status": "offline", "install": {"state": "failed", "message": "No network", "version": "1.1"}}
        self.assertEqual(row(draw({"openrgb": failed}), "set-pc")["controls"], ["Try again"])
        busy = {"path": "", "status": "offline", "install": {"state": "downloading", "progress": 0.4, "message": "Downloading", "version": "1.1"}}
        r = row(draw({"openrgb": busy}), "set-pc")
        self.assertEqual(r["controls"], [])                       # (nothing to press while it downloads: the bar is in the open fold)
        self.assertTrue(r["folds"][0]["open"])
        self.assertFalse(r["more"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class WhatNeedsYouComesFirst(unittest.TestCase):
    def test_the_order_is_what_needs_you_then_what_is_connected(self):
        r = draw({"hubs": [BASE["hubs"][0], dict(HUE_UNPAIRED, id="hue:2", name="Second bridge")],
                  "openrgb": {"status": "offline", "message": "OpenRGB isn't running."},
                  "razer": {"on": True, "status": "waiting", "text": "Razer Synapse isn't running"},
                  "steelseries": {"on": True, "status": "connected", "message": "Connected"}})
        self.assertEqual(names(r), ["Second bridge", "PC lighting (OpenRGB)", "Razer devices (beta)", "Hue bridge",
                                    "SteelSeries devices (beta)"])
        self.assertEqual(r["rows"][0]["id"], "set-hubs")

    def test_a_line_of_text_only_where_there_is_something_to_act_on(self):
        for x in draw(ALL_ON)["rows"]:
            with self.subTest(x["name"]):
                self.assertEqual(x["line"], "")
        down = draw({"hubs": [HUE_UNPAIRED], "openrgb": {"status": "offline", "message": "OpenRGB isn't running."}})
        self.assertEqual(row(down, "set-hubs")["line"], "")                      # (a bridge is one line)
        self.assertEqual(row(down, "set-pc")["line"], "OpenRGB isn't running.")

    def test_what_you_do_not_use_is_together_under_a_line_that_names_it(self):
        r = draw()
        self.assertEqual(r["more"], {"summary": "More to connect: Razer, SteelSeries", "open": False})
        self.assertEqual(names(r, more=True), ["Razer devices (beta)", "SteelSeries devices (beta)"])
        r = draw(NOT_INSTALLED)
        self.assertEqual(r["more"]["summary"], "More to connect: OpenRGB, Razer, SteelSeries")

    def test_that_fold_is_open_when_nothing_is_connected(self):
        r = draw({**NOT_INSTALLED, "hubs": []})
        self.assertTrue(r["more"]["open"])
        self.assertEqual(names(r), [])
        self.assertFalse(draw(NOT_INSTALLED)["more"]["open"])            # (the Hue bridge is connected)

    def test_a_row_stays_where_it_is_while_you_look_at_the_tab(self):
        on = {"razer": dict(BASE["razer"], on=True, status="connected", text="Connected", lights=1)}
        r = draw(then=on)
        self.assertTrue(row(r, "set-razer")["more"])
        self.assertEqual(r["more"]["summary"], "More to connect: Razer, SteelSeries")
        r = draw(then=on, leave=True)
        self.assertFalse(row(r, "set-razer")["more"])
        self.assertEqual(r["more"]["summary"], "More to connect: SteelSeries")

    def test_each_visit_to_setup_puts_them_in_order_again(self):
        app = (ROOT / "glowstage" / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("if (page !== S.page) S.connFirst = null;", app)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class JumpsOpenTheFoldAroundThem(unittest.TestCase):
    def test_every_part_can_be_jumped_to(self):
        for id in ("set-hubs", "add-section", "set-pc", "set-razer", "set-steelseries"):
            for change in (None, NOT_INSTALLED, ALL_ON):
                with self.subTest(id=id, change=change):
                    r = draw(change, jump=id)
                    self.assertTrue(r["jumped"])
                    self.assertEqual(r["hiddenBy"], [])

    def test_the_search_command_add_a_light_opens_the_form(self):
        app = (ROOT / "glowstage" / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id === "add-section" ? addByAddress() : goToSection(id)', app)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class ForgetAsksFirst(unittest.TestCase):
    def test_forget_is_in_the_menu_and_nothing_goes_before_you_say_so(self):
        r = draw(forget="Hue bridge")
        self.assertEqual(r["menu"], [{"text": "Forget…", "label": "Forget Hue bridge", "hint": "Philips Hue · 192.168.1.41"}])
        self.assertEqual((r["asked"]["calls"], r["asked"]["title"], r["asked"]["ok"]), (0, "Forget Hue bridge?", "Forget"))
        self.assertIn("its 3 lights", r["asked"]["text"])
        self.assertEqual(r["callsAfter"], [["forget", "hue:1"]])

    def test_dmx_says_its_fixtures_do_not_come_back_by_themselves(self):
        self.assertIn("add it and its fixtures again", draw(forget="Art-Net universe 0")["asked"]["text"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class LongPartsAreFolded(unittest.TestCase):
    def test_a_row_shows_only_a_few_words(self):
        for x in draw(ALL_ON)["rows"]:
            with self.subTest(x["name"]):
                self.assertLessEqual(x["visibleWords"], 16, x["name"])

    def test_a_row_has_one_fold_at_most(self):
        for x in draw(ALL_ON)["rows"]:
            with self.subTest(x["name"]):
                self.assertLessEqual(len(x["folds"]), 1)

    def test_openrgb_keeps_restart_automatic_start_and_the_path_behind_its_line(self):
        pc = row(draw(), "set-pc")
        self.assertIn("PC lighting (OpenRGB)", pc["folds"][0]["summary"])
        self.assertFalse(pc["folds"][0]["open"])
        self.assertEqual(pc["folds"][0]["controls"], 4)      # (Restart as administrator, Restart normally, Stop, start automatically)
        for text in ('"Restart as administrator"', '"Restart normally"', '"Stop OpenRGB"', '"Start OpenRGB automatically"', 'text: o.path'):
            self.assertIn(text, SETUP)

    def test_razer_and_steelseries_keep_their_ticks_behind_the_line_while_on(self):
        for id in ("set-razer", "set-steelseries"):
            with self.subTest(id):
                self.assertEqual(row(draw(), id)["folds"][0]["controls"], 0)
                self.assertGreaterEqual(row(draw(ALL_ON), id)["folds"][0]["controls"], 2)

    def test_the_form_to_add_a_light_is_in_a_fold_and_its_button_opens_it(self):
        r = draw(click={"text": "Add by address", "fold": "conn:add"})
        self.assertFalse(r["before"])
        self.assertTrue(r["after"])
        self.assertGreaterEqual(r["add"]["inForm"], 3)      # (brand, address, Add light)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class OpenOnlyWhenItNeedsYou(unittest.TestCase):
    @staticmethod
    def opened(r, id):
        return row(r, id)["folds"][0]["open"]

    def test_everything_fine_means_every_fold_is_closed(self):
        r = draw(ALL_ON)
        self.assertFalse(r["add"]["open"])
        for id in ("set-pc", "set-razer", "set-steelseries"):
            with self.subTest(id):
                self.assertFalse(self.opened(r, id))

    def test_openrgb_that_is_not_installed_or_not_running_has_its_fold_open(self):
        self.assertTrue(self.opened(draw(NOT_INSTALLED), "set-pc"))
        self.assertTrue(self.opened(draw({"openrgb": {"status": "offline", "message": "OpenRGB isn't running yet."}}), "set-pc"))

    def test_razer_and_steelseries_that_do_not_answer_have_the_ticks_open(self):
        r = draw({"razer": {"on": True, "status": "error", "text": "Synapse isn't running"}, "steelseries": {"on": True, "status": "error", "message": "GG isn't running"}})
        self.assertTrue(self.opened(r, "set-razer"))
        self.assertTrue(self.opened(r, "set-steelseries"))
        self.assertEqual(row(r, "set-razer")["status"], "Synapse isn't running")
        self.assertEqual(row(r, "set-steelseries")["status"], "GG isn't running")

    def test_a_fold_you_shut_stays_shut_through_a_redraw(self):
        self.assertFalse(self.opened(draw(NOT_INSTALLED, shut=["conn:pc"]), "set-pc"))

    def test_a_hub_that_must_be_paired_has_its_button_in_view(self):
        r = draw({"hubs": [HUE_UNPAIRED]})
        self.assertIn("Pair Hue bridge", r["rows"][0]["controls"])
        self.assertEqual(r["rows"][0]["folds"], [])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheIdsStayFindable(unittest.TestCase):
    def test_every_part_still_has_its_own_id_and_the_tabs_know_where_it_sits(self):
        for id in ("set-hubs", "add-section", "set-pc", "set-razer", "set-steelseries"):
            with self.subTest(id):
                self.assertIn(f'"{id}"', SETUP)
                out = subprocess.run(["node", str(TABS_RUNNER)], input=json.dumps({"case": "section", "id": id}), capture_output=True,
                                     text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
                r = json.loads(out)
                self.assertTrue(r["found"])
                self.assertEqual(r["tab"], "lights")
                self.assertFalse(r["hiddenNow"])

    def test_the_page_draws_the_connections_section_in_place_of_the_five(self):
        draw_line = next(l for l in SETUP.splitlines() if "fill(body, lightsSection()" in l)
        self.assertIn("lightsSection(), connectionsSection(), gamesSection()", draw_line)
        for old in ("hubsSection(), ", "addSection(), ", "openrgbSection(), "):
            self.assertNotIn(old, draw_line)

    def test_the_welcome_tour_still_draws_the_install_block_with_its_button(self):
        self.assertIn("installBlock(o),", SETUP)
        self.assertIn("function installBlock(o, button = true)", SETUP)

    def test_a_row_has_its_css(self):
        self.assertIn(".conn-row {", CSS)


if __name__ == "__main__":
    unittest.main()
