"""The PC's lights and Glowstage Service: the plan the app hands it (lightsplan.py), and what the service does
with it (service_lights.py, service.py): switch the planned lights off when Windows shuts down, put their colors
back when the PC starts before anybody has signed in.

Only fakes: no real service, registry, process or OpenRGB. The one socket is a server of this test's own on
127.0.0.1 (a port Windows picks), standing in for an OpenRGB that accepts and never answers.
"""

import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import app as app_module
from glowstage import lightsplan, lightsync, service, service_lights, servicelink, winsvc
from glowstage.devices import openrgb_dev
from glowstage.lightsync import LightsSync
from glowstage.service import Client, Requests
from tests.test_service import OWN_EXE, FakeAcl, FakeInstaller, FakeKeeper, FakeWatchdog, FakeWatchdogForHost, FakeWin, Tmp
from tests.test_service_winsvc import fake_dlls

ROOT = Path(__file__).resolve().parent.parent
RUNNER = Path(__file__).parent / "service_lights_runner.js"
BOARD, RAM = "Board@I2C: bus 0", "RAM@I2C: bus 1"


# ---- fakes: an OpenRGB with controllers on it ----------------------------------------------------------------

class FakeLed:
    def __init__(self, i):
        self.id = i


class FakeZone:
    def __init__(self, name, ids):
        self.name, self.leds, self.sent = name, [FakeLed(i) for i in ids], []
        self.leds_min = self.leds_max = len(ids)

    def set_colors(self, colors, fast=False):
        self.sent.append(list(colors))


class FakeController:
    """What the OpenRGB library gives for one controller (the parts Glowstage uses)."""

    def __init__(self, name, location, leds=4, zones=None, color=(7, 8, 9)):
        self.name, self.metadata = name, SimpleNamespace(vendor="", location=location)
        self.leds = [FakeLed(i) for i in range(leds)]
        self.colors = [SimpleNamespace(red=color[0], green=color[1], blue=color[2]) for _ in range(leds)]
        self.zones = zones or []
        self.type = SimpleNamespace(name="DRAM")
        self.data = SimpleNamespace(zones=self.zones)
        self.modes, self.sent = 0, []

    def set_custom_mode(self):
        self.modes += 1

    def set_colors(self, colors, fast=False):
        self.sent.append([(c.red, c.green, c.blue) if hasattr(c, "red") else tuple(c) for c in colors])


class FakeClient:
    def __init__(self, devices):
        self.devices, self.closed = devices, False

    def disconnect(self):
        self.closed = True


def plain(r, g, b):
    return (r, g, b)


def key(controller):
    return lightsplan.plan_key(controller.name, controller.metadata.location)


# ---- the plan --------------------------------------------------------------------------------------------------

class Validation(unittest.TestCase):
    GOOD = {"shutdown_off": ["Board@I2C: bus 0"], "boot": [{"key": "Board@I2C: bus 0", "colors": [[1, 2, 3], [4, 5, 6]]}]}

    def bad(self, plan, words=""):
        with self.assertRaisesRegex(lightsplan.PlanError, words):
            lightsplan.validate(plan)

    def test_a_good_plan_comes_out_as_it_went_in(self):
        self.assertEqual(lightsplan.validate(self.GOOD), self.GOOD)
        self.assertEqual(lightsplan.validate({}), {})
        self.assertEqual(lightsplan.validate({"shutdown_off": [], "boot": []}), {"shutdown_off": [], "boot": []})

    def test_what_comes_out_is_a_copy_made_of_plain_lists_and_ints(self):
        plan = {"boot": [{"key": "a", "colors": [[1, 2, 3]]}]}
        out = lightsplan.validate(plan)
        plan["boot"][0]["colors"][0][0] = 99
        self.assertEqual(out["boot"][0]["colors"], [[1, 2, 3]])

    def test_the_limits_are_exactly_64_controllers_and_2048_colors(self):
        lightsplan.validate({"shutdown_off": [f"k{i}" for i in range(64)]})
        self.bad({"shutdown_off": [f"k{i}" for i in range(65)]}, "at most 64")
        lightsplan.validate({"boot": [{"key": f"k{i}", "colors": [[0, 0, 0]]} for i in range(64)]})
        self.bad({"boot": [{"key": f"k{i}", "colors": [[0, 0, 0]]} for i in range(65)]}, "at most 64")
        lightsplan.validate({"boot": [{"key": "a", "colors": [[1, 1, 1]] * 2048}]})
        self.bad({"boot": [{"key": "a", "colors": [[1, 1, 1]] * 2049}]}, "1 to 2048")
        self.bad({"boot": [{"key": "a", "colors": []}]}, "1 to 2048")

    def test_the_biggest_valid_plan_is_more_than_the_pipe_takes_so_the_pipe_is_the_limit_of_the_whole_request(self):
        biggest = {"cmd": "lights_plan", "boot": [{"key": f"k{i}", "colors": [[255, 255, 255]] * 2048} for i in range(64)]}
        lightsplan.validate({k: v for k, v in biggest.items() if k != "cmd"})
        self.assertGreater(len(json.dumps(biggest, separators=(",", ":"))), service.MAX_REQUEST)

    def test_wrong_types_are_refused(self):
        for plan in (None, [], "plan", 5, [{"key": "a"}]):
            with self.subTest(plan=plan):
                self.bad(plan, "one JSON object")
        self.bad({"shutdown_off": "Board"}, "list")
        self.bad({"shutdown_off": {"a": 1}}, "list")
        self.bad({"shutdown_off": [5]}, "controller key")
        self.bad({"shutdown_off": [None]}, "controller key")
        self.bad({"boot": {"key": "a"}}, "list")
        self.bad({"boot": ["a"]}, "key.*colors")

    def test_wrong_shapes_are_refused(self):
        self.bad({"turn_off": []}, "no part called")
        self.bad({"boot": [{"key": "a"}]}, "key.*colors")
        self.bad({"boot": [{"colors": [[1, 1, 1]]}]}, "key.*colors")
        self.bad({"boot": [{"key": "a", "colors": [[1, 1, 1]], "extra": 1}]}, "key.*colors")
        self.bad({"boot": [{"key": "a", "colors": "red"}]}, "colors")
        self.bad({"boot": [{"key": "a", "colors": [[1, 1]]}]}, "red, green, blue")
        self.bad({"boot": [{"key": "a", "colors": [[1, 1, 1, 1]]}]}, "red, green, blue")
        self.bad({"boot": [{"key": "a", "colors": [{"r": 1, "g": 1, "b": 1}]}]}, "red, green, blue")
        self.bad({"boot": [{"key": "a", "colors": [(1, 1, 1)]}]}, "red, green, blue")      # (JSON has no tuples)

    def test_channels_are_whole_numbers_from_0_to_255(self):
        for value in (-1, 256, 1000, 1.5, 7.0, "7", None, True, False, [1]):
            with self.subTest(value=value):
                self.bad({"boot": [{"key": "a", "colors": [[value, 0, 0]]}]}, "0 to 255")
                self.bad({"boot": [{"key": "a", "colors": [[0, 0, value]]}]}, "0 to 255")
        lightsplan.validate({"boot": [{"key": "a", "colors": [[0, 255, 128]]}]})

    def test_keys_are_short_plain_strings_and_not_there_twice(self):
        self.bad({"shutdown_off": [""]}, "controller key")
        self.bad({"shutdown_off": ["x" * 513]}, "controller key")
        lightsplan.validate({"shutdown_off": ["x" * 512]})
        self.bad({"shutdown_off": ["a\x00b"]}, "controller key")
        self.bad({"shutdown_off": ["a\nb"]}, "controller key")
        self.bad({"shutdown_off": ["a", "a"]}, "twice")
        self.bad({"boot": [{"key": "a", "colors": [[0, 0, 0]]}, {"key": "a", "colors": [[1, 1, 1]]}]}, "twice")
        self.bad({"boot": [{"key": 5, "colors": [[0, 0, 0]]}]}, "controller key")

    def test_a_key_is_the_name_and_the_place_and_never_too_long_or_odd(self):
        self.assertEqual(lightsplan.plan_key("Board", "I2C: bus 0"), "Board@I2C: bus 0")
        self.assertEqual(lightsplan.plan_key("Board", "I2C: bus 0"), lightsplan.plan_key("Board", "I2C: bus 0"))
        self.assertNotEqual(lightsplan.plan_key("RAM", "I2C: 0x70"), lightsplan.plan_key("RAM", "I2C: 0x71"))   # (two sticks of RAM)
        long = lightsplan.plan_key("N" * 600, "L" * 600)
        self.assertLessEqual(len(long), lightsplan.MAX_KEY)
        self.assertEqual(long, lightsplan.plan_key("N" * 600, "L" * 600))
        self.assertNotEqual(long, lightsplan.plan_key("N" * 600, "L" * 599 + "X"))
        odd = lightsplan.plan_key("A\x00B\n", "C\x1f")
        self.assertEqual(odd, "A?B?@C?")
        lightsplan.validate({"shutdown_off": [long, odd]})

    def test_a_plan_over_the_limit_is_cut_down_to_what_fits(self):
        plan = {"boot": [{"key": f"k{i}", "colors": [[i % 256, 1, 2]] * 2048} for i in range(10)]}
        fitted = lightsplan.fit(plan, 20_000)
        self.assertLessEqual(len(json.dumps(fitted, separators=(",", ":"))), 20_000)
        lightsplan.validate(fitted)

    def test_a_whole_controller_of_one_color_is_one_color(self):
        self.assertEqual(lightsplan.uniform([(1, 2, 3)] * 50), [[1, 2, 3]])
        self.assertEqual(lightsplan.uniform([(1, 2, 3), (1, 2, 4)]), [[1, 2, 3], [1, 2, 4]])


class Store(Tmp):
    def store(self):
        return service_lights.PlanStore(self.root)

    def test_nothing_kept_is_an_empty_plan(self):
        self.assertEqual(self.store().load(), {"shutdown_off": [], "boot": []})

    def test_a_plan_is_kept_and_read_back(self):
        s = self.store()
        s.update(Validation.GOOD)
        self.assertEqual(self.store().load(), Validation.GOOD)
        self.assertEqual(json.loads((self.root / "lights-plan.json").read_text(encoding="utf-8")), Validation.GOOD)

    def test_it_is_written_whole_and_renamed_into_place(self):
        s = self.store()
        with mock.patch.object(service_lights.os, "replace", wraps=os.replace) as replace:
            s.update(Validation.GOOD)
        replace.assert_called_once()
        src, dst = replace.call_args.args
        self.assertEqual(Path(dst), self.root / "lights-plan.json")
        self.assertNotEqual(Path(src), Path(dst))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["lights-plan.json"])      # (no .tmp left)

    def test_a_failed_write_leaves_the_old_plan(self):
        s = self.store()
        s.update(Validation.GOOD)
        with mock.patch.object(service_lights.os, "replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            s.update({"shutdown_off": []})
        self.assertEqual(self.store().load(), Validation.GOOD)

    def test_a_part_that_is_left_out_stays_as_it_was(self):
        s = self.store()
        s.update(Validation.GOOD)
        s.update({"shutdown_off": []})
        self.assertEqual(self.store().load(), {"shutdown_off": [], "boot": Validation.GOOD["boot"]})
        s.update({"boot": []})
        self.assertEqual(self.store().load(), {"shutdown_off": [], "boot": []})

    def test_a_bad_plan_changes_nothing(self):
        s = self.store()
        s.update(Validation.GOOD)
        for bad in ({"boot": [{"key": "a", "colors": [[256, 0, 0]]}]}, {"shutdown_off": [1]}, {"x": 1}, None):
            with self.assertRaises(lightsplan.PlanError):
                s.update(bad)
        self.assertEqual(self.store().load(), Validation.GOOD)

    def test_the_same_plan_again_is_not_written_again(self):
        s = self.store()
        s.update(Validation.GOOD)
        with mock.patch.object(service_lights.os, "replace") as replace:
            s.update(Validation.GOOD)
        replace.assert_not_called()

    def test_a_file_that_is_not_a_plan_is_an_empty_plan_not_a_crash(self):
        path = self.root / "lights-plan.json"
        for text in ("not json", "[1]", '{"boot": [{"key": "a", "colors": [[999,0,0]]}]}', '{"boot": 5}', "\xff\xfe"):
            with self.subTest(text=text):
                path.write_bytes(text.encode("latin-1"))
                with self.assertLogs("glowstage.service_lights", "WARNING"):
                    self.assertEqual(self.store().load(), {"shutdown_off": [], "boot": []})
        path.write_bytes(b"x" * (service_lights.MAX_PLAN_FILE + 1))
        with self.assertLogs("glowstage.service_lights", "WARNING"):
            self.assertEqual(self.store().load(), {"shutdown_off": [], "boot": []})


class TheRequest(Tmp):
    def requests(self, lights=True):
        self.store = service_lights.PlanStore(self.root) if lights else None
        return Requests(FakeKeeper(), FakeInstaller(), FakeWatchdog(), OWN_EXE, lights=self.store)

    def ask(self, r, body):
        return json.loads(r.answer(json.dumps(body).encode(), Client(1234, 1)))

    def test_a_plan_is_kept(self):
        r = self.requests()
        reply = self.ask(r, {"cmd": "lights_plan", **Validation.GOOD})
        self.assertEqual(reply, {"ok": True})
        self.assertEqual(self.store.load(), Validation.GOOD)

    def test_a_plan_with_a_bad_part_is_refused_in_plain_words_and_nothing_is_kept(self):
        r = self.requests()
        reply = self.ask(r, {"cmd": "lights_plan", "boot": [{"key": "a", "colors": [[300, 0, 0]]}]})
        self.assertFalse(reply["ok"])
        self.assertIn("isn't a lights plan", reply["error"])
        self.assertIn("0 to 255", reply["error"])
        self.assertNotIn("Traceback", reply["error"])
        self.assertEqual(self.store.load(), {"shutdown_off": [], "boot": []})
        self.assertFalse(self.ask(r, {"cmd": "lights_plan", "shutdown_off": ["a"] * 70})["ok"])
        self.assertFalse(self.ask(r, {"cmd": "lights_plan", "cmd2": 1})["ok"])

    def test_an_empty_request_changes_nothing(self):
        r = self.requests()
        self.ask(r, {"cmd": "lights_plan", **Validation.GOOD})
        self.assertEqual(self.ask(r, {"cmd": "lights_plan"}), {"ok": True})
        self.assertEqual(self.store.load(), Validation.GOOD)

    def test_a_service_that_cannot_keep_one_says_so(self):
        reply = self.ask(self.requests(lights=False), {"cmd": "lights_plan", "shutdown_off": []})
        self.assertFalse(reply["ok"])

    def test_a_disk_that_fails_is_an_error_for_the_client_not_a_crash(self):
        r = self.requests()
        with mock.patch.object(service_lights.os, "replace", side_effect=OSError("disk full")), \
                self.assertLogs("glowstage.service", "ERROR"):
            reply = self.ask(r, {"cmd": "lights_plan", **Validation.GOOD})
        self.assertFalse(reply["ok"])
        self.assertNotIn("disk full", reply["error"])


# ---- the app builds it -----------------------------------------------------------------------------------------

class FakeManager:
    def __init__(self, lights, settings=None, left=()):
        self.devices = {d.id: d for d in lights}
        self.config = {"settings": {"pc_lights_off_at_shutdown": True, "room_lights_off_at_shutdown": True,
                                    "lights_on_at_startup": True, **(settings or {})}}
        self.left = set(left)

    def left_alone_ids(self):
        return set(self.left)


def lights_of(controller, zones=None):
    """The light(s) Glowstage makes of a controller: one, or one per list of zone names."""
    openrgb_dev._load_openrgb()
    provider = SimpleNamespace(lock=threading.RLock())
    k = "openrgb:" + controller.name
    if zones is None:
        return [openrgb_dev.OpenRGBDevice(provider, k, controller)]
    return [openrgb_dev.OpenRGBZoneDevice(provider, f"{k}#{names[0]}", k, controller, names, names[0]) for names in zones]


def lit(light, color):
    light._fill(color)
    return light


class Building(unittest.TestCase):
    def setUp(self):
        self.board = FakeController("Board", "I2C: bus 0", leds=4)
        self.ram = FakeController("RAM", "I2C: bus 1", leds=3)

    def two_lights(self, **kw):
        return FakeManager([lit(lights_of(self.board)[0], (10, 20, 30)), lit(lights_of(self.ram)[0], (200, 100, 0))], **kw)

    def test_the_shutdown_list_has_the_controllers_and_no_colors_while_the_app_runs(self):
        plan = lightsplan.build(self.two_lights())
        self.assertEqual(plan, {"shutdown_off": sorted([key(self.board), key(self.ram)])})
        lightsplan.validate(plan)

    def test_at_the_end_the_colors_come_with_it_one_color_for_a_light_of_one_color(self):
        plan = lightsplan.build(self.two_lights(), final=True)
        self.assertEqual(plan["boot"], [{"key": key(self.board), "colors": [[10, 20, 30]]},
                                        {"key": key(self.ram), "colors": [[200, 100, 0]]}])
        lightsplan.validate(plan)

    def test_a_light_of_many_colors_keeps_one_per_led(self):
        light = lights_of(self.board)[0]
        light.send_frame([(1, 0, 0), (0, 1, 0), (0, 0, 1), (9, 9, 9)])
        plan = lightsplan.build(FakeManager([light]), final=True)
        self.assertEqual(plan["boot"], [{"key": key(self.board), "colors": [[1, 0, 0], [0, 1, 0], [0, 0, 1], [9, 9, 9]]}])

    def test_the_colors_of_the_zones_of_a_controller_are_put_together_in_the_controllers_own_order(self):
        zones = [FakeZone("ARGB 1", [0, 1]), FakeZone("ARGB 2", [2, 3])]
        self.board.zones[:] = zones
        a, b = lights_of(self.board, [["ARGB 1"], ["ARGB 2"]])
        a.send_frame([(1, 1, 1), (2, 2, 2)])
        b.send_frame([(3, 3, 3), (4, 4, 4)])
        plan = lightsplan.build(FakeManager([b, a]), final=True)        # (whatever order the lights come in)
        self.assertEqual(plan["boot"], [{"key": key(self.board), "colors": [[1, 1, 1], [2, 2, 2], [3, 3, 3], [4, 4, 4]]}])
        self.assertEqual(plan["shutdown_off"], [key(self.board)])       # (two lights, one controller)

    def test_an_led_no_light_drives_keeps_the_color_openrgb_showed(self):
        self.board.zones[:] = [FakeZone("ARGB 1", [0, 1]), FakeZone("Onboard", [2, 3])]
        (only,) = lights_of(self.board, [["ARGB 1"]])
        only.send_frame([(5, 5, 5), (6, 6, 6)])
        plan = lightsplan.build(FakeManager([only]), final=True)
        self.assertEqual(plan["boot"][0]["colors"], [[5, 5, 5], [6, 6, 6], [7, 8, 9], [7, 8, 9]])

    def test_the_pc_setting_off_means_an_empty_shutdown_list(self):
        plan = lightsplan.build(self.two_lights(settings={"pc_lights_off_at_shutdown": False}), final=True)
        self.assertEqual(plan["shutdown_off"], [])
        self.assertEqual(len(plan["boot"]), 2)

    def test_the_startup_setting_off_means_no_boot_colors_even_at_the_end(self):
        plan = lightsplan.build(self.two_lights(settings={"lights_on_at_startup": False}), final=True)
        self.assertEqual(plan["boot"], [])
        self.assertEqual(len(plan["shutdown_off"]), 2)

    def test_the_room_setting_has_nothing_to_do_with_the_pc_plan(self):
        a = lightsplan.build(self.two_lights(settings={"room_lights_off_at_shutdown": False}), final=True)
        b = lightsplan.build(self.two_lights(), final=True)
        self.assertEqual(a, b)

    def test_lights_you_leave_alone_are_in_neither_list(self):
        mgr = self.two_lights(left=["openrgb:Board"])
        plan = lightsplan.build(mgr, final=True)
        self.assertEqual(plan["shutdown_off"], [key(self.ram)])
        self.assertEqual([e["key"] for e in plan["boot"]], [key(self.ram)])

    def test_a_controller_with_one_light_left_alone_is_left_alone_whole(self):
        self.board.zones[:] = [FakeZone("ARGB 1", [0, 1]), FakeZone("Onboard", [2, 3])]
        a, b = lights_of(self.board, [["ARGB 1"], ["Onboard"]])
        a.send_frame([(1, 1, 1)] * 2)
        b.send_frame([(2, 2, 2)] * 2)
        plan = lightsplan.build(FakeManager([a, b], left=[b.id]), final=True)
        self.assertEqual(plan["shutdown_off"], [])
        self.assertEqual(plan["boot"], [])

    def test_a_controller_that_is_offline_is_not_planned(self):
        mgr = self.two_lights()
        mgr.devices["openrgb:RAM"].online = False
        self.assertEqual(lightsplan.build(mgr, final=True)["shutdown_off"], [key(self.board)])

    def test_lights_that_were_off_stay_off_at_boot(self):
        mgr = FakeManager([lit(lights_of(self.board)[0], (0, 0, 0)), lit(lights_of(self.ram)[0], (1, 2, 3))])
        plan = lightsplan.build(mgr, final=True)
        self.assertEqual([e["key"] for e in plan["boot"]], [key(self.ram)])
        self.assertEqual(len(plan["shutdown_off"]), 2)
        everything_off = FakeManager([lit(lights_of(self.board)[0], (0, 0, 0))])
        self.assertEqual(lightsplan.build(everything_off, final=True)["boot"], [])      # (known, and all dark: the old colors go)

    def test_what_is_not_known_is_left_out_not_emptied(self):
        never_lit = FakeManager([lights_of(self.board)[0]])
        plan = lightsplan.build(never_lit, final=True)
        self.assertNotIn("boot", plan)                       # (the service keeps the colors it has)
        self.assertEqual(plan["shutdown_off"], [key(self.board)])
        nothing = lightsplan.build(FakeManager([]), final=True)
        self.assertEqual(nothing, {})                         # (OpenRGB isn't there: say nothing, wipe nothing)
        self.assertEqual(lightsplan.build(FakeManager([], settings={"pc_lights_off_at_shutdown": False}))["shutdown_off"], [])

    def test_a_hardware_effect_has_no_colors_to_put_back(self):
        light = lit(lights_of(self.board)[0], (1, 2, 3))
        light._last_colors = None           # (what show_native leaves)
        plan = lightsplan.build(FakeManager([light]), final=True)
        self.assertNotIn("boot", plan)

    def test_a_zone_that_changed_size_is_not_trusted(self):
        light = lit(lights_of(self.board)[0], (1, 2, 3))
        self.board.leds.append(FakeLed(4))
        self.assertNotIn("boot", lightsplan.build(FakeManager([light]), final=True))

    def test_lights_that_are_not_openrgb_are_not_in_it(self):
        other = SimpleNamespace(id="hue:1", online=True)
        plan = lightsplan.build(FakeManager([lit(lights_of(self.board)[0], (1, 2, 3)), other]), final=True)
        self.assertEqual(plan["shutdown_off"], [key(self.board)])

    def test_a_plan_is_always_one_the_service_takes(self):
        big = FakeController("Strip", "USB", leds=2000)
        light = lights_of(big)[0]
        light.send_frame([(i % 256, 1, 2) for i in range(2000)])
        many = [lights_of(FakeController(f"C{i}", "L", leds=1500))[0] for i in range(40)]
        for m in many:
            m.send_frame([(i % 256, 3, 4) for i in range(1500)])
        plan = lightsplan.build(FakeManager([light, *many]), final=True)
        lightsplan.validate(plan)
        self.assertLessEqual(len(json.dumps({"cmd": "lights_plan", **plan}, separators=(",", ":"))), service.MAX_REQUEST)

    def test_the_light_remembers_what_it_was_last_sent(self):
        light = lights_of(self.board)[0]
        self.assertIsNone(light._last_colors)
        light.show_color((10, 20, 30), SimpleNamespace(brightness=50))
        self.assertEqual(light._last_colors, [(5, 10, 15)] * 4)
        light.begin_stream(None)
        light.send_frame([(1, 1, 1)] * 4)
        self.assertEqual(light._last_colors, [(1, 1, 1)] * 4)
        light.send_frame([(2, 2, 2)])           # (a frame of the wrong size isn't sent: it isn't remembered)
        self.assertEqual(light._last_colors, [(1, 1, 1)] * 4)


# ---- the app sends it ------------------------------------------------------------------------------------------

class Syncing(unittest.TestCase):
    def setUp(self):
        self.board = FakeController("Board", "I2C: bus 0", leds=2)
        self.light = lit(lights_of(self.board)[0], (1, 2, 3))
        self.mgr = FakeManager([self.light])
        self.sent, self.up, self.now = [], True, [1000.0]
        self.ok = True
        self.sync = LightsSync(self.mgr, enabled=lambda: True, available=lambda: self.up, send=self.send, clock=lambda: self.now[0])

    def send(self, plan):
        self.sent.append(json.loads(json.dumps(plan)))
        return self.ok

    def settle(self, sync=None):
        sync = sync or self.sync
        end = time.monotonic() + 5
        while sync._worker is not None and sync._worker.is_alive() and time.monotonic() < end:
            time.sleep(0.005)

    def test_a_change_goes_to_the_service_without_colors(self):
        self.sync.changed()
        self.settle()
        self.assertEqual(self.sent, [{"shutdown_off": [key(self.board)]}])

    def test_the_same_plan_is_not_sent_twice(self):
        for _ in range(3):
            self.sync.changed()
            self.settle()
        self.assertEqual(len(self.sent), 1)
        self.light.send_frame([(9, 9, 9)] * 2)         # (the colors change all the time: not a reason)
        self.sync.changed()
        self.settle()
        self.assertEqual(len(self.sent), 1)

    def test_each_of_the_three_settings_and_the_lights_left_alone_send_it_again(self):
        self.sync.changed()
        self.settle()
        for name in ("pc_lights_off_at_shutdown", "lights_on_at_startup", "room_lights_off_at_shutdown"):
            with self.subTest(name):
                before = len(self.sent)
                self.mgr.config["settings"][name] = not self.mgr.config["settings"][name]
                self.sync.changed()
                self.settle()
                self.assertEqual(len(self.sent), before + 1)
        self.mgr.config["settings"]["pc_lights_off_at_shutdown"] = True
        self.sync.changed()
        self.settle()
        before = len(self.sent)
        self.mgr.left.add(self.light.id)
        self.sync.changed()
        self.settle()
        self.assertEqual(len(self.sent), before + 1)
        self.assertEqual(self.sent[-1]["shutdown_off"], [])
        self.mgr.left.clear()
        self.sync.changed()
        self.settle()
        self.assertEqual(self.sent[-1]["shutdown_off"], [key(self.board)])

    def test_with_the_startup_setting_off_the_service_is_told_no_colors(self):
        self.mgr.config["settings"]["lights_on_at_startup"] = False
        self.sync.changed()
        self.settle()
        self.assertEqual(self.sent[-1]["boot"], [])

    def test_nothing_is_sent_without_the_service_or_for_a_copy_that_isnt_the_app(self):
        self.up = False
        self.sync.changed()
        self.settle()
        self.assertEqual(self.sent, [])
        off = LightsSync(self.mgr, enabled=lambda: False, available=lambda: True, send=self.send)
        off.changed()
        self.assertIsNone(off.final())
        self.assertEqual(self.sent, [])

    def test_it_never_waits_for_the_service(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        sync = LightsSync(self.mgr, enabled=lambda: True, available=lambda: True, send=lambda plan: gate.wait(10) or True)
        t0 = time.monotonic()
        sync.changed()
        sync.changed()
        self.assertLess(time.monotonic() - t0, 1.0)
        gate.set()

    def test_a_refused_plan_is_tried_again_after_half_a_minute_not_at_once(self):
        self.ok = False
        with self.assertNoLogs("glowstage.lightsync", "ERROR"):
            self.sync.changed()
            self.settle()
            self.sync.changed()
            self.settle()
        self.assertEqual(len(self.sent), 1)
        self.now[0] += lightsync.RETRY_AFTER + 1
        self.ok = True
        self.sync.changed()
        self.settle()
        self.assertEqual(len(self.sent), 2)
        self.sync.changed()
        self.settle()
        self.assertEqual(len(self.sent), 2)

    def test_an_error_in_sending_is_logged_not_raised(self):
        def boom(plan):
            raise RuntimeError("pipe on fire")
        sync = LightsSync(self.mgr, enabled=lambda: True, available=lambda: True, send=boom, clock=lambda: 5.0)
        with self.assertLogs("glowstage.lightsync", "ERROR"):
            sync.changed()
            self.settle(sync)

    def test_the_final_plan_has_the_colors_and_after_it_nothing_more_goes(self):
        t = self.sync.final()
        t.join(5)
        self.assertEqual(self.sent, [{"shutdown_off": [key(self.board)], "boot": [{"key": key(self.board), "colors": [[1, 2, 3]]}]}])
        self.light._fill((0, 0, 0))                      # (the lights go off ...)
        self.mgr.config["settings"]["pc_lights_off_at_shutdown"] = False
        self.sync.changed()
        self.settle()
        self.assertEqual(len(self.sent), 1)              # (... and that is not what the PC starts with)
        self.assertIsNone(self.sync.final() and None)

    def test_a_shutdown_that_was_called_off_lets_it_send_again(self):
        self.sync.final().join(5)
        self.sync.thaw()
        self.sync.changed()
        self.settle()
        self.assertEqual(len(self.sent), 2)

    def test_the_plan_is_made_on_the_callers_thread_before_the_send_thread_starts(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        got = []
        sync = LightsSync(self.mgr, enabled=lambda: True, available=lambda: True, send=lambda p: got.append(p) or gate.wait(10) or True)
        t = sync.final()
        self.light._fill((0, 0, 0))                      # (the lights go off while the send waits)
        gate.set()
        t.join(5)
        self.assertEqual(got[0]["boot"][0]["colors"], [[1, 2, 3]])


class TheApp(unittest.TestCase):
    """What App does with it: the order of things when it quits and when Windows shuts down."""

    def setUp(self):
        self.events = []
        self.board = FakeController("Board", "I2C: bus 0", leds=2)
        self.light = lit(lights_of(self.board)[0], (1, 2, 3))
        self.mgr = FakeManager([self.light])
        self.mgr.lights_off_now = lambda pc=True, room=True: (self.events.append(("lights off", pc)), self.light._fill((0, 0, 0)))
        for patch in (mock.patch.object(app_module, "FROZEN", True),
                      mock.patch.object(servicelink, "available", return_value=True),
                      mock.patch.object(servicelink, "bye", side_effect=lambda: self.events.append(("bye",)) or True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.app = app_module.App.__new__(app_module.App)
        self.app._quitting = False
        self.app._said_bye = False
        self.app._windows_shutdown = False
        self.app.window = None
        self.app.manager = self.mgr
        self.app.lightsync = LightsSync(self.mgr, enabled=lambda: True, available=lambda: True,
                                        send=lambda plan: self.events.append(("plan", plan)) or True)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def plans(self):
        return [e[1] for e in self.events if e[0] == "plan"]

    def test_quitting_sends_the_plan_with_the_colors_next_to_the_bye(self):
        self.app.quit()
        self.assertEqual(sorted(e[0] for e in self.events), ["bye", "plan"])
        self.assertEqual(self.plans()[0]["boot"], [{"key": key(self.board), "colors": [[1, 2, 3]]}])

    def test_windows_shutting_down_sends_it_before_the_apps_own_lights_go_off(self):
        self.app.config = mock.MagicMock()
        self.app.config.__getitem__.return_value = {"pc_lights_off_at_shutdown": True, "room_lights_off_at_shutdown": False}
        with mock.patch.object(app_module, "APP_DIR", Path(self.tmp.name)):
            self.app._on_windows_shutdown()
        names = [e[0] for e in self.events]
        self.assertIn("plan", names)
        self.assertLess(names.index("plan"), names.index("lights off"))
        self.assertLess(names.index("bye"), names.index("lights off"))
        self.assertEqual(self.plans()[0]["boot"][0]["colors"], [[1, 2, 3]])         # (the real last colors, not black)
        self.assertEqual(self.plans()[0]["shutdown_off"], [key(self.board)])

    def test_the_plan_goes_once(self):
        self.app.quit()
        self.app.quit()
        self.app._say_bye()
        self.assertEqual(len(self.plans()), 1)

    def test_without_the_service_there_is_no_plan(self):
        with mock.patch.object(servicelink, "available", return_value=False):
            self.app.quit()
        self.assertEqual(self.events, [])

    def test_a_slow_service_holds_the_quit_up_only_for_a_moment(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.app.lightsync = LightsSync(self.mgr, enabled=lambda: True, available=lambda: True, send=lambda plan: gate.wait(30) or True)
        t0 = time.monotonic()
        with mock.patch.object(servicelink, "bye", side_effect=lambda: gate.wait(30) or True):
            self.app.quit()
        self.assertLess(time.monotonic() - t0, 6)
        gate.set()

    def test_a_shutdown_that_was_called_off_sends_plans_again(self):
        self.app.manager = mock.MagicMock()
        self.app._say_bye()
        self.app._on_shutdown_cancelled()
        self.assertFalse(self.app.lightsync._frozen)

    def test_every_change_in_the_app_asks_the_plan_whether_it_changed(self):
        app = self.app
        app.hotkeys, app.tray, app.config = mock.MagicMock(), mock.MagicMock(), mock.MagicMock()
        app._preset_names = ()
        app.manager = mock.MagicMock()
        app.lightsync = mock.MagicMock()
        app._on_change()
        app.lightsync.changed.assert_called_once_with()

    def test_the_app_makes_one_and_a_copy_made_without_init_has_none(self):
        self.assertIsNone(app_module.App.lightsync)
        src = (ROOT / "glowstage" / "app.py").read_text(encoding="utf-8")
        self.assertIn("self.lightsync = LightsSync(self.manager)", src)


class TheLink(unittest.TestCase):
    def test_the_command_is_the_plan_with_its_name(self):
        seen = []
        with mock.patch.object(servicelink, "_request", lambda cmd, t: seen.append((cmd, t)) or {"ok": True}):
            self.assertTrue(servicelink.lights_plan({"shutdown_off": ["a"], "boot": []}))
        self.assertEqual(seen, [({"cmd": "lights_plan", "shutdown_off": ["a"], "boot": []}, servicelink.QUICK)])

    def test_it_waits_no_longer_than_the_other_quick_requests(self):
        self.assertEqual(servicelink.QUICK, 3.0)

    def test_what_is_not_a_plan_is_not_sent(self):
        with mock.patch.object(servicelink, "_request") as req, self.assertLogs("glowstage.servicelink", "WARNING"):
            self.assertFalse(servicelink.lights_plan(None))
            self.assertFalse(servicelink.lights_plan({"cmd": "openrgb_stop"}))
        req.assert_not_called()

    def test_a_service_that_says_no_is_a_false_not_an_error(self):
        with mock.patch.object(servicelink, "_request", return_value=None):
            self.assertFalse(servicelink.lights_plan({"shutdown_off": []}))


# ---- the service switches lights off at shutdown -----------------------------------------------------------------

class KeeperAt:
    """The service's own OpenRGB: running on `port` (None: not running), installed or not."""

    def __init__(self, port=6999, installed=True):
        self.port, self._installed, self.started, self.stopped = port, installed, [], 0

    def status(self):
        return {"installed": self._installed, "running": self.port is not None, "port": self.port}

    def installed(self):
        return self._installed

    def start(self, port):
        self.started.append(port)
        self.port = port
        return port

    def stop(self):
        self.stopped += 1


class OpenRgbAt:
    """A connect() that gives a client with these controllers, and notes the ports it was asked for."""

    def __init__(self, controllers, fail=None, hold=None):
        self.controllers, self.fail, self.hold, self.ports, self.clients = controllers, fail, hold, [], []

    def __call__(self, port, timeout=1.0):
        self.ports.append(port)
        if self.hold is not None:
            self.hold.wait(30)
        if self.fail:
            raise self.fail
        client = FakeClient(self.controllers)
        self.clients.append(client)
        return client


def make_service(root, keeper, lights_plan=None, win=None, **parts):
    win = win or FakeWin()
    svc = service.Service(root / "Service", r"\\.\pipe\Glowstage.Test.None", root, win=win, own_exe=OWN_EXE,
                          keeper=keeper, installer=FakeInstaller(), watchdog=FakeWatchdogForHost(), **parts)
    (root / "Service").mkdir(parents=True, exist_ok=True)
    if lights_plan is not None:
        service_lights.PlanStore(root / "Service").update(lights_plan)
    return svc


class AtShutdown(Tmp):
    def setUp(self):
        super().setUp()
        self.board = FakeController("Board", "I2C: bus 0", leds=4)
        self.ram = FakeController("RAM", "I2C: bus 1", leds=2)
        self.rgb = OpenRgbAt([self.board, self.ram])
        self.io = {"lights_io": {"connect": self.rgb, "color": plain}}

    def service(self, keys, keeper=None, io=None, **parts):
        self.keeper = keeper or KeeperAt()
        svc = make_service(self.root, self.keeper, {"shutdown_off": keys, "boot": []}, **{**self.io, **(io or {}), **parts})
        with self.assertLogs("glowstage.service", "ERROR"):          # (the pipe name is taken in these tests)
            svc.start()
        return svc

    def test_preshutdown_switches_the_listed_controllers_off_on_the_port_of_the_services_openrgb(self):
        svc = self.service([key(self.board)])
        svc.windows_shutting_down()
        svc.stop()
        self.assertEqual(self.rgb.ports, [6999])
        self.assertEqual((self.board.modes, self.board.sent), (1, [[(0, 0, 0)] * 4]))
        self.assertEqual(self.ram.sent, [])                        # (not listed: not touched)
        self.assertTrue(self.rgb.clients[0].closed)

    def test_every_listed_controller_and_only_those(self):
        svc = self.service([key(self.board), key(self.ram), "Gone@nowhere"])
        svc.windows_shutting_down()
        svc.stop()
        self.assertEqual(self.board.sent, [[(0, 0, 0)] * 4])
        self.assertEqual(self.ram.sent, [[(0, 0, 0)] * 2])

    def test_a_plain_stop_leaves_the_lights_alone(self):
        svc = self.service([key(self.board)])
        svc.stop()                                                 # (an update, a restart: the lights stay)
        self.assertEqual(self.rgb.ports, [])
        self.assertEqual(self.board.sent, [])

    def test_an_empty_list_or_no_plan_connects_to_nothing(self):
        svc = self.service([])
        svc.windows_shutting_down()
        svc.stop()
        self.assertEqual(self.rgb.ports, [])
        svc = make_service(self.root / "other", KeeperAt(), None, **self.io)
        svc.windows_shutting_down()
        svc.stop()
        self.assertEqual(self.rgb.ports, [])

    def test_without_the_services_openrgb_running_it_connects_to_nothing(self):
        svc = self.service([key(self.board)], keeper=KeeperAt(port=None))
        svc.windows_shutting_down()
        svc.stop()
        self.assertEqual(self.rgb.ports, [])

    def test_the_host_does_it_for_preshutdown_and_not_for_stop(self):
        for control, expect in ((winsvc.SERVICE_CONTROL_PRESHUTDOWN, [(0, 0, 0)] * 4), (winsvc.SERVICE_CONTROL_STOP, None)):
            with self.subTest(control=control):
                self.board.sent.clear()
                svc = self.service([key(self.board)])
                host = service.Host(svc, FakeWin(), logging_setup=lambda d: None)
                self.assertEqual(host.on_control(control, 0, None), winsvc.NO_ERROR)
                self.assertTrue(host.stopping.is_set())
                svc.stop()
                self.assertEqual(self.board.sent, [expect] if expect else [])

    def test_an_openrgb_that_is_gone_does_not_hang_or_fail_the_shutdown(self):
        for error in (ConnectionRefusedError("nothing listens"), OSError("reset"), TimeoutError("slow"), RuntimeError("odd")):
            with self.subTest(error=error):
                self.rgb.fail = error
                svc = self.service([key(self.board)])
                svc.windows_shutting_down()
                t0 = time.monotonic()
                with self.assertLogs("glowstage.service_lights", "WARNING"):
                    svc.stop()
                self.assertLess(time.monotonic() - t0, 2.0)
                self.assertEqual(svc.pipe is not None, True)

    def test_an_openrgb_that_does_not_answer_costs_the_budget_and_no_more(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.rgb.hold = gate
        svc = self.service([key(self.board)], io={"lights_off": {"budget": 0.4}})
        svc.windows_shutting_down()
        t0 = time.monotonic()
        with self.assertLogs("glowstage.service_lights", "WARNING"):
            svc.stop()
        took = time.monotonic() - t0
        self.assertGreaterEqual(took, 0.35)
        self.assertLess(took, 2.0)
        self.assertEqual(svc.watchdog.shutdown, True)

    def test_a_controller_that_breaks_does_not_stop_the_others(self):
        self.board.set_colors = lambda *a, **k: (_ for _ in ()).throw(OSError("device error"))
        svc = self.service([key(self.board), key(self.ram)])
        svc.windows_shutting_down()
        with self.assertLogs("glowstage.service_lights", "WARNING"):
            svc.stop()
        self.assertEqual(self.ram.sent, [[(0, 0, 0)] * 2])
        self.assertTrue(self.rgb.clients[0].closed)

    def test_the_default_budget_is_three_seconds(self):
        self.assertEqual(service_lights.SHUTDOWN_BUDGET, 3.0)
        self.assertEqual(service_lights.BOOT_WAIT, 60.0)

    def test_only_the_local_machine_is_asked(self):
        self.assertEqual(service_lights.HOST, "127.0.0.1")
        seen = []
        fake = SimpleNamespace(OpenRGBClient=lambda host, port, name, protocol_version=None: seen.append((host, port, name, protocol_version))
                               or SimpleNamespace(comms=SimpleNamespace(sock=SimpleNamespace(settimeout=lambda t: seen.append(("timeout", t))))))
        with mock.patch.dict("sys.modules", {"openrgb": fake}):
            service_lights.connect(7001)
        self.assertEqual(seen[0], ("127.0.0.1", 7001, "Glowstage Service", 3))
        self.assertEqual(seen[1], ("timeout", 1.0))

    def test_a_real_socket_that_accepts_and_says_nothing_cannot_hold_the_shutdown(self):
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(5)
        self.addCleanup(srv.close)
        warnings.simplefilter("ignore", ResourceWarning)        # (the library's socket of the thread that is left behind)
        kept = []

        def accept():
            try:
                while True:
                    kept.append(srv.accept()[0])
            except OSError:
                pass
        threading.Thread(target=accept, daemon=True).start()
        self.addCleanup(lambda: [c.close() for c in kept])
        port = srv.getsockname()[1]
        t0 = time.monotonic()
        with self.assertLogs("glowstage.service_lights", "WARNING"):
            ok = service_lights.switch_off(["Board@x"], port, budget=0.5)
        self.assertFalse(ok)
        self.assertLess(time.monotonic() - t0, 2.0)

    def test_a_port_nobody_listens_on_is_a_quick_failure(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        t0 = time.monotonic()
        with self.assertLogs("glowstage.service_lights", "WARNING"):
            self.assertFalse(service_lights.switch_off(["Board@x"], port, budget=3.0))
        self.assertLess(time.monotonic() - t0, 3.0)


# ---- the service puts the lights back at boot ----------------------------------------------------------------------

class AtBoot(Tmp):
    PLAN = None

    def setUp(self):
        super().setUp()
        self.board = FakeController("Board", "I2C: bus 0", leds=4)
        self.ram = FakeController("RAM", "I2C: bus 1", leds=2)
        self.rgb = OpenRgbAt([self.board, self.ram])
        self.signed_in = False
        self.win = FakeWin()
        self.win.any_session_signed_in = lambda: self.signed_in
        self.plan = {"shutdown_off": [], "boot": [{"key": key(self.board), "colors": [[1, 2, 3]]},
                                                   {"key": key(self.ram), "colors": [[4, 5, 6], [7, 8, 9]]}]}

    def start(self, plan=None, keeper=None, win=None, **boot):
        self.keeper = keeper or KeeperAt(port=None)
        io = {"lights_io": {"connect": self.rgb, "color": plain}, "lights_boot": {"wait": 3.0, "every": 0.01, **boot}}
        svc = make_service(self.root, self.keeper, self.plan if plan is None else plan, win=win or self.win, **io)
        self.addCleanup(svc.stop)
        with self.assertLogs("glowstage.service", "ERROR"):
            svc.start()
        return svc

    def wait(self, svc):
        if svc._boot_thread is not None:
            svc._boot_thread.join(10)
            self.assertFalse(svc._boot_thread.is_alive())

    def test_nobody_signed_in_and_openrgb_installed_the_colors_go_on(self):
        svc = self.start()
        self.wait(svc)
        self.assertEqual(self.keeper.started and len(self.keeper.started), 1)
        self.assertEqual(self.rgb.ports[0], self.keeper.started[0])
        self.assertEqual((self.board.modes, self.board.sent), (1, [[(1, 2, 3)] * 4]))              # (one color: all its LEDs)
        self.assertEqual(self.ram.sent, [[(4, 5, 6), (7, 8, 9)]])                                  # (one per LED)

    def test_somebody_signed_in_the_lights_are_left_alone(self):
        self.signed_in = True
        svc = self.start()
        self.assertIsNone(svc._boot_thread)
        self.assertEqual((self.keeper.started, self.rgb.ports, self.board.sent), ([], [], []))

    def test_a_service_restart_while_somebody_is_signed_in_does_nothing_even_with_a_plan(self):
        self.signed_in = True
        with self.assertLogs("glowstage.service", "INFO") as logs:
            svc = make_service(self.root, KeeperAt(), self.plan, win=self.win, lights_io={"connect": self.rgb, "color": plain})
            svc.start()
        self.assertTrue(any("somebody is signed in" in line for line in logs.output))
        self.assertEqual(self.rgb.ports, [])

    def test_a_copy_of_openrgb_that_is_not_there_is_never_downloaded_at_boot(self):
        keeper = KeeperAt(port=None, installed=False)
        svc = self.start(keeper=keeper)
        self.assertIsNone(svc._boot_thread)
        self.assertEqual((keeper.started, self.rgb.ports), ([], []))

    def test_with_the_real_keeper_an_uninstalled_copy_is_not_fetched(self):
        fetched = []
        keeper = service.OpenRgbKeeper(self.root / "OpenRGB", self.root / "Service", fetch=lambda p: fetched.append(p),
                                       processes=lambda: [], launch=lambda *a: None)
        svc = self.start(keeper=keeper)
        self.assertIsNone(svc._boot_thread)
        self.assertEqual(fetched, [])

    def test_no_boot_colors_no_openrgb(self):
        for plan in ({"shutdown_off": ["a"], "boot": []}, None):
            with self.subTest(plan=plan):
                keeper = KeeperAt(port=None)
                svc = make_service(self.root / ("x" if plan else "y"), keeper, plan, win=self.win, lights_io={"connect": self.rgb})
                (self.root / ("x" if plan else "y") / "Service").mkdir(parents=True, exist_ok=True)
                with self.assertLogs("glowstage.service", "ERROR"):
                    svc.start()
                self.assertIsNone(svc._boot_thread)
                self.assertEqual(keeper.started, [])

    def test_the_service_runs_at_once_while_the_lights_wait_for_openrgb(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.rgb.hold = gate
        t0 = time.monotonic()
        svc = self.start()
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertTrue(svc._boot_thread.is_alive())
        self.assertEqual(svc._boot_thread.daemon, True)
        gate.set()
        self.wait(svc)

    def test_the_host_reports_running_without_waiting_for_the_lights(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.rgb.hold = gate
        io = {"lights_io": {"connect": self.rgb, "color": plain}, "lights_boot": {"wait": 3.0, "every": 0.01}}
        acl = FakeAcl()
        self.win.owner_sid, self.win.set_protected_dacl = acl.owner_sid, acl.set_protected_dacl
        svc = make_service(self.root, KeeperAt(port=None), self.plan, win=self.win, **io)
        host = service.Host(svc, self.win, logging_setup=lambda d: None)
        t = threading.Thread(target=host.service_main, args=([],), daemon=True)
        with self.assertLogs("glowstage.service", "ERROR"):
            t.start()
            end = time.monotonic() + 5
            while not any(c[0] == winsvc.SERVICE_RUNNING for c in self.win.status.calls) and time.monotonic() < end:
                time.sleep(0.01)
        self.assertTrue(any(c[0] == winsvc.SERVICE_RUNNING for c in self.win.status.calls))
        host.on_control(winsvc.SERVICE_CONTROL_STOP, 0, None)
        gate.set()
        t.join(10)
        if svc._boot_thread is not None:            # (it may still be writing in the folder the test is about to remove)
            svc._boot_thread.join(10)

    def test_a_controller_that_is_not_there_is_skipped_and_the_others_get_their_colors(self):
        self.plan["boot"].insert(0, {"key": "Ghost@nowhere", "colors": [[9, 9, 9]]})
        svc = self.start(wait=0.6)
        self.wait(svc)
        self.assertEqual(self.board.sent, [[(1, 2, 3)] * 4])
        self.assertEqual(self.ram.sent, [[(4, 5, 6), (7, 8, 9)]])

    def test_a_controller_whose_leds_changed_is_not_given_the_wrong_colors(self):
        self.plan["boot"][1]["colors"] = [[1, 1, 1]] * 5      # (five colors for a controller of two LEDs)
        svc = self.start()
        self.wait(svc)
        self.assertEqual(self.ram.sent, [])
        self.assertEqual(self.board.sent, [[(1, 2, 3)] * 4])

    def test_openrgb_that_is_still_starting_is_waited_for(self):
        attempts = []
        real = self.rgb

        def slow_start(port, timeout=1.0):
            attempts.append(port)
            if len(attempts) < 3:
                raise ConnectionRefusedError("not yet")
            if len(attempts) == 3:
                return FakeClient([])                      # (the server is up, the lights aren't found yet)
            return real(port)
        self.rgb = slow_start
        svc = make_service(self.root, KeeperAt(port=None), self.plan, win=self.win,
                           lights_io={"connect": slow_start, "color": plain}, lights_boot={"wait": 5.0, "every": 0.01})
        self.addCleanup(svc.stop)
        with self.assertLogs("glowstage.service", "ERROR"):
            svc.start()
        svc._boot_thread.join(10)
        self.assertGreaterEqual(len(attempts), 4)
        self.assertEqual(self.board.sent, [[(1, 2, 3)] * 4])

    def test_the_wait_has_an_end(self):
        self.rgb.fail = ConnectionRefusedError("never")
        svc = self.start(wait=0.3)
        t0 = time.monotonic()
        self.wait(svc)
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertEqual(self.board.sent, [])

    def test_when_somebody_signs_in_meanwhile_the_app_takes_over(self):
        calls = []

        def answers():
            calls.append(1)
            return len(calls) > 1                       # (nobody at the start, somebody a moment later)
        self.win.any_session_signed_in = answers
        self.rgb.fail = ConnectionRefusedError("still starting")
        svc = self.start(wait=5.0)
        self.wait(svc)
        self.assertEqual(self.board.sent, [])
        self.assertGreaterEqual(len(calls), 2)

    def test_stopping_the_service_ends_the_wait(self):
        self.rgb.fail = ConnectionRefusedError("never")
        svc = self.start(wait=30.0, every=0.05)
        t0 = time.monotonic()
        svc.stop()
        svc._boot_thread.join(5)
        self.assertFalse(svc._boot_thread.is_alive())
        self.assertLess(time.monotonic() - t0, 3.0)

    def test_the_port_is_the_one_openrgb_already_runs_on_or_a_free_one(self):
        keeper = KeeperAt(port=7123)
        svc = self.start(keeper=keeper)
        self.wait(svc)
        self.assertEqual(keeper.started, [7123])
        port = service_lights.pick_port()
        self.assertTrue(1024 <= port <= 65535)

    def test_a_windows_that_cannot_say_who_is_signed_in_means_somebody_may_be(self):
        def broken():
            raise OSError("can't list the sessions")
        self.win.any_session_signed_in = broken
        svc = make_service(self.root, KeeperAt(port=None), self.plan, win=self.win, lights_io={"connect": self.rgb})
        self.addCleanup(svc.stop)
        with self.assertLogs("glowstage.service", "WARNING") as logs:
            svc.start()
        self.assertTrue(any("taking it that somebody is" in line for line in logs.output))
        self.assertIsNone(svc._boot_thread)
        self.assertEqual(self.rgb.ports, [])
        # (and a Windows layer without the question at all is the same)
        svc2 = make_service(self.root / "two", KeeperAt(port=None), self.plan, win=FakeWin(), lights_io={"connect": self.rgb})
        self.assertFalse(svc2._nobody_signed_in())

    def test_a_failure_while_starting_openrgb_is_logged_and_the_service_goes_on(self):
        class Broken(KeeperAt):
            def start(self, port):
                raise service.ServiceError("Couldn't put OpenRGB in place")
        svc = make_service(self.root, Broken(port=None), self.plan, win=self.win, lights_io={"connect": self.rgb})
        svc.keeper = svc.parts["keeper"]
        with self.assertLogs("glowstage.service", "ERROR") as logs:
            svc._boot_lights(self.plan["boot"])         # (what the boot thread runs)
        self.assertTrue(any("Boot lights failed" in line for line in logs.output))
        self.assertEqual(self.rgb.ports, [])


class Sessions(unittest.TestCase):
    """winsvc.any_session_signed_in with fake DLLs: the list of sessions and what each one is doing."""

    def run_with(self, sessions, states):
        keep, freed = [], []

        def enum(server, reserved, version, pinfo, pcount):
            arr = (winsvc.WTS_SESSION_INFOW * len(sessions))()
            for i, s in enumerate(sessions):
                arr[i].SessionId = s
            keep.append(arr)
            pinfo._obj.value = ctypes_addr(arr)
            pcount._obj.value = len(sessions)
            return 1

        def query(server, session, info_class, pbuf, psize):
            import ctypes
            val = (ctypes.c_int * 1)(states[int(session)])
            keep.append(val)
            pbuf._obj.value = ctypes.addressof(val)
            return 1
        with fake_dlls(wtsapi32=dict(WTSEnumerateSessionsW=enum, WTSQuerySessionInformationW=query, WTSFreeMemory=freed.append)):
            got = winsvc.any_session_signed_in()
        return got, freed

    def test_somebody_is_signed_in_when_one_session_is_active_or_away(self):
        for state in (winsvc.WTS_CONNECTSTATE_CLASS_ACTIVE, winsvc.WTS_CONNECTSTATE_CLASS_DISCONNECTED):
            got, freed = self.run_with([0, 1, 2], {0: 4, 1: 1, 2: state})
            self.assertTrue(got)
            self.assertEqual(len(freed), 3)     # (the list, and the two sessions asked about: session 0 isn't asked about)

    def test_the_sign_in_screen_and_the_services_own_session_are_not_somebody(self):
        got, _ = self.run_with([0, 1], {0: winsvc.WTS_CONNECTSTATE_CLASS_ACTIVE, 1: 1})       # (1 = connected: the sign-in screen)
        self.assertFalse(got)
        self.assertFalse(self.run_with([], {})[0])

    def test_a_list_windows_cannot_give_is_an_error_not_nobody(self):
        with fake_dlls(wtsapi32=dict(WTSEnumerateSessionsW=lambda *a: 0)):
            with mock.patch.object(winsvc, "_fail", return_value=OSError("Listing the sessions")), self.assertRaises(OSError):
                winsvc.any_session_signed_in()

    def test_the_function_is_declared_with_its_types(self):
        d = winsvc._load()
        self.assertEqual(d.wtsapi32.WTSEnumerateSessionsW.restype, winsvc.wt.BOOL)
        self.assertEqual(len(d.wtsapi32.WTSEnumerateSessionsW.argtypes), 5)


def ctypes_addr(arr):
    import ctypes
    return ctypes.addressof(arr)


# ---- Setup -------------------------------------------------------------------------------------------------------------

class SetupText(unittest.TestCase):
    @staticmethod
    def draw(service_state):
        out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"service": service_state}), capture_output=True,
                             text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
        return json.loads(out)

    def test_the_three_rows_stay(self):
        import shutil
        if not shutil.which("node"):
            self.skipTest("Node is needed")
        self.assertEqual(self.draw({"setup": True, "installed": True, "running": True})["rows"],
                         ["start_minimized", "restore_on_launch",
                          "lights_on_at_startup", "pc_lights_off_at_shutdown", "room_lights_off_at_shutdown"])

    def test_one_line_when_the_service_runs_and_none_when_it_does_not(self):
        import shutil
        if not shutil.which("node"):
            self.skipTest("Node is needed")
        running = self.draw({"setup": True, "installed": True, "running": True})["hints"]
        self.assertEqual(len(running), 1)
        self.assertIn("before you sign in", running[0])
        self.assertIn("Glowstage Service", running[0])
        for state in ({"setup": True, "installed": True, "running": False}, {"setup": False, "installed": False, "running": False}, None):
            with self.subTest(state=state):
                self.assertEqual(self.draw(state)["hints"], [])


if __name__ == "__main__":
    unittest.main()
