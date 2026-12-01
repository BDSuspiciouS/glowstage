"""Hue scenes as Glowstage presets (huescenes.py, Presets → Import Hue scenes).

A fake Hue bridge on 127.0.0.1 answers the v1 calls the import makes (GET /scenes, /scenes/<id>, /groups,
/lights). The manager and the Api are real but nothing starts: no light, no search, no network beyond
this PC.
"""

import json
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from glowstage import api as api_module, huescenes
from glowstage.api import Api
from glowstage.colors import hex_to_rgb, white_point
from glowstage.config import Config
from glowstage.devices import hue
from glowstage.devices.base import Device
from glowstage.devices.hub import NotPairedError
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from tests.refused import closed_port, refuse

TOKEN = "scenetoken"
UI = Path(__file__).resolve().parent.parent / "glowstage" / "ui"
GAMUT_C = [[0.6915, 0.3083], [0.17, 0.7], [0.1532, 0.0475]]
CT = {"min": 153, "max": 500}


def lamp(name, uid, **state):
    """A color light that also makes whites (every Hue color light has a color temperature range)."""
    return {"name": name, "type": "Extended color light", "modelid": "LCT015", "uniqueid": uid,
            "state": {"on": True, "bri": 200, "xy": [0.3, 0.3], "ct": 300, "colormode": "xy", "reachable": True, **state},
            "capabilities": {"control": {"colorgamut": GAMUT_C, "colorgamuttype": "C", "ct": CT}}}


LIGHTS = {
    "1": lamp("Sofa", "00:17:88:01:00:00:00:01-0b"),
    "2": {"name": "Ceiling", "type": "Color temperature light", "modelid": "LTW001", "uniqueid": "00:17:88:01:00:00:00:02-0b",
          "state": {"on": False, "bri": 100, "ct": 400, "colormode": "ct", "reachable": True},
          "capabilities": {"control": {"ct": CT}}},
    "3": {"name": "Hall", "type": "Dimmable light", "modelid": "LWB010", "uniqueid": "00:17:88:01:00:00:00:03-0b",
          "state": {"on": True, "bri": 100, "reachable": True}},
}
LATE = lamp("Hall spot", "00:17:88:01:00:00:00:09-0b")     # a light the bridge gets after Glowstage looked

SCENES = {
    "s1": {"name": "Relax", "type": "GroupScene", "group": "1", "lights": ["1", "2"], "recycle": False},
    "s2": {"name": "Concentrate", "type": "GroupScene", "group": "1", "lights": ["1", "2"], "recycle": False},
    "s3": {"name": "Red lamp", "type": "LightScene", "lights": ["1"], "recycle": False},
    "s4": {"name": "A moment ago", "type": "LightScene", "lights": ["1"], "recycle": True},
    "s5": {"name": "Savanna", "type": "GroupScene", "group": "2", "lights": ["1", "3", "9"], "recycle": False},
    "s6": {"name": "Relax", "type": "GroupScene", "group": "2", "lights": ["3"], "recycle": False},
}
GROUPS = {"1": {"name": "Living room", "type": "Room", "lights": ["1", "2"]},
          "2": {"name": "Hallway", "type": "Zone", "lights": ["1", "3", "9"]}}
STATES = {
    "s1": {"1": {"on": True, "bri": 144, "ct": 447}, "2": {"on": False, "bri": 144}},
    "s2": {"1": {"on": True, "bri": 254, "ct": 233}, "2": {"on": True, "bri": 254, "ct": 233}},
    "s3": {"1": {"on": True, "bri": 50, "xy": [0.675, 0.322]}},
    "s4": {"1": {"on": True, "bri": 10, "ct": 300}},
    "s5": {"1": {"on": True, "bri": 200, "xy": [0.17, 0.7]}, "3": {"on": True, "bri": 100},
           "9": {"on": True, "bri": 120, "xy": [0.3, 0.3]}},
    "s6": {"3": {"on": True, "bri": 254}},
}


class SceneBridge:
    """The v1 reads of a Hue bridge. `broken` names a path whose answer is nonsense (a page, a list), `gone` one that is a 404."""

    def __init__(self):
        self.lights = json.loads(json.dumps(LIGHTS))
        self.scenes = json.loads(json.dumps(SCENES))
        self.states = json.loads(json.dumps(STATES))
        self.groups = json.loads(json.dumps(GROUPS))
        self.broken: dict[str, object] = {}
        self.gone: set[str] = set()
        self.paths: list[str] = []
        self.lock = threading.Lock()
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _send(self, body: bytes, kind="application/json", status=200):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                with bridge.lock:
                    bridge.paths.append(self.path)
                parts = self.path.strip("/").split("/")
                if parts[0] != "api" or len(parts) < 3 or parts[1] != TOKEN:
                    return self._send(json.dumps([{"error": {"type": 1, "address": "/", "description": "unauthorized user"}}]).encode())
                tail = "/".join(parts[2:])
                if tail in bridge.gone:
                    return self._send(b"{}", status=404)
                if tail in bridge.broken:
                    what = bridge.broken[tail]
                    return self._send(what if isinstance(what, bytes) else json.dumps(what).encode(),
                                      "text/html" if isinstance(what, bytes) else "application/json")
                if tail == "lights":
                    return self._send(json.dumps(bridge.lights).encode())
                if tail == "groups":
                    return self._send(json.dumps(bridge.groups).encode())
                if tail == "scenes":
                    return self._send(json.dumps(bridge.scenes).encode())
                if parts[2] == "scenes" and len(parts) == 4 and parts[3] in bridge.scenes:
                    return self._send(json.dumps({**bridge.scenes[parts[3]], "lightstates": bridge.states.get(parts[3], {})}).encode())
                self._send(json.dumps([{"error": {"type": 3, "address": self.path, "description": "resource not available"}}]).encode())

        class Server(ThreadingHTTPServer):
            daemon_threads = True

        self.server = Server(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def asked(self, tail):
        with self.lock:
            return [p for p in self.paths if p.endswith("/" + tail)]


class PcLight(Device):
    def __init__(self, dev_id="pc:fan", group="pc"):
        super().__init__(dev_id, "Case fan")
        self.group = group
        self.online = True

    def apply(self, state):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.bridge = SceneBridge()
        self.addCleanup(self.bridge.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.m = DeviceManager(Config(Path(tmp.name) / "config.json"))
        self.addCleanup(self.m._stop.set)
        self.app = SimpleNamespace(manager=self.m, config=self.m.config)
        self.api = Api(self.app)
        self.hubs = []

    def hub(self, token=TOKEN, port=None, bridge_id="001788fffe000001", register=True):
        entry = {"kind": "hue", "host": "127.0.0.1", "port": port or self.bridge.port, "label": "Hue Test", "bridgeid": bridge_id}
        if token:
            entry["token"] = token
        hub = hue.HueBridge(f"hue:{bridge_id}", entry, min_interval=0.05)
        self.addCleanup(hub.close)
        if register:
            self.m.hubs[hub.id] = hub
        return hub

    def connected(self, **kw):
        """A paired hub the way the manager has it: its lights listed and registered."""
        hub = self.hub(**kw)
        hub.connect()
        for dev in hub.devices.values():
            self.m._register(dev)
        return hub

    def dev_id(self, hub, light_id):
        return next(d.id for d in hub.devices.values() if d.light_id == light_id)

    def preset(self, name):
        return next(p for p in self.m.config["presets"] if p["name"] == name)


# ---- the colors --------------------------------------------------------------------------------------------

class ColorRules(unittest.TestCase):
    def test_brightness_is_bri_as_a_share_and_never_below_one(self):
        for bri, want in ((254, 100), (127, 50), (1, 1), (2, 1), (100, 39)):
            self.assertEqual(huescenes.look_of({"on": True, "bri": bri, "xy": [0.3, 0.3]})["brightness"], want, bri)
        self.assertEqual(huescenes.look_of({"on": True, "xy": [0.3, 0.3]})["brightness"], 100)      # (a state with no bri)
        self.assertEqual(huescenes.look_of({"on": True, "bri": 9999})["brightness"], 100)
        self.assertEqual(huescenes.look_of({"on": True, "bri": 0})["brightness"], 1)

    def test_on_and_off_are_kept(self):
        self.assertFalse(huescenes.look_of({"on": False, "bri": 100})["on"])
        self.assertTrue(huescenes.look_of({"on": True})["on"])
        self.assertTrue(huescenes.look_of({"bri": 100})["on"])

    def test_a_color_in_xy_comes_back_as_the_same_xy(self):
        for xy in ([0.675, 0.322], [0.17, 0.7], [0.2, 0.2], [0.5, 0.3]):
            color = huescenes.look_of({"on": True, "bri": 254, "xy": xy})["color"]
            back = hue.rgb_to_xy(hex_to_rgb(color), hue.GAMUTS["C"])
            self.assertAlmostEqual(back[0], xy[0], delta=0.03, msg=xy)
            self.assertAlmostEqual(back[1], xy[1], delta=0.03, msg=xy)
            self.assertIsNone(white_point(hex_to_rgb(color)), xy)           # (a color stays a color)

    def test_a_color_temperature_is_kept_as_the_white_it_is(self):
        for mirek in (153, 233, 300, 366, 447, 500):
            color = huescenes.look_of({"on": True, "bri": 200, "ct": mirek})["color"]
            wp = white_point(hex_to_rgb(color))
            self.assertIsNotNone(wp, mirek)
            self.assertAlmostEqual(wp[0], 1_000_000 / mirek, delta=60, msg=mirek)

    def test_a_ct_outside_what_a_bulb_makes_is_brought_inside(self):
        low = huescenes.look_of({"on": True, "ct": 50})["color"]
        high = huescenes.look_of({"on": True, "ct": 9000})["color"]
        self.assertEqual(low, huescenes.look_of({"on": True, "ct": 153})["color"])
        self.assertEqual(high, huescenes.look_of({"on": True, "ct": 500})["color"])

    def test_an_xy_on_the_curve_of_the_colors_of_heat_is_a_white_too(self):
        for xy, kelvin in (([0.4593, 0.4107], 2700), ([0.3805, 0.3767], 4000), ([0.3135, 0.3237], 6500)):
            color = huescenes.look_of({"on": True, "bri": 254, "xy": xy})["color"]
            wp = white_point(hex_to_rgb(color))
            self.assertIsNotNone(wp, xy)
            self.assertAlmostEqual(wp[0], kelvin, delta=300, msg=xy)

    def test_hue_and_sat_make_a_color_and_nothing_makes_white(self):
        self.assertEqual(huescenes.look_of({"on": True, "bri": 254, "hue": 0, "sat": 254})["color"], "#ff0000")
        self.assertEqual(huescenes.look_of({"on": True, "bri": 100})["color"], "#ffffff")

    def test_odd_states_never_break_it(self):
        for st in ({"xy": "abc"}, {"xy": [None, 1]}, {"xy": [2, 2]}, {"xy": [0.3]}, {"xy": [0.3, 0]}, {"xy": [float("nan"), 0.3]},
                   {"ct": "warm"}, {"ct": -5}, {"ct": float("inf")}, {"hue": "a", "sat": None}, {"bri": "dim"}, {"bri": float("nan")},
                   {"on": None}, {}):
            look = huescenes.look_of(st)
            self.assertEqual(LightState.from_dict(look).to_dict(), look, st)
        for junk in (None, 5, "x", [], [1]):
            self.assertIsNone(huescenes.look_of(junk))

    def test_the_look_is_a_plain_color_look(self):
        look = huescenes.look_of({"on": True, "bri": 100, "xy": [0.3, 0.3]})
        self.assertEqual((look["mode"], look["pulse"], look["my_colors"]), ("color", 0, []))


class Names(unittest.TestCase):
    def test_scene_and_room(self):
        self.assertEqual(huescenes.preset_name("Relax", "Living room"), "Relax (Living room)")
        self.assertEqual(huescenes.preset_name("Relax", ""), "Relax")
        self.assertEqual(huescenes.preset_name("  Relax  ", "  Living   room "), "Relax (Living room)")
        self.assertEqual(huescenes.preset_name("", "Office"), "Hue scene (Office)")

    def test_never_longer_than_a_preset_name_may_be(self):
        for scene, room in (("A" * 80, "B" * 80), ("Relax", "R" * 90), ("S" * 90, "Den"), ("é" * 50, "ü" * 50)):
            name = huescenes.preset_name(scene, room)
            self.assertLessEqual(len(name), 40, name)
            self.assertTrue(name.strip())
        self.assertLessEqual(len(huescenes.preset_name("S" * 90, "")), 40)


# ---- reading a bridge ---------------------------------------------------------------------------------------

class Reading(Base):
    def read(self, hub, here=lambda dev_id: True, **kw):
        return huescenes.read(hub, here, **kw)

    def by_name(self, got, name, room=None):
        return next(s for s in got["scenes"] if s["name"] == name and (room is None or s["room"] == room))

    def test_the_scenes_with_their_rooms_and_states(self):
        hub = self.connected()
        got = self.read(hub)
        self.assertEqual([(s["name"], s["room"]) for s in got["scenes"]],
                         [("Concentrate", "Living room"), ("Red lamp", ""), ("Relax", "Living room"), ("Relax", "Hallway"), ("Savanna", "Hallway")])
        relax = self.by_name(got, "Relax", "Living room")
        self.assertEqual(relax["kind"], "Room")
        self.assertEqual(self.by_name(got, "Savanna")["kind"], "Zone")
        self.assertEqual(self.by_name(got, "Red lamp")["kind"], "")
        sofa, ceiling = self.dev_id(hub, "1"), self.dev_id(hub, "2")
        self.assertEqual(set(relax["states"]), {sofa, ceiling})
        self.assertTrue(relax["states"][sofa]["on"])
        self.assertFalse(relax["states"][ceiling]["on"])        # (a light the scene switches off is part of it)
        self.assertEqual(relax["states"][sofa]["brightness"], 57)
        self.assertEqual((got["unreadable"], got["more"]), (0, False))

    def test_a_scene_the_bridge_may_delete_by_itself_is_not_listed(self):
        got = self.read(self.connected())
        self.assertNotIn("A moment ago", [s["name"] for s in got["scenes"]])

    def test_it_only_reads(self):
        self.read(self.connected())
        self.assertTrue(self.bridge.asked("scenes"))
        # (a read of every scene, and no write: the fake answers GET only, so a PUT or POST would have failed the call)

    def test_lights_glowstage_does_not_have_are_skipped_and_named(self):
        hub = self.connected()
        self.bridge.lights["9"] = json.loads(json.dumps(LATE))      # (the bridge got it after Glowstage listed its lights)
        got = self.read(hub)
        savanna = self.by_name(got, "Savanna")
        self.assertEqual(savanna["skipped"], ["Hall spot"])
        self.assertEqual(set(savanna["states"]), {self.dev_id(hub, "1"), self.dev_id(hub, "3")})

    def test_a_hidden_light_counts_as_not_there(self):
        hub = self.connected()
        hall = self.dev_id(hub, "3")
        got = self.read(hub, lambda dev_id: dev_id != hall)
        self.assertEqual(self.by_name(got, "Relax", "Hallway")["states"], {})
        self.assertEqual(self.by_name(got, "Relax", "Hallway")["skipped"], ["Hall"])

    def test_a_scene_of_lights_that_are_all_unknown_is_listed_with_nothing_to_set(self):
        hub = self.connected()
        got = self.read(hub, lambda dev_id: False)
        self.assertTrue(all(not s["states"] for s in got["scenes"]))
        self.assertTrue(all(s["skipped"] for s in got["scenes"]))

    def test_a_group_that_cannot_be_read_only_costs_the_room_names(self):
        hub = self.connected()
        self.bridge.gone.add("groups")
        got = self.read(hub)
        self.assertEqual(len(got["scenes"]), 5)
        self.assertEqual({s["room"] for s in got["scenes"]}, {""})

    def test_one_scene_that_cannot_be_read_does_not_stop_the_rest(self):
        hub = self.connected()
        self.bridge.broken["scenes/s2"] = b"<html>Bad gateway</html>"
        got = self.read(hub)
        self.assertEqual(got["unreadable"], 1)
        self.assertNotIn("Concentrate", [s["name"] for s in got["scenes"]])
        self.assertEqual(len(got["scenes"]), 4)
        self.bridge.broken["scenes/s2"] = {"name": "Concentrate", "lightstates": [1, 2]}      # (lightstates that aren't states)
        self.assertEqual(self.read(hub)["unreadable"], 1)
        self.bridge.broken.clear()
        self.bridge.gone.add("scenes/s2")
        self.assertEqual(self.read(hub)["unreadable"], 1)

    def test_odd_lightstates_inside_a_scene_are_passed_over(self):
        hub = self.connected()
        self.bridge.states["s3"] = {"1": "dim", "2": None, "3": {"on": True, "bri": 90}}
        got = self.read(hub)
        self.assertEqual(set(self.by_name(got, "Red lamp")["states"]), {self.dev_id(hub, "3")})

    def test_a_scene_with_no_name_is_left_out(self):
        hub = self.connected()
        self.bridge.scenes["s7"] = {"name": "  ", "type": "LightScene", "lights": ["1"]}
        self.bridge.scenes["s8"] = "nonsense"
        self.assertEqual(len(self.read(hub)["scenes"]), 5)

    def test_a_bridge_with_no_scenes(self):
        hub = self.connected()
        self.bridge.scenes.clear()
        self.assertEqual(self.read(hub), {"scenes": [], "unreadable": 0, "more": False})

    def test_a_long_list_is_cut_and_says_so(self):
        hub = self.connected()
        for n in range(huescenes.MAX_SCENES + 20):
            self.bridge.scenes[f"x{n}"] = {"name": f"Scene {n:03d}", "type": "LightScene", "lights": ["1"]}
            self.bridge.states[f"x{n}"] = {"1": {"on": True, "bri": 100}}
        got = self.read(hub)
        self.assertEqual(len(got["scenes"]), huescenes.MAX_SCENES)
        self.assertTrue(got["more"])

    def test_it_stops_asking_when_the_time_is_up(self):
        hub = self.connected()
        got = self.read(hub, budget=0.0)
        self.assertEqual(got["scenes"], [])
        self.assertTrue(got["more"])

    # -- when the bridge is not there or not paired --

    def test_not_paired(self):
        hub = self.hub(token=None)
        with self.assertRaises(NotPairedError) as err:
            self.read(hub)
        self.assertIn("Pair the Hue bridge", str(err.exception))
        self.assertEqual(self.bridge.paths, [])         # (nothing is asked of a bridge that doesn't know this PC)

    def test_the_bridge_forgot_this_pc(self):
        hub = self.hub(token="old-token")
        with self.assertRaises(NotPairedError):
            self.read(hub)

    def test_unreachable(self):
        port = closed_port(self)
        refuse(self, port)
        hub = self.hub(port=port)
        with self.assertRaises(RuntimeError) as err:
            self.read(hub)
        self.assertIn("Couldn't reach the Hue bridge", str(err.exception))
        self.assertNotIn("Errno", str(err.exception))

    def test_answers_that_make_no_sense(self):
        hub = self.connected()
        for nonsense in ([], "scenes", 5, None, b"<html>no</html>"):
            self.bridge.broken["scenes"] = nonsense
            with self.assertRaises(RuntimeError, msg=nonsense) as err:
                self.read(hub)
            self.assertIn("doesn't understand", str(err.exception))


# ---- through the manager and the window's calls -------------------------------------------------------------------

class Calls(Base):
    def listed(self, hub=None):
        hub = hub or self.connected()
        answer = self.api.hue_scenes()
        self.assertTrue(answer["ok"], answer)
        return hub, answer["result"]

    def row(self, shown, name, room=None):
        return next(s for s in shown["scenes"] if s["name"] == name and (room is None or s["room"] == room))

    def test_the_list_the_window_gets(self):
        hub, shown = self.listed()
        relax = self.row(shown, "Relax", "Living room")
        self.assertEqual(relax["preset"], "Relax (Living room)")
        self.assertFalse(relax["renamed"])
        self.assertEqual(relax["lights"], 2)
        self.assertTrue(relax["colors"])
        self.assertTrue(all(c.startswith("#") and len(c) == 7 for c in relax["colors"]))
        self.assertEqual(relax["skipped"], [])
        self.assertEqual(relax["bridge"], "")
        self.assertEqual(shown["problems"], [])
        self.assertTrue(relax["id"].startswith(hub.id + "|"))
        json.dumps(shown)                                   # (it all goes to the window as JSON)

    def test_a_scene_that_switches_everything_off_says_so(self):
        self.bridge.states["s6"] = {"3": {"on": False}}
        _, shown = self.listed()
        self.assertTrue(self.row(shown, "Relax", "Hallway")["off"])
        self.assertEqual(self.row(shown, "Relax", "Hallway")["colors"], [])
        self.assertFalse(self.row(shown, "Relax", "Living room")["off"])

    def test_names_that_are_taken_get_a_two_and_say_so(self):
        self.m.save_preset("Relax (Living room)")
        _, shown = self.listed()
        relax = self.row(shown, "Relax", "Living room")
        self.assertEqual(relax["preset"], "Relax (Living room) 2")
        self.assertTrue(relax["renamed"])
        self.assertFalse(self.row(shown, "Relax", "Hallway")["renamed"])

    def test_two_scenes_with_the_same_name_get_different_presets(self):
        self.bridge.scenes["s6"]["group"] = "1"
        _, shown = self.listed()
        names = [s["preset"] for s in shown["scenes"] if s["name"] == "Relax"]
        self.assertEqual(sorted(names), ["Relax (Living room)", "Relax (Living room) 2"])

    def test_importing_makes_presets_for_only_the_lights_of_the_scene(self):
        hub = self.connected()
        self.m._register(PcLight())
        self.m.update(["pc:fan"], {"on": True, "mode": "color", "color": "#123456", "brightness": 33})
        _, shown = self.listed(hub)
        ids = [self.row(shown, "Relax", "Living room")["id"], self.row(shown, "Red lamp")["id"]]
        answer = self.api.import_hue_scenes(ids)
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["result"]["names"], ["Relax (Living room)", "Red lamp"])
        sofa, ceiling = self.dev_id(hub, "1"), self.dev_id(hub, "2")
        relax = self.preset("Relax (Living room)")
        self.assertEqual(set(relax["states"]), {sofa, ceiling})                # (the case fan isn't in it)
        self.assertNotIn("pc:fan", relax["states"])
        self.assertEqual(set(self.preset("Red lamp")["states"]), {sofa})
        self.assertEqual(relax["states"][sofa]["brightness"], 57)
        self.assertFalse(relax["states"][ceiling]["on"])
        preview = next(p for p in self.m.preset_previews() if p["name"] == "Relax (Living room)")
        self.assertEqual((preview["lights"], preview["builtIn"]), (2, False))
        self.assertEqual(sorted(preview["ids"]), sorted([sofa, ceiling]))
        # applying it leaves the PC alone
        self.capture(hub)
        before = self.m.states["pc:fan"].to_dict()
        self.m.apply_preset("Relax (Living room)")
        self.assertEqual(self.m.states["pc:fan"].to_dict(), before)
        self.assertEqual(self.m.states[sofa].color, relax["states"][sofa]["color"])
        self.assertFalse(self.m.states[ceiling].on)

    def test_a_warm_white_scene_reaches_the_light_as_a_color_temperature(self):
        hub, shown = self.listed()
        self.assertTrue(self.api.import_hue_scenes([self.row(shown, "Relax", "Living room")["id"]])["ok"])
        sofa = self.dev_id(hub, "1")
        state = self.m.config["presets"][-1]["states"][sofa]
        light = hub.devices[sofa]
        light.use_white = True
        kelvin = light.white_for(hex_to_rgb(state["color"]))
        self.assertIsNotNone(kelvin)
        self.assertAlmostEqual(kelvin, 1_000_000 / 447, delta=60)
        sent = self.capture(hub)
        light.moment = 0.0
        light.show_color(hex_to_rgb(state["color"]), LightState.from_dict(state))
        self.assertEqual(len(sent), 1)
        self.assertIn("ct", sent[0])
        self.assertNotIn("xy", sent[0])
        self.assertAlmostEqual(sent[0]["ct"], 447, delta=6)
        self.assertEqual(sent[0]["bri"], round(254 * 0.57))

    def capture(self, hub):
        """The fake answers reads only: what a light sends to the bridge is caught here instead, as the list of bodies."""
        sent = []
        hub.request = lambda method, path, payload=None, timeout=3.0: sent.append(payload) or [{"success": {}}]
        return sent

    def test_a_color_scene_reaches_the_light_as_a_color(self):
        hub, shown = self.listed()
        self.assertTrue(self.api.import_hue_scenes([self.row(shown, "Red lamp")["id"]])["ok"])
        sofa = self.dev_id(hub, "1")
        state = self.preset("Red lamp")["states"][sofa]
        light = hub.devices[sofa]
        sent = self.capture(hub)
        light.moment = 0.0
        light.show_color(hex_to_rgb(state["color"]), LightState.from_dict(state))
        self.assertEqual(len(sent), 1)
        self.assertIn("xy", sent[0])
        self.assertAlmostEqual(sent[0]["xy"][0], 0.675, delta=0.03)
        self.assertNotIn("ct", sent[0])

    def test_nothing_is_ever_saved_over(self):
        hub, shown = self.listed()
        self.m.save_preset("Relax (Living room)")
        mine = json.dumps(self.preset("Relax (Living room)"), sort_keys=True)
        # (the window was shown the list before that preset was made: the answer must still not touch it)
        answer = self.api.import_hue_scenes([self.row(shown, "Relax", "Living room")["id"]])
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(answer["result"]["names"], ["Relax (Living room) 2"])
        self.assertEqual(json.dumps(self.preset("Relax (Living room)"), sort_keys=True), mine)
        again = self.api.import_hue_scenes([self.row(shown, "Relax", "Living room")["id"]])     # (a second click on that list)
        self.assertFalse(again["ok"])
        self.assertNotIn("Relax (Living room) 3", [p["name"] for p in self.m.config["presets"]])
        self.assertEqual(len({p["name"] for p in self.m.config["presets"]}), len(self.m.config["presets"]))

    def test_the_new_presets_come_last_and_the_active_one_stays(self):
        hub, shown = self.listed()
        before = [p["name"] for p in self.m.config["presets"]]
        active = self.m.config["settings"].get("active_preset", "")
        self.api.import_hue_scenes([self.row(shown, "Red lamp")["id"], self.row(shown, "Concentrate")["id"]])
        self.assertEqual([p["name"] for p in self.m.config["presets"]], before + ["Red lamp", "Concentrate (Living room)"])
        self.assertEqual(self.m.config["settings"].get("active_preset", ""), active)

    def test_a_light_that_went_away_since_the_list_is_left_out(self):
        hub, shown = self.listed()
        sofa, ceiling = self.dev_id(hub, "1"), self.dev_id(hub, "2")
        self.m.set_hidden(ceiling, True)
        self.assertTrue(self.api.import_hue_scenes([self.row(shown, "Relax", "Living room")["id"]])["ok"])
        self.assertEqual(set(self.preset("Relax (Living room)")["states"]), {sofa})

    def test_a_scene_whose_lights_are_all_gone_makes_nothing(self):
        hub, shown = self.listed()
        self.m.set_hidden(self.dev_id(hub, "3"), True)
        count = len(self.m.config["presets"])
        answer = self.api.import_hue_scenes([self.row(shown, "Relax", "Hallway")["id"]])
        self.assertFalse(answer["ok"])
        self.assertEqual(len(self.m.config["presets"]), count)

    def test_a_scene_with_none_of_our_lights_cannot_be_ticked(self):
        self.connected()
        for light in list(self.m.devices):
            self.m.set_hidden(light, True)
        _, shown = self.listed(next(iter(self.m.hubs.values())))
        self.assertTrue(all(s["lights"] == 0 for s in shown["scenes"]))
        count = len(self.m.config["presets"])
        answer = self.api.import_hue_scenes([shown["scenes"][0]["id"]])
        self.assertFalse(answer["ok"])
        self.assertIn("none of the lights", answer["error"])
        self.assertEqual(len(self.m.config["presets"]), count)

    def test_the_skipped_lights_are_in_the_list(self):
        hub = self.connected()
        self.bridge.lights["9"] = json.loads(json.dumps(LATE))
        _, shown = self.listed(hub)
        self.assertEqual(self.row(shown, "Savanna")["skipped"], ["Hall spot"])
        self.assertEqual(self.row(shown, "Savanna")["lights"], 2)

    # -- what the window may send --

    def test_only_ids_from_the_list_just_shown(self):
        count = len(self.m.config["presets"])
        for ids in (["hue:x|s1"], ["s1"], [], "s1", None, 5, {"a": 1}, [None], [1], [["s1"]], [{"id": "s1"}], ["x" * 5000], {}):
            answer = self.api.import_hue_scenes(ids)
            self.assertFalse(answer["ok"], ids)
            self.assertNotIn("Traceback", answer["error"])
        hub, shown = self.listed()
        good = self.row(shown, "Relax", "Living room")["id"]
        for ids in ([good, "hue:x|s1"], [good, 5], ["nonsense"], [good, ["x"]], [good] + ["a"] * 5000 + [None]):
            answer = self.api.import_hue_scenes(ids)
            self.assertFalse(answer["ok"], ids)
            self.assertNotEqual(answer["error"], api_module.NOT_UNDERSTOOD)
        self.assertEqual(len(self.m.config["presets"]), count)          # (a list with one wrong id imports none of them)

    def test_the_same_id_twice_is_made_once(self):
        _, shown = self.listed()
        good = self.row(shown, "Red lamp")["id"]
        self.assertEqual(self.api.import_hue_scenes([good, good, good])["result"]["names"], ["Red lamp"])

    def test_a_second_click_on_the_same_list_makes_nothing_twice(self):
        _, shown = self.listed()
        good = self.row(shown, "Red lamp")["id"]
        self.assertEqual(self.api.import_hue_scenes([good])["result"]["names"], ["Red lamp"])
        again = self.api.import_hue_scenes([good])
        self.assertFalse(again["ok"])
        self.assertIn("imported already", again["error"])
        self.assertNotIn("Red lamp 2", [p["name"] for p in self.m.preset_previews()])
        _, shown = self.listed()                                   # (a fresh list may import it once more, as "Red lamp 2")
        self.assertEqual(self.api.import_hue_scenes([self.row(shown, "Red lamp")["id"]])["result"]["names"], ["Red lamp 2"])

    def test_before_a_list_there_is_nothing_to_import(self):
        self.connected()
        answer = self.api.import_hue_scenes(["x"])
        self.assertFalse(answer["ok"])
        self.assertIn("Open the list", answer["error"])

    def test_a_list_that_is_too_old_is_asked_for_again(self):
        _, shown = self.listed()
        when, keep = self.api._hue_scenes
        self.api._hue_scenes = (when - api_module.HUE_LIST_LIFE - 5, keep)
        answer = self.api.import_hue_scenes([self.row(shown, "Red lamp")["id"]])
        self.assertFalse(answer["ok"])
        self.assertIn("Open the list", answer["error"])

    def test_a_new_list_replaces_the_old_one(self):
        _, shown = self.listed()
        old = self.row(shown, "Red lamp")["id"]
        del self.bridge.scenes["s3"]
        self.assertTrue(self.api.hue_scenes()["ok"])
        self.assertFalse(self.api.import_hue_scenes([old])["ok"])

    def test_the_window_sends_only_what_the_call_takes(self):
        self.assertEqual(self.api.import_hue_scenes()["error"], api_module.NOT_UNDERSTOOD)
        self.assertEqual(self.api.import_hue_scenes([], [])["error"], api_module.NOT_UNDERSTOOD)
        self.assertEqual(self.api.hue_scenes(1)["error"], api_module.NOT_UNDERSTOOD)

    # -- no bridge, not paired, not there --

    def test_no_bridge_at_all(self):
        answer = self.api.hue_scenes()
        self.assertFalse(answer["ok"])
        self.assertIn("no Hue bridge", answer["error"])

    def test_a_bridge_that_is_not_paired(self):
        self.hub(token=None)
        answer = self.api.hue_scenes()
        self.assertFalse(answer["ok"])
        self.assertIn("Pair the Hue bridge", answer["error"])
        self.assertEqual(self.bridge.paths, [])

    def test_a_bridge_that_forgot_this_pc(self):
        self.hub(token="stale")
        answer = self.api.hue_scenes()
        self.assertFalse(answer["ok"])
        self.assertIn("pair again", answer["error"].lower())

    def test_a_bridge_that_does_not_answer(self):
        port = closed_port(self)
        refuse(self, port)
        self.hub(port=port)
        started = time.monotonic()
        answer = self.api.hue_scenes()
        self.assertFalse(answer["ok"])
        self.assertIn("Couldn't reach the Hue bridge", answer["error"])
        self.assertLess(time.monotonic() - started, 5)

    def test_nonsense_from_the_bridge_is_a_plain_error(self):
        self.connected()
        self.bridge.broken["scenes"] = b"<html>proxy</html>"
        answer = self.api.hue_scenes()
        self.assertFalse(answer["ok"])
        self.assertIn("doesn't understand", answer["error"])

    def test_a_second_bridge_that_is_down_does_not_hide_the_first(self):
        self.connected()
        port = closed_port(self)
        refuse(self, port)
        self.hub(port=port, bridge_id="001788fffe000002")
        _, shown = self.listed()
        self.assertTrue(shown["scenes"])
        self.assertEqual(len(shown["problems"]), 1)
        self.assertIn("Couldn't reach", shown["problems"][0])
        self.assertTrue(all(s["bridge"] == "Hue Test" for s in shown["scenes"]))     # (with two bridges each scene says which)

    def test_several_bridges_share_one_time_budget_and_the_list_says_it_was_cut_short(self):
        self.connected()
        second = self.hub(bridge_id="001788fffe000002")
        self.assertTrue(second.paired)
        old = huescenes.BUDGET
        huescenes.BUDGET = 0.0                              # (the time is up before the second bridge's turn)
        self.addCleanup(setattr, huescenes, "BUDGET", old)
        _, shown = self.listed()
        self.assertEqual(len(self.bridge.asked("scenes")), 1, self.bridge.paths)    # (only the first bridge's list was asked for: no second one, no scene, no room names)
        self.assertEqual(self.bridge.asked("groups"), [])
        self.assertFalse([p for p in self.bridge.paths if "/scenes/" in p], self.bridge.paths)
        self.assertEqual(len(shown["problems"]), 2, shown["problems"])
        self.assertTrue(any("time ran out" in p and p.startswith(second.name) for p in shown["problems"]), shown["problems"])

    def test_it_only_talks_to_the_bridge_it_was_paired_with(self):
        hub, _ = self.listed()
        self.assertTrue(self.bridge.paths)
        self.assertTrue(all(p.startswith(f"/api/{TOKEN}/") for p in self.bridge.paths), self.bridge.paths)
        source = (Path(api_module.__file__).parent / "huescenes.py").read_text(encoding="utf-8")
        for cloud in ("meethue", "https://", "discovery", "urlopen", "requests."):
            self.assertNotIn(cloud, source)


# ---- the window ---------------------------------------------------------------------------------------------

class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (UI / "index.html").read_text(encoding="utf-8")
        cls.js = (UI / "app.js").read_text(encoding="utf-8")
        cls.mock = (UI / "mock.js").read_text(encoding="utf-8")
        cls.css = (UI / "style.css").read_text(encoding="utf-8")

    def test_the_button_sits_on_the_presets_page_with_the_other_ways_to_make_one(self):
        page = self.html[self.html.index('id="page-presets"'):self.html.index('id="page-show"')]
        self.assertIn('id="hue-scenes"', page)
        self.assertIn("Import Hue scenes", page)
        order = [page.index(i) for i in ('id="take-turns"', 'id="from-picture"', 'id="hue-scenes"', 'id="from-code"')]
        self.assertEqual(order, sorted(order))
        self.assertRegex(page, r'<button id="hue-scenes"[^>]* hidden')            # (not shown until there is a Hue bridge)

    def test_the_button_shows_only_with_a_hue_bridge_and_opens_the_window(self):
        self.assertIn('$("#hue-scenes").addEventListener("click", openHueScenes)', self.js)
        self.assertRegex(self.js, r'\$\("#hue-scenes"\)\.hidden = !\(S\.data\.hubs \|\| \[\]\)\.some\(x => x\.kind === "hue"\)')

    def test_the_window_asks_then_imports_only_what_is_ticked(self):
        body = self.js[self.js.index("async function openHueScenes"):self.js.index("function renderQuickPresets")]
        self.assertIn('callRaw("hue_scenes")', body)
        self.assertIn('callRaw("import_hue_scenes", ids)', body)
        self.assertIn("Tick at least one scene", body)
        self.assertIn("seq !== modalSeq", body)                              # (a window closed while the bridge answered)
        self.assertIn("pair", body.lower())                                  # (a bridge that isn't paired: the way to Setup)
        self.assertIn("codeStrip(", body)                                    # (the small preview of the colors)
        self.assertIn("s.skipped", body)                                     # (lights Glowstage doesn't have are said)
        self.assertIn("s.renamed", body)                                     # (a name that is taken is said)
        self.assertIn("disabled: !here", body)                               # (a scene with none of our lights can't be ticked)

    def test_the_text_is_plain_english(self):
        body = self.js[self.js.index("async function openHueScenes"):self.js.index("function renderQuickPresets")]
        for text in ("Import Hue scenes", "Asking your Hue bridge for its scenes", "Nothing you have is saved over"):
            self.assertIn(text, body)
        self.assertNotIn("colour", body)

    def test_the_mock_has_both_calls_and_a_flag(self):
        for needle in ("hue_scenes:", "import_hue_scenes:", "huescenes"):
            self.assertIn(needle, self.mock)
        self.assertIn("?huescenes", self.mock)

    def test_the_api_has_both_calls(self):
        names = dict((n, f) for n, f in vars(Api).items() if not n.startswith("_"))
        self.assertIn("hue_scenes", names)
        self.assertIn("import_hue_scenes", names)

    @unittest.skipUnless(shutil.which("node"), "Node is needed")
    def test_the_scripts_still_parse(self):
        for name in ("app.js", "mock.js"):
            run = subprocess.run(["node", "--check", str(UI / name)], capture_output=True, text=True, timeout=60)
            self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == "__main__":
    unittest.main()
