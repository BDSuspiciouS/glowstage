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


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class OneRowPerConnection(unittest.TestCase):
    def test_one_section_called_connections_with_the_parts_as_rows_in_it(self):
        r = draw()
        self.assertEqual((r["tag"], r["section"], r["heading"]), ("section", "set-connections", "Connections"))
        self.assertEqual(r["nestedSections"], 0)
        self.assertEqual(r["groups"], ["set-hubs"])
        # (a row for each hub, then the parts in the order they had)
        self.assertEqual([x["id"] for x in r["rows"]], [None, None, "add-section", "set-pc", "set-razer", "set-steelseries"])
        self.assertEqual([x["name"] for x in r["rows"]],
                         ["Hue bridge", "Art-Net universe 0", "Add a light", "PC lighting (OpenRGB)", "Razer devices (beta)", "SteelSeries devices (beta)"])

    def test_every_row_has_a_name_a_status_and_a_control(self):
        for x in draw()["rows"]:
            with self.subTest(x["name"]):
                self.assertTrue(x["name"])
                self.assertTrue(x["status"])
                self.assertGreaterEqual(len(x["controls"]), 1)

    def test_the_statuses_say_what_is_going_on(self):
        r = draw()
        self.assertEqual(r["rows"][0]["status"], "Connected · 3 lights")
        self.assertEqual(row(r, "set-pc")["status"], "Connected · 2 PC devices")
        self.assertEqual(row(r, "set-razer")["status"], "Off")
        self.assertEqual(row(r, "set-steelseries")["status"], "Off")
        self.assertIn("no PC devices found yet", row(draw({"devices": []}), "set-pc")["status"])
        self.assertEqual(draw({"openrgb": {"path": "", "status": "offline"}})["rows"][3]["status"], "Not installed")
        self.assertEqual(draw({"hubs": [{"id": "hue:1", "kind": "hue", "name": "Hue", "paired": False, "online": False, "lights": 0}]})["rows"][0]["status"], "Not paired")
        self.assertEqual(draw({"hubs": [{"id": "hue:1", "kind": "hue", "name": "Hue", "paired": True, "online": False, "error": "No answer", "lights": 0}]})["rows"][0]["status"], "No answer")

    def test_the_main_controls_are_the_ones_they_were(self):
        r = draw()
        self.assertEqual(r["rows"][0]["controls"], ["Forget Hue bridge"])
        self.assertEqual(r["rows"][1]["controls"], ["Edit fixtures of Art-Net universe 0", "Forget Art-Net universe 0"])
        self.assertEqual(row(r, "add-section")["controls"], ["Add by address"])
        self.assertEqual(row(r, "set-pc")["controls"], ["Stop OpenRGB"])
        self.assertEqual(row(r, "set-razer")["controls"], ["Light my Razer devices through Synapse"])
        self.assertEqual(row(r, "set-steelseries")["controls"], ["Light my SteelSeries devices through GG"])
        unpaired = draw({"hubs": [{"id": "hue:1", "kind": "hue", "name": "Hue bridge", "paired": False, "online": False, "lights": 0}]})
        self.assertEqual(unpaired["rows"][0]["controls"][0], "Pair Hue bridge")

    def test_openrgb_has_the_button_that_fits_its_state(self):
        self.assertEqual(row(draw({"openrgb": {"status": "offline"}}), "set-pc")["controls"], ["Start OpenRGB"])
        self.assertEqual(row(draw({"openrgb": {"path": "", "status": "offline"}}), "set-pc")["controls"], ["Get OpenRGB 1.1"])
        failed = {"path": "", "status": "offline", "install": {"state": "failed", "message": "No network", "version": "1.1"}}
        self.assertEqual(row(draw({"openrgb": failed}), "set-pc")["controls"], ["Try again"])
        busy = {"path": "", "status": "offline", "install": {"state": "downloading", "progress": 0.4, "message": "Downloading", "version": "1.1"}}
        r = row(draw({"openrgb": busy}), "set-pc")
        self.assertEqual(r["controls"], [])                       # (nothing to press while it downloads: the bar is in the open fold)
        self.assertTrue(r["folds"][0]["open"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class LongPartsAreFolded(unittest.TestCase):
    def test_a_row_shows_one_short_line_and_the_rest_is_in_folds(self):
        for x in draw({"razer": {"on": True, "status": "connected", "text": "Connected", "lights": 1}, "steelseries": {"on": True, "status": "connected", "message": "Connected"}})["rows"]:
            with self.subTest(x["name"]):
                self.assertLessEqual(len(x["line"].split()), 18, x["line"])
                self.assertLessEqual(x["visibleWords"], 45, x["name"])

    def test_ports_steps_ticks_and_explanations_are_not_in_view(self):
        r = draw({"razer": {"on": True, "status": "connected", "text": "Connected", "lights": 1}, "steelseries": {"on": True, "status": "connected", "message": "Connected"}})
        pc = row(r, "set-pc")
        self.assertEqual([f["summary"] for f in pc["folds"]], ["Restart and startup"])
        self.assertGreaterEqual(pc["folds"][0]["controls"], 3)      # (Restart as administrator, Restart normally, start automatically)
        self.assertEqual(row(r, "add-section")["folds"][0]["summary"], "Brand and address")
        self.assertEqual([f["summary"] for f in row(r, "set-razer")["folds"]], ["Devices you have", "How it works"])
        self.assertEqual([f["summary"] for f in row(r, "set-steelseries")["folds"]], ["Devices you have", "How it works"])
        self.assertGreaterEqual(row(r, "set-razer")["folds"][0]["controls"], 2)
        self.assertGreaterEqual(row(r, "set-steelseries")["folds"][0]["controls"], 2)

    def test_the_form_to_add_a_light_is_in_a_fold_and_its_button_opens_it(self):
        r = draw(click={"text": "Add by address", "fold": "conn:add"})
        self.assertFalse(r["before"])
        self.assertTrue(r["after"])
        self.assertGreaterEqual(row(r, "add-section")["folds"][0]["controls"], 3)      # (brand, address, Add light)

    def test_the_devices_fold_only_exists_while_razer_and_steelseries_are_on(self):
        r = draw()
        self.assertEqual([f["summary"] for f in row(r, "set-razer")["folds"]], ["How it works"])
        self.assertEqual([f["summary"] for f in row(r, "set-steelseries")["folds"]], ["How it works"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class OpenOnlyWhenItNeedsYou(unittest.TestCase):
    @staticmethod
    def opened(r, id):
        return {f["summary"]: f["open"] for f in row(r, id)["folds"]}

    def test_everything_fine_means_every_fold_is_closed(self):
        r = draw({"razer": {"on": True, "status": "connected", "text": "Connected", "lights": 1}, "steelseries": {"on": True, "status": "connected", "message": "Connected"}})
        for id in ("add-section", "set-pc", "set-razer", "set-steelseries"):
            with self.subTest(id):
                self.assertFalse(any(self.opened(r, id).values()))

    def test_openrgb_that_is_not_installed_or_not_running_has_its_fold_open(self):
        self.assertEqual(self.opened(draw({"openrgb": {"path": "", "status": "offline"}}), "set-pc"), {"Get OpenRGB": True})
        self.assertEqual(self.opened(draw({"openrgb": {"status": "offline", "message": "OpenRGB isn't running yet."}}), "set-pc"), {"Restart and startup": True})

    def test_razer_and_steelseries_that_do_not_answer_have_the_ticks_open(self):
        r = draw({"razer": {"on": True, "status": "error", "text": "Synapse isn't running"}, "steelseries": {"on": True, "status": "error", "message": "GG isn't running"}})
        self.assertTrue(self.opened(r, "set-razer")["Devices you have"])
        self.assertTrue(self.opened(r, "set-steelseries")["Devices you have"])
        self.assertEqual(row(r, "set-razer")["status"], "Synapse isn't running")
        self.assertEqual(row(r, "set-steelseries")["status"], "GG isn't running")

    def test_a_fold_you_shut_stays_shut_through_a_redraw(self):
        r = draw({"openrgb": {"path": "", "status": "offline"}}, shut=["conn:pc"])
        self.assertEqual(self.opened(r, "set-pc"), {"Get OpenRGB": False})

    def test_a_hub_that_must_be_paired_has_its_button_in_view(self):
        r = draw({"hubs": [{"id": "hue:1", "kind": "hue", "name": "Hue bridge", "paired": False, "online": False, "lights": 0}]})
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
