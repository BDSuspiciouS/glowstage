"""Real white: a white goes to the white LEDs of lights that have them, any other color stays RGB.

The color math (colors.white_point), the shared rule on the Device base class (white_for: range,
clamp, the setting) and, per driver, the exact request for a white and the same request as before for a
color. Every light here is a fake on 127.0.0.1; nothing touches the network.
"""

import json
import struct
import time
import unittest

from glowstage.colors import kelvin_to_rgb, white_point
from glowstage.devices import govee, hue, lifx, nanoleaf, shelly, wiz, yeelight
from glowstage.devices.base import Device
from glowstage.state import LightState
from tests import test_api_inputs, test_driver_fixes as fixes
from tests import test_govee, test_hue, test_lifx, test_shelly, test_wiz, test_yeelight

WARM = (255, 166, 87)         # about 2600 K, what "Warm white" comes out as
NEUTRAL = (255, 228, 205)     # about 5000 K
DAYLIGHT = (255, 255, 255)
ORANGE = (255, 128, 0)
RED = (255, 0, 0)


def wait_for(cond, seconds=2.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


# ---- the color math ------------------------------------------------------------------------------------

class ColorMathTests(unittest.TestCase):
    def test_pure_white_and_grays_are_daylight(self):
        for rgb in ((255, 255, 255), (128, 128, 128), (30, 30, 30)):
            kelvin, how = white_point(rgb)
            self.assertAlmostEqual(kelvin, 6500, delta=100, msg=rgb)
            self.assertGreater(how, 0.5)

    def test_warm_whites_come_out_warm(self):
        for k in (2200, 2700, 3000, 4000):
            got, how = white_point(kelvin_to_rgb(k))
            self.assertAlmostEqual(got, k, delta=k * 0.06, msg=k)       # (the color fit itself is a few percent off)
            self.assertGreater(how, 0.5)
        self.assertLess(white_point(WARM)[0], 3000)
        self.assertGreater(white_point((225, 235, 255))[0], 7000)

    def test_the_brightness_does_not_change_the_white(self):
        full = white_point(WARM)[0]
        for f in (0.8, 0.5):                                # (much lower and 8-bit rounding moves it)
            dim = tuple(round(c * f) for c in WARM)
            self.assertAlmostEqual(white_point(dim)[0], full, delta=150)

    def test_a_slight_tint_still_counts_as_white(self):
        for rgb in ((255, 244, 244), (255, 235, 235), (250, 255, 250), (255, 248, 240)):
            self.assertIsNotNone(white_point(rgb), rgb)

    def test_the_whiter_the_higher_the_second_number(self):
        exact = white_point(kelvin_to_rgb(4000))[1]
        tinted = white_point((255, 240, 200))[1]
        self.assertIsNotNone(white_point((255, 240, 200)))
        self.assertGreater(exact, tinted)
        self.assertTrue(0 < tinted <= 1 and 0 < exact <= 1)

    def test_colors_are_not_white(self):
        for rgb in (RED, (0, 255, 0), (0, 0, 255), (255, 0, 255), (0, 255, 255), ORANGE, (255, 180, 0),
                    (255, 255, 0), (240, 255, 240), (255, 200, 200), (180, 200, 255), (255, 126, 0)):
            self.assertIsNone(white_point(rgb), rgb)

    def test_a_candle_is_still_the_warmest_white(self):
        self.assertIsNone(white_point(kelvin_to_rgb(1800)))             # (an amber stays a color)
        self.assertIsNotNone(white_point(kelvin_to_rgb(2200)))

    def test_black_and_nonsense_are_none(self):
        for bad in ((0, 0, 0), None, "abc", (1, 2), ("a", 0, 0)):
            self.assertIsNone(white_point(bad), bad)

    def test_numbers_out_of_range_are_kept_inside(self):
        self.assertEqual(white_point((300, 300, 300))[0], white_point((255, 255, 255))[0])


# ---- the rule every driver shares -------------------------------------------------------------------------

class Dummy(Device):
    kind = "dummy"


class SharedRuleTests(unittest.TestCase):
    def light(self, rng=(2200, 6500)):
        d = Dummy("d", "d")
        d.white_range = rng
        return d

    def test_a_white_inside_the_range_is_that_temperature(self):
        k = self.light().white_for(WARM)
        self.assertAlmostEqual(k, white_point(WARM)[0], delta=1)
        self.assertTrue(2200 <= k <= 6500)

    def test_a_color_or_black_is_not(self):
        d = self.light()
        self.assertIsNone(d.white_for(RED))
        self.assertIsNone(d.white_for(ORANGE))
        self.assertIsNone(d.white_for((0, 0, 0)))

    def test_a_light_without_white_leds_never_gets_one(self):
        d = Dummy("d", "d")
        self.assertIsNone(d.white_range)
        self.assertIsNone(d.white_for(WARM))

    def test_the_setting_off_means_rgb(self):
        d = self.light()
        d.use_white = False
        self.assertIsNone(d.white_for(WARM))

    def test_the_range_clamps_a_white_a_little_outside_it(self):
        d = self.light((2700, 4000))
        self.assertEqual(d.white_for(DAYLIGHT, slack=False), 4000)       # (nothing else to show it with: clamped)
        self.assertEqual(d.white_for(kelvin_to_rgb(2700)), 2700)          # (a little under the warm end: clamped to it)
        self.assertIsNone(d.white_for(DAYLIGHT))                           # (far outside, and RGB can do better: RGB)
        self.assertIsNone(self.light((2700, 6500)).white_for(kelvin_to_rgb(2000)))

    def test_use_white_is_on_by_default(self):
        self.assertTrue(Device.use_white)


# ---- Hue ---------------------------------------------------------------------------------------------------

class HueWhiteTests(test_hue.BridgeCase):
    def setUp(self):
        super().setUp()
        lights = self.fake.lights
        lights["1"]["capabilities"]["control"]["ct"] = {"min": 153, "max": 500}
        lights["2"]["capabilities"] = {"control": {"ct": {"min": 153, "max": 454}}}

    def desk(self):
        hub = self.connected()
        desk = self.light(hub, "1")
        desk.moment = 0.1
        return hub, desk

    def test_the_range_is_what_the_bridge_says(self):
        hub, desk = self.desk()
        self.assertEqual(desk.mirek, (153, 500))
        self.assertEqual(desk.white_range, (round(1e6 / 500), round(1e6 / 153)))
        self.assertEqual(self.light(hub, "2").white_range, (round(1e6 / 454), round(1e6 / 153)))

    def test_a_white_is_a_color_temperature(self):
        _, desk = self.desk()
        desk.show_color(WARM, LightState(brightness=100))
        body = self.fake.puts("1")[-1][1]
        self.assertEqual(body["on"], True)
        self.assertEqual(body["ct"], round(1e6 / white_point(WARM)[0]))
        self.assertEqual(body["bri"], 254)
        self.assertEqual(body["transitiontime"], 1)
        self.assertNotIn("xy", body)

    def test_the_brightness_goes_along(self):
        _, desk = self.desk()
        desk.show_color(tuple(round(c * 0.5) for c in WARM), LightState(brightness=50))
        self.assertEqual(self.fake.puts("1")[-1][1]["bri"], round(254 * 0.5 * 128 / 255))

    def test_a_color_is_the_same_request_as_before(self):
        _, desk = self.desk()
        desk.show_color(RED, LightState(brightness=100))
        body = self.fake.puts("1")[-1][1]
        self.assertEqual(body["xy"], list(hue.rgb_to_xy(RED, hue.GAMUTS["C"])))
        self.assertNotIn("ct", body)
        self.assertEqual(body["bri"], 254)

    def test_the_setting_off_gives_the_rgb_mix(self):
        _, desk = self.desk()
        desk.use_white = False
        desk.show_color(WARM, LightState(brightness=100))
        body = self.fake.puts("1")[-1][1]
        self.assertIn("xy", body)
        self.assertNotIn("ct", body)

    def test_black_still_switches_off(self):
        _, desk = self.desk()
        desk.show_color((0, 0, 0), LightState(brightness=100))
        self.assertEqual(self.fake.puts("1")[-1][1]["on"], False)

    def test_the_light_without_color_gets_its_white_and_clamps(self):
        hub = self.connected()
        ceiling = self.light(hub, "2")
        ceiling.show_color(WARM, LightState(brightness=100))
        body = self.fake.puts("2")[-1][1]
        self.assertEqual(body["ct"], round(1e6 / white_point(WARM)[0]))
        ceiling.show_color((225, 235, 255), LightState(brightness=100))    # (about 8000 K: cooler than it goes)
        self.assertEqual(self.fake.puts("2")[-1][1]["ct"], 153)           # (the coolest it can)
        ceiling.show_color((0, 255, 0), LightState(brightness=100))        # (a color: brightness only, as before)
        body = self.fake.puts("2")[-1][1]
        self.assertNotIn("ct", body)
        self.assertNotIn("xy", body)

    def test_the_ct_is_inside_the_lights_own_range(self):
        self.fake.lights["1"]["capabilities"]["control"]["ct"] = {"min": 250, "max": 454}   # 2200 to 4000 K
        _, desk = self.desk()
        desk.show_color(kelvin_to_rgb(2300), LightState(brightness=100))
        self.assertEqual(self.fake.puts("1")[-1][1]["ct"], 454)           # (a little warmer than it goes: the warmest it can)
        desk.show_color(DAYLIGHT, LightState(brightness=100))              # (far cooler: the color light's RGB shows that)
        self.assertIn("xy", self.fake.puts("1")[-1][1])

    def test_a_light_that_reports_no_range_stays_rgb(self):
        del self.fake.lights["1"]["capabilities"]["control"]["ct"]
        _, desk = self.desk()
        self.assertIsNone(desk.white_range)
        desk.show_color(WARM, LightState(brightness=100))
        self.assertIn("xy", self.fake.puts("1")[-1][1])

    def test_streamed_frames_stay_colors(self):
        hub, desk = self.desk()
        desk.begin_stream(LightState(mode="effect"))
        desk.send_frame([WARM] * 3)
        self.assertTrue(wait_for(lambda: any("xy" in b for _, b, _ in self.fake.puts("1")[1:])))
        self.assertFalse(any("ct" in b for _, b, _ in self.fake.puts("1")))

    def test_apply_of_a_plain_white_uses_it(self):
        _, desk = self.desk()
        desk.apply(LightState(on=True, brightness=100, color="#ffa657"))
        self.assertIn("ct", self.fake.puts("1")[-1][1])

    def test_what_the_light_shows_in_ct_is_read_back_as_a_color(self):
        self.fake.lights["1"]["state"].update(colormode="ct", ct=370)
        _, desk = self.desk()
        self.assertTrue(desk.read_state()["color"].startswith("#ff"))


# ---- LIFX --------------------------------------------------------------------------------------------------

class LifxTests(unittest.TestCase):
    def setUp(self):
        self.bulbs = []

    def tearDown(self):
        for b in self.bulbs:
            b.close()

    def connected(self, **kw):
        bulb = test_lifx.FakeLifx(**kw)
        self.bulbs.append(bulb)
        dev = lifx.LifxDevice(f"lifx:{test_lifx.MAC}", "Test", "127.0.0.1", bulb.port, test_lifx.MAC)
        dev.timeout = 0.3
        self.addCleanup(dev._sock.close)
        dev.moment = 0
        dev.connect()
        return bulb, dev

    def last(self, bulb):
        _, h, s, b, k, duration = struct.unpack("<BHHHHI", bulb.payloads(lifx.SET_COLOR)[-1])
        return h, s, b, k, duration

    def test_the_range_comes_from_the_product(self):
        self.assertEqual(lifx.white_range_of(22), (2500, 9000))
        self.assertEqual(lifx.white_range_of(10), (2700, 6500))
        self.assertEqual(lifx.white_range_of(50), (1500, 4000))
        self.assertEqual(lifx.white_range_of(123), (1500, 9000))
        for fixed_or_unknown in (51, 87, 0, 5):
            self.assertIsNone(lifx.white_range_of(fixed_or_unknown), fixed_or_unknown)

    def test_a_white_is_no_saturation_and_a_kelvin(self):
        bulb, dev = self.connected(product=22)
        dev.show_color(WARM, LightState(brightness=100))
        h, s, b, k, ms = self.last(bulb)
        self.assertEqual((h, s, b), (0, 0, 65535))
        self.assertEqual(k, white_point(WARM)[0])
        self.assertEqual(ms, 0)

    def test_the_brightness_goes_along_and_so_does_the_glide(self):
        bulb, dev = self.connected(product=22)
        dev.moment = 0.35
        dev.show_color(tuple(round(c * 0.5) for c in WARM), LightState(brightness=50))
        h, s, b, k, ms = self.last(bulb)
        self.assertEqual(b, round(0.5 * 128 / 255 * 65535))
        self.assertEqual(ms, 350)

    def test_a_color_is_the_same_request_as_before(self):
        bulb, dev = self.connected(product=22)
        dev.show_color(RED, LightState(brightness=50))
        self.assertEqual(self.last(bulb), (0, 65535, 32768, 3500, 0))

    def test_the_setting_off_gives_the_rgb_mix(self):
        bulb, dev = self.connected(product=22)
        dev.use_white = False
        dev.show_color(WARM, LightState(brightness=100))
        h, s, b, k, _ = self.last(bulb)
        self.assertGreater(s, 0)
        self.assertEqual(k, 3500)

    def test_the_kelvin_is_kept_inside_the_products_range(self):
        bulb, dev = self.connected(product=10)               # a white bulb, 2700 to 6500 K
        dev.show_color(kelvin_to_rgb(2700), LightState(brightness=100))
        self.assertEqual(self.last(bulb)[3], 2700)
        dev.show_color(DAYLIGHT, LightState(brightness=100))
        self.assertEqual(self.last(bulb)[3], 6500)

    def test_a_bulb_with_one_fixed_white_and_a_strip_stay_rgb(self):
        bulb, dev = self.connected(product=51)
        self.assertIsNone(dev.white_range)
        dev.show_color(WARM, LightState(brightness=100))
        self.assertGreater(self.last(bulb)[1], 0)
        bulb, strip = self.connected(zones=16, product=32)
        self.assertIsNone(strip.white_range)

    def test_streamed_frames_stay_colors(self):
        bulb, dev = self.connected(product=22)
        dev.begin_stream(LightState(mode="effect"))
        dev.send_frame([WARM])
        self.assertTrue(wait_for(lambda: len(bulb.payloads(lifx.SET_COLOR)) == 1))
        h, s, b, k, _ = self.last(bulb)
        self.assertGreater(s, 0)
        self.assertEqual(k, 3500)


# ---- WiZ ---------------------------------------------------------------------------------------------------

class WizTests(unittest.TestCase):
    def connected(self, module="ESP01_SHRGB1C_31", **kw):
        light = test_wiz.FakeWiz(module=module, **kw)
        self.addCleanup(light.close)
        dev = wiz.WizDevice(f"wiz:{test_wiz.MAC}", "WiZ", "127.0.0.1", light.port, test_wiz.MAC)
        dev.timeout = 0.5
        self.addCleanup(dev._sock.close)
        dev.connect()
        return light, dev

    def test_a_white_is_a_temperature(self):
        light, dev = self.connected()
        self.assertEqual(dev.white_range, (2200, 6500))
        dev.show_color(WARM, LightState(brightness=80))
        self.assertEqual(light.params("setPilot")[-1],
                         {"state": True, "temp": white_point(WARM)[0], "dimming": 80})

    def test_the_temperature_is_inside_what_the_light_does(self):
        light, dev = self.connected()
        dev.show_color(kelvin_to_rgb(2000), LightState(brightness=100))     # (amber, too warm: stays RGB)
        self.assertIn("r", light.params("setPilot")[-1])
        dev.show_color((240, 245, 255), LightState(brightness=100))          # (7100 K: past the end, a little)
        self.assertEqual(light.params("setPilot")[-1]["temp"], 6500)

    def test_a_color_is_the_same_request_as_before(self):
        light, dev = self.connected()
        dev.show_color((255, 128, 0), LightState(brightness=80))
        self.assertEqual(light.params("setPilot")[-1], {"state": True, "r": 255, "g": 128, "b": 0, "dimming": 80})

    def test_the_setting_off_gives_the_rgb_mix(self):
        light, dev = self.connected()
        dev.use_white = False
        dev.show_color(WARM, LightState(brightness=80))
        p = light.params("setPilot")[-1]
        self.assertEqual((p["r"], "temp" in p), (255, False))

    def test_a_light_that_only_does_white_still_gets_a_temperature(self):
        light, dev = self.connected(module="ESP01_SHTW1_01", pilot={"mac": test_wiz.MAC, "state": True, "temp": 3000, "dimming": 50})
        dev.show_color(RED, LightState(brightness=100))
        self.assertIn("temp", light.params("setPilot")[-1])
        dev.show_color(WARM, LightState(brightness=100))
        self.assertEqual(light.params("setPilot")[-1]["temp"], white_point(WARM)[0])

    def test_a_dimmable_light_has_no_white_leds_to_tune(self):
        light, dev = self.connected(module="ESP01_SHDW_01", pilot={"mac": test_wiz.MAC, "state": True, "dimming": 50})
        self.assertIsNone(dev.white_range)
        dev.show_color(WARM, LightState(brightness=70))
        self.assertEqual(light.params("setPilot")[-1], {"state": True, "dimming": 70})

    def test_streamed_frames_are_rgb_when_the_setting_is_off_and_colors_always(self):
        light, dev = self.connected()
        dev.use_white = False
        dev.begin_stream(LightState(mode="effect"))
        dev.send_frame([WARM])
        dev.send_frame([RED])
        self.assertTrue(wait_for(lambda: len(light.params("setPilot")) >= 3))
        frames = light.params("setPilot")[1:]
        self.assertTrue(all("r" in p and "temp" not in p for p in frames), frames)


# ---- Govee -------------------------------------------------------------------------------------------------

class GoveeTests(test_govee.GoveeTestCase):
    def test_a_white_is_a_kelvin_with_no_color(self):
        light = self.fake()
        dev = self.device(light)
        dev.show_color(WARM, LightState(brightness=40))
        self.assertEqual(light.wait(3), [
            test_govee.msg("turn", {"value": 1}),
            test_govee.msg("brightness", {"value": 40}),
            test_govee.msg("colorwc", {"color": {"r": 0, "g": 0, "b": 0}, "colorTemInKelvin": white_point(WARM)[0]}),
        ])

    def test_the_brightness_of_a_dimmer_white_goes_into_it(self):
        light = self.fake()
        self.device(light).show_color(tuple(round(c * 0.5) for c in WARM), LightState(brightness=80))
        self.assertEqual(light.wait(3)[1], test_govee.msg("brightness", {"value": 40}))

    def test_a_color_is_the_same_request_as_before(self):
        light = self.fake()
        self.device(light).show_color((10, 20, 30), LightState(brightness=40))
        self.assertEqual(light.wait(3), [
            test_govee.msg("turn", {"value": 1}),
            test_govee.msg("brightness", {"value": 40}),
            test_govee.msg("colorwc", {"color": {"r": 10, "g": 20, "b": 30}, "colorTemInKelvin": 0}),
        ])

    def test_the_setting_off_gives_the_rgb_mix(self):
        light = self.fake()
        dev = self.device(light)
        dev.use_white = False
        dev.show_color(WARM, LightState(brightness=100))
        self.assertEqual(light.wait(3)[2],
                         test_govee.msg("colorwc", {"color": {"r": 255, "g": 166, "b": 87}, "colorTemInKelvin": 0}))

    def test_the_kelvin_is_inside_the_range(self):
        light = self.fake()
        dev = self.device(light)
        self.assertEqual(dev.white_range, (2000, 9000))
        dev.show_color((225, 235, 255), LightState(brightness=100))
        kelvin = light.wait(3)[2]["msg"]["data"]["colorTemInKelvin"]
        self.assertTrue(2000 <= kelvin <= 9000)

    def test_streamed_frames_stay_colors(self):
        light = self.fake()
        dev = self.device(light)
        dev.begin_stream(LightState(mode="effect"))
        self.addCleanup(dev.end_stream)
        dev.send_frame([WARM])
        sent = light.wait(3)
        self.assertEqual(sent[-1], test_govee.msg("colorwc", {"color": {"r": 255, "g": 166, "b": 87}, "colorTemInKelvin": 0}))


# ---- Yeelight ----------------------------------------------------------------------------------------------

class YeelightTests(unittest.TestCase):
    def setUp(self):
        self.bulb = test_yeelight.FakeBulb()
        self.addCleanup(self.bulb.close)

    def device(self, support=test_yeelight.COLOR_SUPPORT):
        dev = yeelight.YeelightDevice("yeelight:x", "Lamp", "127.0.0.1", self.bulb.port, "color", support)
        dev.moment = 0
        self.addCleanup(dev._cancel_pending)
        return dev

    def test_a_white_is_set_ct_abx(self):
        dev = self.device()
        dev.show_color(WARM, LightState(brightness=80))
        kelvin = white_point(WARM)[0]
        self.assertEqual(self.bulb.lines, [
            b'{"id":1,"method":"set_power","params":["on","sudden",0]}\r\n',
            ('{"id":2,"method":"set_ct_abx","params":[%d,"sudden",0]}\r\n' % kelvin).encode(),
            b'{"id":3,"method":"set_bright","params":[80,"sudden",0]}\r\n',
        ])

    def test_the_brightness_of_a_dimmer_white_goes_into_it(self):
        dev = self.device()
        dev.show_color(tuple(round(c * 0.5) for c in WARM), LightState(brightness=80))
        self.assertEqual(self.bulb.commands()[-1]["params"][0], 40)

    def test_a_color_is_the_same_request_as_before(self):
        dev = self.device()
        dev.show_color(ORANGE, LightState(brightness=80))
        self.assertEqual(self.bulb.lines, [
            b'{"id":1,"method":"set_power","params":["on","sudden",0]}\r\n',
            b'{"id":2,"method":"set_rgb","params":[16744448,"sudden",0]}\r\n',
            b'{"id":3,"method":"set_bright","params":[80,"sudden",0]}\r\n',
        ])

    def test_the_setting_off_gives_the_rgb_mix(self):
        dev = self.device()
        dev.use_white = False
        dev.show_color(WARM, LightState(brightness=80))
        self.assertEqual([c["method"] for c in self.bulb.commands()], ["set_power", "set_rgb", "set_bright"])

    def test_the_range_is_what_the_light_can_do(self):
        self.assertEqual(self.device().white_range, (1700, 6500))
        self.assertEqual(self.device(test_yeelight.WHITE_SUPPORT).white_range, (2700, 6500))
        self.assertIsNone(self.device("get_prop set_power set_bright set_rgb").white_range)     # (no set_ct_abx)
        self.assertIsNone(self.device("").white_range)                                           # (added by address: unknown)

    def test_a_white_only_light_gets_its_temperature_clamped(self):
        dev = self.device(test_yeelight.WHITE_SUPPORT)
        dev.show_color(kelvin_to_rgb(2700), LightState(brightness=30))
        cmds = self.bulb.commands()
        self.assertEqual([c["method"] for c in cmds], ["set_power", "set_ct_abx", "set_bright"])
        self.assertEqual(cmds[1]["params"][0], 2700)

    def test_a_light_without_the_method_stays_rgb(self):
        dev = self.device("get_prop set_power set_bright set_rgb")
        dev.show_color(WARM, LightState(brightness=80))
        self.assertEqual([c["method"] for c in self.bulb.commands()], ["set_power", "set_rgb", "set_bright"])

    def test_music_mode_frames_stay_rgb(self):
        dev = yeelight.YeelightDevice("yeelight:x", "Lamp", "127.0.0.1", self.bulb.port, support=test_yeelight.COLOR_SUPPORT)
        dev.begin_stream(LightState(brightness=60, mode="effect"))
        self.addCleanup(dev._close_music)
        dev.send_frame([WARM])
        self.assertTrue(wait_for(lambda: len(self.bulb.music_lines) >= 1))
        line = json.loads(self.bulb.music_lines[0])
        self.assertEqual((line["method"], line["params"][0]), ("set_rgb", (255 << 16) | (166 << 8) | 87))


# ---- Nanoleaf ----------------------------------------------------------------------------------------------

class NanoleafTests(unittest.TestCase):
    def connected(self, ct=None, brightness=100):
        state = {"on": {"value": True}, "brightness": {"value": brightness, "max": 100, "min": 0}}
        if ct is not None:
            state["ct"] = ct

        def answer(method, path, body):
            if path.endswith("/api/v1/tok/"):
                return 200, {"name": "Shapes", "model": "NL42", "firmwareVersion": "1",
                             "panelLayout": {"layout": {"positionData": [{"panelId": 1, "x": 0, "y": 0, "shapeType": 7}]}},
                             "effects": {"effectsList": ["Flames"], "select": "*Solid*"}, "state": state}
            return 204, b""
        light = fixes.FakeJsonLight(answer)
        self.addCleanup(light.close)
        dev = nanoleaf.NanoleafDevice("nanoleaf:x", "Shapes", "127.0.0.1", light.port, "tok")
        dev._sock.close()
        dev._sock = fixes.NullSocket()
        dev.moment = 0
        dev.connect()
        return light, dev

    def states(self, light):
        return [c[2] for c in light.calls if c[0] == "PUT" and c[1].endswith("/state")]

    def test_the_range_is_what_the_panels_say(self):
        _, dev = self.connected({"value": 4000, "min": 1200, "max": 6500})
        self.assertEqual(dev.white_range, (1200, 6500))
        _, dev = self.connected(None)
        self.assertIsNone(dev.white_range)

    def test_a_white_is_a_color_temperature(self):
        light, dev = self.connected({"value": 4000, "min": 1200, "max": 6500})
        dev.show_color(WARM, LightState(brightness=80))
        self.assertEqual(self.states(light)[-1], {
            "on": {"value": True}, "brightness": {"value": 80, "duration": 0}, "ct": {"value": white_point(WARM)[0]}})

    def test_a_color_is_the_same_request_as_before(self):
        light, dev = self.connected({"value": 4000, "min": 1200, "max": 6500})
        dev.show_color(RED, LightState(brightness=80))
        self.assertEqual(self.states(light)[-1], {
            "on": {"value": True}, "brightness": {"value": 80, "duration": 0}, "hue": {"value": 0}, "sat": {"value": 100}})

    def test_the_setting_off_gives_the_rgb_mix(self):
        light, dev = self.connected({"value": 4000, "min": 1200, "max": 6500})
        dev.use_white = False
        dev.show_color(WARM, LightState(brightness=80))
        body = self.states(light)[-1]
        self.assertIn("hue", body)
        self.assertNotIn("ct", body)

    def test_the_temperature_is_inside_the_range(self):
        light, dev = self.connected({"value": 4000, "min": 2700, "max": 6500})
        dev.show_color(kelvin_to_rgb(2700), LightState(brightness=100))
        self.assertEqual(self.states(light)[-1]["ct"], {"value": 2700})

    def test_a_dimmer_white_goes_into_the_brightness(self):
        light, dev = self.connected({"value": 4000, "min": 1200, "max": 6500})
        dev.show_color(tuple(round(c * 0.5) for c in WARM), LightState(brightness=100))
        self.assertEqual(self.states(light)[-1]["brightness"]["value"], 50)

    def test_streamed_frames_stay_colors(self):
        light, dev = self.connected({"value": 4000, "min": 1200, "max": 6500})
        dev.send_frame([WARM])
        sent, _ = dev._sock.sent[-1]
        self.assertEqual(sent, struct.pack(">H", 1) + struct.pack(">HBBBBH", 1, 255, 166, 87, 0, 1))
        self.assertEqual(self.states(light), [])


# ---- Shelly (RGBW: the white LED, no color temperature) --------------------------------------------------------

class ShellyWhiteTests(test_shelly.ShellyCase):
    def test_the_neutral_part_goes_to_the_white_led(self):
        self.assertEqual(shelly.look_white(WARM, 100), ((168, 79, 0), 100, 87))
        self.assertEqual(shelly.look_white(DAYLIGHT, 60), ((0, 0, 0), 60, 255))
        self.assertEqual(shelly.look_white((128, 128, 128), 100), ((0, 0, 0), 50, 255))
        self.assertIsNone(shelly.look_white((0, 0, 0), 100))

    def test_gen1_bulb_white(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        dev.moment = 0
        dev.show_color(WARM, LightState(brightness=100))
        self.assertEqual(fake.commands(), [("/light/0", {
            "turn": "on", "mode": "color", "red": "168", "green": "79", "blue": "0", "white": "87", "gain": "100"})])

    def test_gen1_rgbw2_white(self):
        fake = self.fake("rgbw2")
        dev = self.connected(fake)
        dev.moment = 0
        dev.show_color(DAYLIGHT, LightState(brightness=70))
        self.assertEqual(fake.commands(), [("/color/0", {
            "turn": "on", "red": "0", "green": "0", "blue": "0", "white": "255", "gain": "70"})])

    def test_gen2_rgbw_white(self):
        fake = self.fake("gen2")
        dev = self.connected(fake)
        dev.moment = 0
        dev.show_color(WARM, LightState(brightness=100))
        self.assertEqual(fake.commands(), [
            ("RGBW.Set", {"id": 0, "on": True, "rgb": [168, 79, 0], "brightness": 100, "white": 87})])

    def test_gen2_rgb_has_no_white_channel_and_stays_rgb(self):
        fake = self.fake("gen2", component="rgb")
        dev = self.connected(fake)
        self.assertIsNone(dev.white_range)
        dev.moment = 0
        dev.show_color(WARM, LightState(brightness=100))
        self.assertEqual(fake.commands(), [("RGB.Set", {"id": 0, "on": True, "rgb": [255, 166, 87], "brightness": 100})])

    def test_a_color_is_the_same_request_as_before(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        dev.moment = 0
        dev.show_color((128, 0, 64), LightState(brightness=100))
        self.assertEqual(fake.commands(), [("/light/0", {
            "turn": "on", "mode": "color", "red": "255", "green": "0", "blue": "128", "white": "0", "gain": "50"})])

    def test_the_setting_off_gives_the_rgb_mix(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        dev.moment = 0
        dev.use_white = False
        dev.show_color(WARM, LightState(brightness=100))
        q = fake.commands()[-1][1]
        self.assertEqual((q["red"], q["green"], q["blue"], q["white"]), ("255", "166", "87", "0"))

    def test_streamed_frames_keep_the_white_led_off(self):
        fake = self.fake("bulb")
        dev = self.connected(fake)
        dev.begin_stream(LightState(mode="effect"))
        dev.send_frame([WARM, WARM])
        self.assertTrue(wait_for(lambda: len(fake.commands()) >= 1))
        q = fake.commands()[0][1]
        self.assertEqual((q["red"], q["green"], q["blue"], q["white"]), ("255", "166", "87", "0"))


# ---- the setting itself ----------------------------------------------------------------------------------

class SettingTests(unittest.TestCase):
    def test_it_is_on_by_default_and_a_switch(self):
        from glowstage.config import DEFAULTS
        self.assertIs(DEFAULTS["settings"]["white_leds"], True)

    def test_the_base_class_has_no_white_range(self):
        self.assertIsNone(Device.white_range)       # (drivers set it; WLED, Twinkly, Magic Home and PC lights never do)
        from glowstage.devices import magichome, twinkly, wled
        for mod in (wled, twinkly, magichome):
            for name in dir(mod):
                cls = getattr(mod, name)
                if isinstance(cls, type) and issubclass(cls, Device) and cls is not Device:
                    self.assertIsNone(cls.white_range, name)


class WhiteSettingApi(unittest.TestCase):
    """Setup → Lights → "Use the white LEDs of lights that have them": the switch reaches every light."""
    build = test_api_inputs.ApiInputs.build        # (a temp settings file, fake lights, nothing real: see test_api_inputs)
    stubs = test_api_inputs.ApiInputs.stubs

    def test_the_switch_is_kept_and_reaches_the_lights(self):
        from glowstage.api import Api
        for p in self.stubs():
            p.start()
            self.addCleanup(p.stop)
        app, _ = self.build()
        api = Api(app)
        lamp = app.manager.devices["lamp"]
        self.assertIs(app.config["settings"]["white_leds"], True)
        self.assertTrue(lamp.use_white)
        self.assertTrue(api.set_setting("white_leds", False)["ok"])
        self.assertIs(app.config["settings"]["white_leds"], False)
        self.assertFalse(lamp.use_white)
        self.assertTrue(api.set_setting("white_leds", True)["ok"])
        self.assertTrue(lamp.use_white)
        self.assertFalse(api.set_setting("white_leds", "abc")["ok"])        # (a switch is on or off)
        self.assertTrue(lamp.use_white)


class WhiteSettingSendsOnlySteadyColors(unittest.TestCase):
    """Switching "Use the white LEDs" sends a plain color again so the change shows. A light's own effect
    would start over from the beginning, and an off light has no white to change: those are left alone."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from glowstage.config import Config
        from glowstage.manager import DeviceManager
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.got = {}

        class Lamp(Device):
            kind = "dummy"
            white_range = (2200, 6500)

            def __init__(me, dev_id):
                super().__init__(dev_id, dev_id)
                me.online = True

            def apply(me, state):
                self.got.setdefault(me.id, []).append(state)

        self.Lamp = Lamp
        self.addCleanup(self.close)

    def close(self):
        self.m._stop.set()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()

    def settle(self):
        for w in list(self.m.workers.values()):
            wait_for(lambda: not w.busy)

    def test_a_steady_color_is_sent_again_and_the_rest_is_not(self):
        looks = {"color": {"on": True, "mode": "color", "color": "#ffb46b"},
                 "native": {"on": True, "mode": "native", "native": "Aurora"},
                 "effect": {"on": True, "mode": "effect", "effect": "rainbow"},
                 "pulse": {"on": True, "mode": "color", "color": "#ffb46b", "pulse": 50},
                 "off": {"on": False, "mode": "color", "color": "#ffb46b"}}
        for name, look in looks.items():
            self.m._register(self.Lamp(name))
            self.m.states[name] = LightState.from_dict(look)
        self.settle()
        self.got.clear()
        self.m.set_white_leds(False)
        self.settle()
        self.assertEqual(sorted(self.got), ["color"])
        self.assertFalse(self.m.devices["color"].use_white)
        self.assertTrue(all(not d.use_white for d in self.m.devices.values()))     # (every light still gets the setting)


if __name__ == "__main__":
    unittest.main()
