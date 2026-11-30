import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import lockkeys
from glowstage.api import Api
from glowstage.config import Config
from glowstage.devices import qmk_keyboard
from glowstage.devices.base import Device
from glowstage.lockkeys import VK, find_leds, read_locks
from glowstage.manager import DeviceManager
from glowstage.state import LightState

WHITE, DARK = (255, 255, 255), (0, 0, 0)
GX87 = qmk_keyboard.LAYOUTS[(0xFFFE, 0x006F)]


def keys_down(*names):
    """A GetKeyState that says these locks are on (the low bit), and Caps Lock's key itself as held down."""
    on = {VK[n] for n in names}
    return lambda vk: (0x8001 if vk == VK["caps"] else 1) if vk in on else 0


class Keyboard(Device):
    """A per-key light that records what it is sent."""
    group = "pc"

    def __init__(self, dev_id, kind, count, fixture=None):
        super().__init__(dev_id, dev_id)
        self.kind, self.pixel_count, self.fixture = kind, count, fixture
        self.online = True
        self.frames, self.colors, self.began = [], [], 0

    def begin_stream(self, state):
        self.began += 1

    def end_stream(self):
        pass

    def send_frame(self, colors):
        self.frames.append(list(colors))

    def show_color(self, rgb, state):
        self.colors.append((rgb, state.brightness))

    def power_off(self):
        self.colors.append(((0, 0, 0), 0))


def qmk(dev_id="qmk:gx87"):
    """The GX87 the way QmkKeyboard.connect makes it: pixels left to right, its geometry from the layout."""
    order = sorted(range(len(GX87)), key=lambda i: GX87[i])
    geometry = [(GX87[i][0] / 224, GX87[i][1] / 64) for i in order]
    dev = Keyboard(dev_id, "qmk", len(GX87), {"geometry": geometry})
    dev.where = {GX87[i]: p for p, i in enumerate(order)}    # layout position -> frame pixel
    return dev


def openrgb(names, dev_id="openrgb:Keyboard", zones=None):
    dev = Keyboard(dev_id, "openrgb", len(names))
    dev._dev = SimpleNamespace(leds=[SimpleNamespace(name=n) for n in names])
    if zones:
        dev.zone_names = zones
    return dev


def razer(rows=6, cols=22, type_id="keyboard"):
    dev = Keyboard("razer:" + type_id, "razer", rows * cols)
    dev.rows, dev.cols, dev.type_id = rows, cols, type_id
    return dev


class Reading(unittest.TestCase):
    def test_only_the_locks_that_are_on(self):
        self.assertEqual(read_locks(keys_down("caps", "scroll")), {"caps", "scroll"})
        self.assertEqual(read_locks(keys_down()), set())

    def test_it_is_the_toggle_bit_not_the_key_being_held(self):
        held_not_toggled = lambda vk: 0x8000      # pressed right now, but the lock isn't on
        self.assertEqual(read_locks(held_not_toggled), set())

    def test_a_negative_answer_works_too(self):
        # GetKeyState returns a signed short: down and toggled is -32767.
        self.assertEqual(read_locks(lambda vk: -32767 if vk == VK["num"] else 0), {"num"})

    def test_only_the_chosen_ones_are_asked(self):
        asked = []
        read_locks(lambda vk: asked.append(vk) or 0, ("num",))
        self.assertEqual(asked, [VK["num"]])

    def test_the_virtual_keys(self):
        self.assertEqual((VK["caps"], VK["num"], VK["scroll"]), (0x14, 0x90, 0x91))


class FindingTheKeys(unittest.TestCase):
    def test_qmk_caps_and_scroll_from_the_layout(self):
        dev = qmk()
        found = find_leds(dev)
        self.assertEqual(found["caps"], dev.where[(11, 42)])        # the caps lock row's first key
        self.assertEqual(found["scroll"], dev.where[(206, 7)])      # the top row, third of the last three
        self.assertNotIn("num", found)                              # a tenkeyless board has no Num Lock

    def test_a_qmk_keyboard_without_a_known_layout_gets_nothing(self):
        self.assertEqual(find_leds(Keyboard("qmk:x", "qmk", 60)), {})     # (no geometry: connect() leaves it out)

    def test_openrgb_by_the_names_it_gives(self):
        dev = openrgb(["Key: Escape", "Key: Caps Lock", "Key: A", "Key: Number Pad 1", "Key: Num Lock", "Key: Scroll Lock"])
        self.assertEqual(find_leds(dev), {"caps": 1, "num": 4, "scroll": 5})

    def test_openrgb_names_are_forgiving(self):
        dev = openrgb(["caps lock", "KEY:NUM LOCK"])
        self.assertEqual(find_leds(dev), {"caps": 0, "num": 1})

    def test_openrgb_without_names_for_them(self):
        self.assertEqual(find_leds(openrgb(["LED 1", "LED 2", "LED 3"])), {})

    def test_an_openrgb_zone_of_a_board_is_left_alone(self):
        self.assertEqual(find_leds(openrgb(["Key: Caps Lock"], zones=["ARGB 1"])), {})

    def test_razer_keyboard_grid(self):
        found = find_leds(razer())
        # pixels run column by column, 6 rows to a column: Caps Lock is row 3, column 1
        self.assertEqual(found, {"caps": 1 * 6 + 3, "num": 18 * 6 + 1, "scroll": 16 * 6 + 0})

    def test_other_razer_devices_and_other_grids_get_nothing(self):
        self.assertEqual(find_leds(razer(1, 15, "mousepad")), {})
        self.assertEqual(find_leds(razer(9, 7, "mouse")), {})
        self.assertEqual(find_leds(razer(4, 5, "keypad")), {})

    def test_steelseries_and_everything_else_gets_nothing(self):
        self.assertEqual(find_leds(Keyboard("steelseries:keyboard", "steelseries", 132)), {})
        self.assertEqual(find_leds(Keyboard("wled:1", "wled", 60)), {})
        self.assertEqual(find_leds(Keyboard("hue:1", "hue", 1)), {})
        self.assertEqual(find_leds(Keyboard("qmk:none", "qmk", 0)), {})


class Setup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.lk = self.m.locks
        self.lk._get = keys_down()
        self.kb = qmk()
        self.m._register(self.kb)

    def tearDown(self):
        self.m.locks.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def settings(self, **kw):
        self.m.config["settings"].update(kw)

    def stream(self, dev=None, brightness=100, **state):
        """The light in effect mode, and one frame of the engine with the look drawing `DARK`."""
        dev = dev or self.kb
        dev.streaming = True
        self.m.states[dev.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "rainbow",
                                                      "brightness": brightness, **state})
        from glowstage.effects import EFFECTS
        real = EFFECTS["rainbow"].render
        EFFECTS["rainbow"].render = lambda t, n, st, mem, ctx: [(10, 20, 30)] * n
        try:
            self.m.engine._last.clear()
            self.m.engine._frame(time.monotonic())
        finally:
            EFFECTS["rainbow"].render = real
        return dev.frames[-1]


class TheSetting(Setup):
    def test_off_by_default_and_all_three_locks(self):
        s = Config(Path(self.tmp.name) / "fresh.json")["settings"]
        self.assertFalse(s["lock_keys"])
        self.assertEqual(s["lock_keys_which"], ["caps", "num", "scroll"])
        self.assertEqual(s["lock_keys_color"], "")

    def test_cleaning_the_choices(self):
        self.assertEqual(lockkeys.clean_which(["scroll", "caps", "junk"]), ["caps", "scroll"])
        self.assertEqual(lockkeys.clean_which("caps"), [])
        self.assertEqual(lockkeys.clean_color(" #FFB400 "), "#ffb400")
        self.assertEqual(lockkeys.clean_color(None), "")
        with self.assertRaises(ValueError):
            lockkeys.clean_color("red")

    def test_nothing_is_shown_while_it_is_off(self):
        self.lk._on = frozenset()
        self.lk._get = keys_down("caps")
        self.assertIsNone(self.lk.overlay(self.kb, 100))
        frame = self.stream()
        self.assertEqual(set(frame), {(10, 20, 30)})

    def test_through_the_api(self):
        api = Api(SimpleNamespace(config=self.m.config, manager=self.m))
        self.assertTrue(api.set_setting("lock_keys", True)["ok"])
        self.assertTrue(self.m.config["settings"]["lock_keys"])
        self.assertTrue(api.set_setting("lock_keys_which", ["scroll", "caps", "nope"])["ok"])
        self.assertEqual(self.m.config["settings"]["lock_keys_which"], ["caps", "scroll"])
        self.assertTrue(api.set_setting("lock_keys_color", "#00ff64")["ok"])
        self.assertEqual(self.m.config["settings"]["lock_keys_color"], "#00ff64")
        self.assertFalse(api.set_setting("lock_keys_color", "green")["ok"])
        self.assertEqual(self.m.config["settings"]["lock_keys_color"], "#00ff64")
        self.assertEqual(api.set_setting("lock_keys", False)["ok"], True)

    def test_describe_says_which_lights_it_knows(self):
        self.m._register(Keyboard("wled:1", "wled", 60))
        self.settings(lock_keys=True)
        d = self.lk.describe()
        self.assertTrue(d["on"])
        self.assertEqual([k["id"] for k in d["keyboards"]], ["qmk:gx87"])
        self.assertEqual(d["keyboards"][0]["locks"], ["Caps Lock", "Scroll Lock"])

    def test_the_report_names_it(self):
        self.assertEqual(self.lk.summary(), "off")
        self.settings(lock_keys=True)
        self.assertIn("qmk:gx87", self.lk.summary())
        self.assertIn("Caps Lock", self.lk.summary())


class InEffects(Setup):
    def setUp(self):
        super().setUp()
        self.settings(lock_keys=True)
        self.lk._on = frozenset({"caps"})

    def test_the_key_glows_on_top_of_the_look(self):
        frame = self.stream()
        caps = find_leds(self.kb)["caps"]
        self.assertEqual(frame[caps], WHITE)
        self.assertEqual([c for i, c in enumerate(frame) if i != caps], [(10, 20, 30)] * (len(frame) - 1))

    def test_at_the_brightness_of_the_light(self):
        frame = self.stream(brightness=50)
        self.assertEqual(frame[find_leds(self.kb)["caps"]], (128, 128, 128))
        self.assertEqual(frame[0], (5, 10, 15))

    def test_the_night_limit_holds_for_the_key_too(self):
        self.kb.cap = 20
        frame = self.stream(brightness=100)
        self.assertEqual(frame[find_leds(self.kb)["caps"]], (51, 51, 51))

    def test_your_own_color(self):
        self.settings(lock_keys_color="#00ff64")
        self.assertEqual(self.stream()[find_leds(self.kb)["caps"]], (0, 255, 100))

    def test_two_locks_two_keys(self):
        self.lk._on = frozenset({"caps", "scroll"})
        frame = self.stream()
        leds = find_leds(self.kb)
        self.assertEqual((frame[leds["caps"]], frame[leds["scroll"]]), (WHITE, WHITE))
        self.assertEqual(sum(1 for c in frame if c == WHITE), 2)

    def test_a_lock_the_board_has_no_key_for_shows_nothing(self):
        self.lk._on = frozenset({"num"})
        self.assertEqual(set(self.stream()), {(10, 20, 30)})

    def test_it_comes_before_the_balance(self):
        self.kb.set_balance(warmth=50)           # warmer: less blue
        frame = self.stream()
        caps = find_leds(self.kb)["caps"]
        self.assertEqual(frame[caps], self.kb.balanced(WHITE))
        self.assertLess(frame[caps][2], 255)

    def test_it_comes_before_softening(self):
        self.settings(soft_flashes=True)
        self.stream()                            # the first frame is the look itself
        frame = self.stream()
        caps = find_leds(self.kb)["caps"]
        self.assertEqual(frame[caps], WHITE)     # (it was already there: nothing to soften)
        self.assertEqual(self.m.engine._live[self.kb.id][1][caps], WHITE)

    def test_the_look_is_not_changed_for_other_lights(self):
        strip = Keyboard("wled:1", "wled", 8)
        self.m._register(strip)
        frame = self.stream(strip)
        self.assertEqual(set(frame), {(10, 20, 30)})

    def test_the_look_keeps_no_key_in_its_own_memory(self):
        """Effects may hand out the same list each frame: it must come back clean once the lock is off."""
        self.stream()
        self.lk._on = frozenset()
        self.assertEqual(set(self.stream()), {(10, 20, 30)})

    def test_openrgb_keyboard_by_name(self):
        dev = openrgb(["Key: Escape", "Key: Caps Lock", "Key: A"])
        self.m._register(dev)
        frame = self.stream(dev)
        self.assertEqual(frame, [(10, 20, 30), WHITE, (10, 20, 30)])

    def test_razer_grid(self):
        dev = razer()
        self.m._register(dev)
        frame = self.stream(dev)
        self.assertEqual(frame[1 * 6 + 3], WHITE)
        self.assertEqual(sum(1 for c in frame if c == WHITE), 1)     # (num and scroll are off)


class OnAPlainColor(Setup):
    def setUp(self):
        super().setUp()
        self.settings(lock_keys=True)
        self.state = LightState.from_dict({"on": True, "mode": "color", "color": "#ff0000", "brightness": 50})

    def test_without_a_lock_it_is_the_plain_color_as_always(self):
        self.kb.apply(self.state)
        self.assertEqual(self.kb.colors, [((255, 0, 0), 50)])
        self.assertEqual(self.kb.frames, [])

    def test_with_a_lock_one_frame_with_the_key(self):
        self.lk._on = frozenset({"caps"})
        self.kb.apply(self.state)
        self.assertEqual(self.kb.colors, [])
        frame = self.kb.frames[-1]
        caps = find_leds(self.kb)["caps"]
        self.assertEqual(len(frame), self.kb.pixel_count)
        self.assertEqual(frame[caps], (128, 128, 128))
        self.assertEqual({c for i, c in enumerate(frame) if i != caps}, {(128, 0, 0)})
        self.assertEqual(self.kb.began, 1)           # (the keyboard is made ready for frames)
        self.assertFalse(self.kb.streaming)          # (a plain color is still not a stream: the engine leaves it)

    def test_the_balance_and_the_night_limit_hold(self):
        self.lk._on = frozenset({"caps"})
        self.kb.cap = 20
        self.kb.set_balance(warmth=50)
        self.kb.apply(self.state)
        frame = self.kb.frames[-1]
        caps = find_leds(self.kb)["caps"]
        self.assertEqual(frame[caps], self.kb.balanced((51, 51, 51)))
        self.assertEqual(frame[0], self.kb.balanced((51, 0, 0)))

    def test_a_light_that_is_off_shows_nothing(self):
        self.lk._on = frozenset({"caps"})
        self.kb.apply(self.state.patched({"on": False}))
        self.assertEqual(self.kb.frames, [])
        self.assertEqual(self.kb.colors, [(DARK, 0)])

    def test_other_lights_get_their_color_as_always(self):
        strip = Keyboard("wled:1", "wled", 8)
        self.m._register(strip)
        self.lk._on = frozenset({"caps"})
        strip.apply(self.state)
        self.assertEqual((strip.colors, strip.frames), ([((255, 0, 0), 50)], []))

    def test_the_glide_keeps_the_key(self):
        from glowstage.manager import DeviceWorker
        self.lk._on = frozenset({"caps"})
        worker = DeviceWorker(self.kb, lambda d, e: None)
        self.kb.glide = 0.1
        self.assertTrue(worker._glide((0, 0, 0), (255, 0, 0), self.state))
        caps = find_leds(self.kb)["caps"]
        self.assertTrue(self.kb.frames)
        self.assertTrue(all(f[caps] == (128, 128, 128) for f in self.kb.frames))


class Watching(Setup):
    """The thread, with a fake GetKeyState and the lights' own workers."""

    def setUp(self):
        super().setUp()
        self.sent = []
        self.m.workers[self.kb.id] = SimpleNamespace(submit=lambda st, instant=False: self.sent.append((st, instant)))
        self.m._applied.add(self.kb.id)
        self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#ff0000"})

    def alive(self):
        return any(t.name == "lockkeys" and t.is_alive() for t in threading.enumerate())

    def wait_for(self, check, seconds=3.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not check():
            time.sleep(0.02)
        return check()

    def test_not_running_while_the_setting_is_off(self):
        self.lk.sync()
        self.assertFalse(self.lk.running())

    def test_not_running_without_a_keyboard_it_knows(self):
        self.m.devices.clear()
        self.m._register(Keyboard("wled:1", "wled", 60))
        self.settings(lock_keys=True)
        self.lk.sync()
        self.assertFalse(self.lk.running())

    def test_not_running_while_the_keyboard_is_off_line(self):
        self.kb.online = False
        self.settings(lock_keys=True)
        self.lk.sync()
        self.assertFalse(self.lk.running())

    def test_not_running_with_no_lock_chosen(self):
        self.settings(lock_keys=True, lock_keys_which=[])
        self.lk.sync()
        self.assertFalse(self.lk.running())

    def test_it_starts_when_wanted_and_stops_when_not(self):
        self.settings(lock_keys=True)
        self.lk.sync()
        self.assertTrue(self.lk.running())
        self.settings(lock_keys=False)
        self.assertTrue(self.wait_for(lambda: not self.lk.running()))

    def test_one_thread_however_often_it_is_asked(self):
        self.settings(lock_keys=True)
        for _ in range(5):
            self.lk.sync()
        self.assertEqual(sum(1 for t in threading.enumerate() if t.name == "lockkeys"), 1)

    def test_a_change_of_the_lights_starts_it(self):
        """manager._changed (a light came online) is what keeps the watcher in step."""
        self.kb.online = False
        self.settings(lock_keys=True)
        self.lk.sync()
        self.assertFalse(self.lk.running())
        self.kb.online = True
        self.m._changed()
        self.assertTrue(self.lk.running())

    def test_a_lock_that_goes_on_is_seen_and_the_color_is_sent_again(self):
        self.settings(lock_keys=True)
        self.lk._get = keys_down("caps")
        self.lk.sync()
        self.assertTrue(self.wait_for(lambda: self.lk._on == {"caps"}))
        self.assertTrue(self.sent and self.sent[-1][1])        # instant: no glide
        self.assertEqual(self.sent[-1][0].color, "#ff0000")

    def test_and_when_it_goes_off_the_key_goes_with_it(self):
        self.settings(lock_keys=True)
        state = {"on": True}
        self.lk._get = lambda vk: 1 if state["on"] and vk == VK["caps"] else 0
        self.lk.poll()
        self.assertEqual(self.lk._on, {"caps"})
        self.sent.clear()
        state["on"] = False
        self.lk.poll()
        self.assertEqual(self.lk._on, frozenset())
        self.assertEqual(len(self.sent), 1)                    # sent its plain color once more
        self.assertIsNone(self.lk.overlay(self.kb, 100))
        self.kb.apply(LightState.from_dict({"on": True, "mode": "color", "color": "#ff0000"}))
        self.assertEqual(self.kb.frames, [])                   # and that is a plain color again

    def test_only_the_chosen_locks_count(self):
        self.settings(lock_keys=True, lock_keys_which=["scroll"])
        self.lk._get = keys_down("caps", "scroll")
        self.lk.poll()
        self.assertEqual(self.lk._on, {"scroll"})

    def test_nothing_is_sent_when_nothing_changed(self):
        self.settings(lock_keys=True)
        self.lk._get = keys_down("caps")
        self.lk.poll()
        self.sent.clear()
        self.lk.poll()
        self.assertEqual(self.sent, [])

    def test_switching_it_off_takes_the_key_off_at_once(self):
        self.settings(lock_keys=True)
        self.lk._get = keys_down("caps")
        self.lk.poll()
        self.sent.clear()
        self.settings(lock_keys=False)
        self.lk.changed()
        self.assertEqual(self.lk._on, frozenset())
        self.assertEqual(len(self.sent), 1)

    def test_lights_that_run_an_effect_or_their_own_lighting_or_were_never_driven_are_left_be(self):
        self.settings(lock_keys=True)
        self.lk._get = keys_down("caps")
        for patch, applied in (({"mode": "effect", "effect": "rainbow"}, True), ({"mode": "native", "native": "x"}, True),
                               ({}, False), ({"on": False}, True)):
            self.sent.clear()
            self.lk._on = frozenset()
            self.m.states[self.kb.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#ff0000", **patch})
            (self.m._applied.add if applied else self.m._applied.discard)(self.kb.id)
            self.lk.poll()
            self.assertEqual(self.sent, [], patch)

    def test_the_thread_ends_with_the_app(self):
        self.settings(lock_keys=True)
        self.lk.sync()
        self.assertTrue(self.lk.running())
        self.lk.stop()
        self.assertTrue(self.wait_for(lambda: not self.lk.running()))


if __name__ == "__main__":
    unittest.main()
