"""Color-blind friendly signals (signals.py): the one table of signal colors, the setting, and what the
window and the phone do with it. The modules that use it have their own tests (test_ok_to_wake, test_focus,
test_timer_keys, test_micmute, test_volume_keys, test_sound_alerts, test_dota, test_warthunder, test_racing)."""

import colorsys
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import engine, signals
from glowstage.colors import hex_to_rgb, rgb_to_hex
from glowstage.config import DEFAULTS, Config
from glowstage.manager import DeviceManager
from glowstage.remote import Remote

UI = Path(__file__).resolve().parent.parent / "glowstage" / "ui"
OKABE_ITO = {"orange": "#E69F00", "sky blue": "#56B4E9", "bluish green": "#009E73", "yellow": "#F0E442",
             "blue": "#0072B2", "vermillion": "#D55E00", "reddish purple": "#CC79A7"}


def hue(rgb):
    return colorsys.rgb_to_hsv(*(c / 255 for c in rgb))[0] * 360


def is_greenish(rgb):
    return 70 <= hue(rgb) <= 150 and max(rgb) > 0       # (green; a bluish green, hue 160 and up, is Okabe-Ito's own)


def is_reddish(rgb):
    h = hue(rgb)
    return (h <= 12 or h >= 345) and max(rgb) > 0


class TheTable(unittest.TestCase):
    def test_every_signal_has_a_usual_and_a_colour_blind_friendly_color(self):
        for name, (usual, friendly) in signals.SIGNALS.items():
            for color in (usual, friendly):
                self.assertEqual(len(color), 3, name)
                self.assertTrue(all(isinstance(c, int) and 0 <= c <= 255 for c in color), name)

    def test_no_friendly_color_is_green_or_red(self):
        for name, (usual, friendly) in signals.SIGNALS.items():
            self.assertFalse(is_greenish(friendly), (name, friendly))
            self.assertFalse(is_reddish(friendly), (name, friendly))

    def test_the_signals_that_change_were_green_or_red(self):
        for name, (usual, friendly) in signals.SIGNALS.items():
            if usual != friendly:
                self.assertTrue(is_greenish(usual) or is_reddish(usual) or name in ("wt_low", "wt_mid", "break"), name)

    def test_the_colors_are_the_okabe_ito_ones_adjusted_for_leds(self):
        # (not the exact values: a LED needs more saturation, and blue less light) but in the same family
        blue, sky, vermillion = (hex_to_rgb(OKABE_ITO[k]) for k in ("blue", "sky blue", "vermillion"))
        self.assertLess(abs(hue(signals.pick("break", True)) - hue(sky)), 15)
        self.assertLess(abs(hue(signals.pick("rev_low", True)) - hue(blue)), 25)
        self.assertLess(abs(hue(signals.pick("stop", True)) - hue(vermillion)), 20)
        self.assertLess(abs(hue(signals.pick("rev_high", True)) - hue(vermillion)), 20)

    def test_the_usual_colors_are_what_the_modules_always_used(self):
        self.assertEqual(signals.pick("stop", False), (255, 0, 0))
        self.assertEqual(rgb_to_hex(signals.pick("break", False)), "#4fd1a5")
        self.assertEqual(signals.pick("go", False), (60, 200, 100))
        self.assertEqual(signals.pick("sound_phone", False), hex_to_rgb("#25d366"))
        self.assertEqual(signals.pick("rev_low", False), (0, 255, 40))
        self.assertEqual(signals.pick("side_radiant", False), (40, 225, 70))

    def test_an_led_blue_for_a_calm_lamp_is_not_a_full_blue(self):
        r, g, b = signals.pick("go", True)
        self.assertTrue(b > g > r)
        self.assertLess(r + g + b, 255 * 2)                  # (and the lamp shows it dim: oktowake.BLUE_BRIGHT)

    def test_rgb_and_hex_follow_the_setting(self):
        self.assertEqual(signals.rgb("stop", {"colorblind_signals": True}), signals.pick("stop", True))
        self.assertEqual(signals.rgb("stop", {"colorblind_signals": False}), (255, 0, 0))
        self.assertEqual(signals.hex_color("stop", {}), "#ff0000")
        self.assertEqual(signals.hex_color("stop", {"colorblind_signals": True}), "#ff6900")


class TheSetting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def test_it_is_off_by_default(self):
        self.assertIs(DEFAULTS["settings"]["colorblind_signals"], False)
        self.assertIs(self.m.config["settings"]["colorblind_signals"], False)
        self.assertFalse(signals.active(self.m))

    def test_active_reads_the_manager_a_dict_or_nothing(self):
        self.assertFalse(signals.active())
        self.assertFalse(signals.active(None))
        self.assertFalse(signals.active(object()))
        self.assertFalse(signals.active({}))
        self.assertFalse(signals.active(SimpleNamespace(config=None)))
        self.assertTrue(signals.active({"colorblind_signals": True}))
        self.m.config["settings"]["colorblind_signals"] = True
        self.assertTrue(signals.active(self.m))
        self.m.config["settings"]["colorblind_signals"] = False       # (live: no restart)
        self.assertFalse(signals.active(self.m))

    def test_it_is_a_switch_the_window_can_turn_over(self):
        # (api.set_setting takes a bool setting only as on or off: tests/test_upgrade checks it on real old files)
        self.assertIsInstance(DEFAULTS["settings"]["colorblind_signals"], bool)

    def test_the_engine_hands_it_to_the_looks(self):
        self.assertIn("signals.active(self.manager)", Path(engine.__file__).read_text(encoding="utf-8"))


class TheWindowAndThePhone(unittest.TestCase):
    def read(self, name):
        return (UI / name).read_text(encoding="utf-8")

    def test_the_setting_sits_next_to_soften_flashes_with_one_plain_line(self):
        js = self.read("setup.js")
        soft, blind = js.index('row("soft_flashes"'), js.index('row("colorblind_signals", "Color-blind friendly signals")')
        self.assertLess(soft, blind)
        self.assertLess(blind - soft, 1000)
        self.assertIn("Signals that tell red from green use orange and blue instead.", js)
        self.assertNotIn("!", "Color-blind friendly signals" + "Signals that tell red from green use orange and blue instead.")

    def test_the_window_puts_a_class_on_the_body_and_the_css_swaps_its_status_colors(self):
        self.assertIn('document.body.classList.toggle("cb", !!on)', self.read("app.js"))
        css = self.read("style.css")
        for selector in ("body.cb {", ':root[data-theme="light"] body.cb {', ':root[data-theme="system"] body.cb {'):
            self.assertIn(selector, css)
        dark = re.search(r"body\.cb \{([^}]*)\}", css).group(1)
        for name in ("--ok", "--danger"):
            self.assertIn(name, dark)
        ok = re.search(r"--ok:\s*(#[0-9a-f]{6})", dark).group(1)
        self.assertFalse(is_greenish(hex_to_rgb(ok)))

    def test_status_dots_are_shapes_not_only_colors(self):
        css = self.read("style.css")
        self.assertIn("clip-path: polygon", css.split(".dev-dot.is-warn")[1].split("}")[0])       # a warning is a triangle
        self.assertIn("box-shadow: inset", css.split(".dev-dot {")[1].split("}")[0])               # off is a ring
        js = self.read("setup.js")
        self.assertGreaterEqual(js.count('role: "img", "aria-label"'), 3)        # the dots that have no word beside them say it
        self.assertIn('class="live-dot" role="img" aria-label=', self.read("index.html"))

    def test_the_check_marks_have_a_symbol_each(self):
        self.assertIn('const CHECK_MARKS = { ok: "\\u2713", warn: "!", bad: "\\u2715"', self.read("setup.js"))

    def test_the_phone_page_follows_the_setting_too(self):
        html = self.read("phone.html")
        self.assertIn('document.body.classList.toggle("cb", !!s.colorblind)', html)
        self.assertIn("body.cb { --danger:", html)

    def test_the_browser_preview_has_the_setting(self):
        self.assertIn("colorblind_signals: /[?&]colorblind/.test(location.search)", self.read("mock.js"))

    def test_the_window_can_find_it_with_quick_search(self):
        self.assertIn('go: "colorblind_signals"', self.read("commands.js"))


class ThePhoneState(unittest.TestCase):
    def test_the_state_says_whether_it_is_on(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        config = Config(Path(tmp.name) / "config.json")
        m = DeviceManager(config)
        self.addCleanup(m._stop.set)
        remote = Remote(m, config, host="127.0.0.1")        # (not switched on: no server, only the state it would send)
        self.assertIs(remote.state()["colorblind"], False)
        config["settings"]["colorblind_signals"] = True
        self.assertIs(remote.state()["colorblind"], True)


if __name__ == "__main__":
    unittest.main()
