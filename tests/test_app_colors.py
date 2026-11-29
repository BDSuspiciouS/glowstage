import json
import os
import tempfile
import unittest

import numpy as np

from glowstage import appcolor, attention
from glowstage.appcolor import AppColor, NEUTRAL, START, TABLE, ignored, pick_color
from glowstage.config import DEFAULTS
from glowstage.effects import EFFECTS, Effect
from glowstage.state import LightState

FPS = 30
OWN = 4242


def icon(background=(0, 0, 0, 0), shapes=()):
    """A 32 x 32 icon: one background (red green blue alpha) and [(rows, columns, (r, g, b))] on it, opaque."""
    a = np.zeros((32, 32, 4), np.uint8)
    a[:, :] = background
    for rows, cols, (r, g, b) in shapes:
        a[rows, cols] = (r, g, b, 255)
    return a


def hue_of(color: str) -> float:
    import colorsys
    r, g, b = (int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hsv(r, g, b)[0] * 360


class Windows:
    """Stands in for Windows: the window in front, and the icon and name of any program."""
    def __init__(self, icons=None):
        self.front = None
        self.icons = icons or {}
        self.read = []

    def foreground(self):
        return self.front

    def icon(self, path):
        self.read.append(path)
        got = self.icons.get(os.path.basename(path).lower())
        if isinstance(got, Exception):
            raise got
        return got

    @staticmethod
    def name(path):
        return "Name of " + os.path.basename(path)

    def show(self, exe, cls="Window", pid=100):
        self.front = (rf"C:\Programs\{exe}", cls, pid)


def make(win=None, settings=None, cache_file=None):
    win = win or Windows()
    settings = {} if settings is None else settings
    return AppColor(lambda: settings, win.foreground, win.icon, win.name, cache_file, own_pid=OWN), win, settings


def ask(ac, now):
    got = ac.request(now)
    ac.wait()
    return got


def settle(ac, now):
    """Ask, let an icon finish, and ask again past the glide: the color that has settled."""
    ask(ac, now)
    ask(ac, now + 0.5)
    return ac.request(now + 2.0)["rgb"]


class TableTests(unittest.TestCase):
    def test_every_color_is_a_hex_color_for_a_lower_case_exe(self):
        for exe, (name, color) in TABLE.items():
            self.assertEqual(exe, exe.lower())
            self.assertTrue(name)
            self.assertRegex(color, r"^#[0-9a-f]{6}$", exe)

    def test_the_colors_of_the_attention_pulse_are_in_it(self):
        for name, exes, color in attention.PROGRAMS:
            for exe in exes:
                self.assertEqual(TABLE[exe], (name, color))
        self.assertEqual(TABLE["discord.exe"][1], "#5865f2")
        self.assertEqual(TABLE["steam.exe"][1], "#66c0f4")

    def test_well_known_programs(self):
        for exe, color in (("spotify.exe", "#1db954"), ("code.exe", "#2f80ed"), ("chrome.exe", "#4285f4"),
                           ("msedge.exe", "#0f9d58"), ("firefox.exe", "#ff7139"), ("photoshop.exe", "#31a8ff"),
                           ("illustrator.exe", "#ff9a00"), ("obs64.exe", "#a8a8ff")):
            self.assertEqual(TABLE[exe][1], color)

    def test_explorer_is_a_neutral_warm_white(self):
        r, g, b = (int(TABLE["explorer.exe"][1][i:i + 2], 16) for i in (1, 3, 5))
        self.assertGreater(min(r, g, b), 200)
        self.assertGreaterEqual(r, g)
        self.assertGreaterEqual(g, b)

    def test_a_program_in_the_table_is_never_read_for_its_icon(self):
        ac, win, _ = make()
        win.show("spotify.exe")
        got = ask(ac, 0.0)
        self.assertEqual(win.read, [])
        self.assertEqual(got["name"], "Spotify")
        self.assertEqual(ac.request(5.0)["rgb"], (0x1d, 0xb9, 0x54))


class PickTests(unittest.TestCase):
    def test_a_blue_icon_on_transparency_is_blue(self):
        got = pick_color(icon(shapes=[(slice(6, 26), slice(6, 26), (30, 100, 220))]))
        self.assertRegex(got, r"^#[0-9a-f]{6}$")
        self.assertTrue(205 <= hue_of(got) <= 230, got)

    def test_the_color_of_what_is_transparent_does_not_count(self):
        a = icon(background=(255, 0, 0, 0), shapes=[(slice(8, 24), slice(8, 24), (30, 200, 80))])
        self.assertTrue(110 <= hue_of(pick_color(a)) <= 150)

    def test_a_mostly_white_icon_with_a_red_accent_is_red(self):
        a = icon(background=(255, 255, 255, 255), shapes=[(slice(12, 20), slice(12, 20), (220, 30, 40))])
        got = pick_color(a)
        self.assertTrue(hue_of(got) <= 8 or hue_of(got) >= 352, got)

    def test_a_black_icon_with_a_green_accent_is_green(self):
        a = icon(background=(8, 8, 8, 255), shapes=[(slice(10, 22), slice(4, 28), (40, 220, 90))])
        self.assertTrue(110 <= hue_of(pick_color(a)) <= 150)

    def test_the_most_common_hue_wins(self):
        a = icon(shapes=[(slice(2, 30), slice(2, 30), (230, 40, 40)), (slice(10, 16), slice(10, 16), (40, 60, 230))])
        got = pick_color(a)
        self.assertTrue(hue_of(got) <= 10 or hue_of(got) >= 350, got)

    def test_a_dark_color_is_lifted_to_a_usable_brightness(self):
        got = pick_color(icon(shapes=[(slice(4, 28), slice(4, 28), (10, 30, 70))]))
        self.assertGreaterEqual(max(int(got[i:i + 2], 16) for i in (1, 3, 5)), 0.85 * 255)
        self.assertTrue(205 <= hue_of(got) <= 230)

    def test_a_pale_color_keeps_some_color(self):
        got = pick_color(icon(shapes=[(slice(4, 28), slice(4, 28), (120, 70, 70))]))
        rgb = [int(got[i:i + 2], 16) for i in (1, 3, 5)]
        self.assertGreater((max(rgb) - min(rgb)) / max(rgb), 0.5)

    def test_a_grey_icon_has_no_color(self):
        a = icon(background=(0, 0, 0, 0), shapes=[(slice(4, 28), slice(4, 28), (120, 120, 124)),
                                                  (slice(10, 20), slice(10, 20), (240, 240, 240))])
        self.assertIsNone(pick_color(a))

    def test_white_black_and_empty_icons_have_no_color(self):
        self.assertIsNone(pick_color(icon(background=(255, 255, 255, 255))))
        self.assertIsNone(pick_color(icon(background=(0, 0, 0, 255))))
        self.assertIsNone(pick_color(icon()))
        self.assertIsNone(pick_color(np.zeros((0, 0, 4), np.uint8)))
        self.assertIsNone(pick_color(None))
        self.assertIsNone(pick_color(np.zeros((32, 32, 3), np.uint8)))

    def test_a_few_stray_pixels_are_not_a_color(self):
        a = icon(background=(200, 200, 200, 255), shapes=[(slice(0, 1), slice(0, 3), (255, 0, 0))])
        self.assertIsNone(pick_color(a))

    def test_a_grey_icon_gets_the_neutral_color(self):
        ac, win, _ = make(Windows({"grey.exe": icon(background=(0, 0, 0, 0), shapes=[(slice(4, 28), slice(4, 28), (110, 110, 110))])}))
        win.show("grey.exe")
        self.assertEqual(settle(ac, 0.0), tuple(int(NEUTRAL[i:i + 2], 16) for i in (1, 3, 5)))

    def test_a_program_that_has_no_icon_or_fails_gets_the_neutral_color_too(self):
        for got in (None, OSError("no icon")):
            ac, win, _ = make(Windows({"odd.exe": got}))
            win.show("odd.exe")
            self.assertEqual(settle(ac, 0.0), tuple(int(NEUTRAL[i:i + 2], 16) for i in (1, 3, 5)))

    def test_the_neutral_color_is_a_warm_white(self):
        r, g, b = (int(NEUTRAL[i:i + 2], 16) for i in (1, 3, 5))
        self.assertTrue(min(r, g, b) > 190 and r >= g >= b)


class CacheTests(unittest.TestCase):
    def blue_app(self):
        return Windows({"blue.exe": icon(shapes=[(slice(4, 28), slice(4, 28), (30, 100, 220))])})

    def test_an_icon_is_read_once_per_program(self):
        ac, win, _ = make(self.blue_app())
        win.show("blue.exe")
        for i in range(8):
            ask(ac, i * 1.0)
        self.assertEqual(len(win.read), 1)
        self.assertEqual(ac.asked, 1)

    def test_the_color_comes_from_the_icon_and_the_name_from_the_program(self):
        ac, win, _ = make(self.blue_app())
        win.show("blue.exe")
        ask(ac, 0.0)
        ask(ac, 0.5)
        got = ac.request(3.0)
        self.assertEqual(got["name"], "Name of blue.exe")
        self.assertTrue(205 <= hue_of("#%02x%02x%02x" % got["rgb"]) <= 230)

    def test_until_it_is_read_the_lights_keep_their_color(self):
        win = self.blue_app()
        win.show("spotify.exe")
        ac, _, _ = make(win)
        before = settle(ac, 0.0)
        win.show("blue.exe")
        self.assertEqual(ac.request(10.0)["rgb"], before)    # (asked: the thread starts; nothing has changed yet)

    def test_it_is_remembered_in_a_file_for_the_next_run(self):
        with tempfile.TemporaryDirectory() as d:
            file = os.path.join(d, "app_colors.json")
            ac, win, _ = make(self.blue_app(), cache_file=file)
            win.show("blue.exe")
            first = settle(ac, 0.0)
            self.assertTrue(os.path.exists(file))
            again, win2, _ = make(self.blue_app(), cache_file=file)
            win2.show("blue.exe")
            second = settle(again, 0.0)
            self.assertEqual((first, win2.read), (second, []))        # (not read again)

    def test_a_broken_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            file = os.path.join(d, "app_colors.json")
            for text in ("", "not json", "[]", '{"items": 5}', '{"items": {"a": {"c": "red"}, "b": 4}}'):
                with open(file, "w", encoding="utf-8") as f:
                    f.write(text)
                ac, win, _ = make(self.blue_app(), cache_file=file)
                win.show("blue.exe")
                settle(ac, 0.0)
                self.assertEqual(len(win.read), 1, text)

    def test_the_file_stays_small(self):
        with tempfile.TemporaryDirectory() as d:
            file = os.path.join(d, "app_colors.json")
            win = Windows({f"app{i}.exe": icon(shapes=[(slice(4, 28), slice(4, 28), (30, 100, 220))]) for i in range(appcolor.CACHE_MAX + 25)})
            ac, _, _ = make(win, cache_file=file)
            for i in range(appcolor.CACHE_MAX + 25):
                win.show(f"app{i}.exe")
                ask(ac, i * 1.0)
            with open(file, encoding="utf-8") as f:
                items = json.load(f)["items"]
            self.assertEqual(len(items), appcolor.CACHE_MAX)
            self.assertIn(rf"c:\programs\app{appcolor.CACHE_MAX + 24}.exe", [k.split("|")[0] for k in items])   # (the newest stay)
            self.assertNotIn(r"c:\programs\app0.exe", [k.split("|")[0] for k in items])

    def test_an_updated_program_is_read_again(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "tool.exe")
            open(path, "wb").close()
            win = Windows({"tool.exe": icon(shapes=[(slice(4, 28), slice(4, 28), (30, 100, 220))])})
            ac, _, _ = make(win)
            win.front = (path, "Window", 1)
            ask(ac, 0.0)
            os.utime(path, (1_000_000, 1_000_000))
            ask(ac, 1.0)
            self.assertEqual(len(win.read), 2)

    def test_it_works_with_nothing_on_disk(self):
        ac, win, _ = make(self.blue_app(), cache_file=None)
        win.show("blue.exe")
        self.assertTrue(settle(ac, 0.0))


class GlideTests(unittest.TestCase):
    def frames(self, ac, start, seconds):
        return [ac.request(start + i / FPS)["rgb"] for i in range(int(seconds * FPS) + 1)]

    def test_a_change_of_program_glides_over_about_a_second(self):
        ac, win, _ = make()
        win.show("spotify.exe")
        settle(ac, 0.0)                                   # green, settled
        win.show("discord.exe")
        frames = self.frames(ac, 10.0, 1.5)
        self.assertEqual(frames[0], (0x1d, 0xb9, 0x54))
        self.assertEqual(frames[-1], (0x58, 0x65, 0xf2))
        steps = [max(abs(a - b) for a, b in zip(p, q)) for p, q in zip(frames, frames[1:])]
        self.assertLessEqual(max(steps), 12)               # (no jumps: a small step per frame)
        self.assertGreater(sum(1 for s in steps if s), 20)   # (and it really is a glide, not a cut)
        arrived = frames.index(frames[-1])
        self.assertTrue(0.8 * FPS <= arrived <= 1.2 * FPS, arrived)

    def test_the_glide_is_smooth_from_black_to_white_too(self):
        ac, _, _ = make()
        ac._from, ac._to, ac._t0 = (0.0, 0.0, 0.0), (255.0, 255.0, 255.0), 0.0
        frames = self.frames(ac, 0.0, 1.2)
        self.assertLessEqual(max(abs(p[0] - q[0]) for p, q in zip(frames, frames[1:])), 14)
        self.assertTrue(all(p[0] <= q[0] for p, q in zip(frames, frames[1:])))     # (one way, no overshoot)

    def test_a_second_change_in_mid_glide_goes_on_from_where_it_is(self):
        ac, win, _ = make()
        win.show("spotify.exe")
        settle(ac, 0.0)
        win.show("discord.exe")
        frames = self.frames(ac, 10.0, 0.5)
        win.show("firefox.exe")
        more = self.frames(ac, 10.0 + 0.5 + 1 / FPS, 1.5)
        steps = [max(abs(a - b) for a, b in zip(p, q)) for p, q in zip([frames[-1]] + more, more)]
        self.assertLessEqual(max(steps), 12)
        self.assertEqual(more[-1], (0xff, 0x71, 0x39))

    def test_the_same_program_again_does_not_restart_the_glide(self):
        ac, win, _ = make()
        win.show("spotify.exe")
        settle(ac, 0.0)
        for i in range(20):
            self.assertEqual(ac.request(10.0 + i * 0.1)["rgb"], (0x1d, 0xb9, 0x54))

    def test_the_first_color_starts_from_a_soft_warm_white(self):
        ac, win, _ = make()
        self.assertEqual(ac.request(0.0)["rgb"], tuple(int(START[i:i + 2], 16) for i in (1, 3, 5)))
        self.assertEqual(ac.request(0.0)["name"], "")


class FrontTests(unittest.TestCase):
    def test_it_asks_for_the_window_in_front_a_few_times_a_second_only(self):
        calls = []
        win = Windows()
        win.show("spotify.exe")
        ac = AppColor(lambda: {}, lambda: calls.append(1) or win.front, win.icon, win.name, None, own_pid=OWN)
        for i in range(FPS * 4):                           # four seconds of frames
            ac.request(i / FPS)
        self.assertLessEqual(len(calls), 4 * 4 + 1)
        self.assertGreaterEqual(len(calls), 4 * 3)

    def test_glowstages_own_window_keeps_the_last_color(self):
        ac, win, _ = make()
        win.show("spotify.exe")
        settle(ac, 0.0)
        for exe, pid in (("glowstage.exe", 5), ("pythonw.exe", OWN), ("python.exe", OWN)):
            win.show(exe, pid=pid)
            self.assertEqual(ac.request(20.0 + pid)["rgb"], (0x1d, 0xb9, 0x54))
            self.assertEqual(ac.request(20.0 + pid)["name"], "Spotify")
        self.assertEqual(win.read, [])

    def test_the_taskbar_the_desktop_and_the_lock_screen_keep_the_last_color(self):
        ac, win, _ = make()
        win.show("discord.exe")
        settle(ac, 0.0)
        shown = ac.request(30.0)["rgb"]
        for exe, cls in (("explorer.exe", "Shell_TrayWnd"), ("explorer.exe", "Shell_SecondaryTrayWnd"),
                         ("explorer.exe", "Progman"), ("explorer.exe", "WorkerW"), ("lockapp.exe", "Windows.UI.Core.CoreWindow"),
                         ("logonui.exe", "x"), ("searchhost.exe", "x"), ("startmenuexperiencehost.exe", "x")):
            win.show(exe, cls)
            self.assertEqual(ac.request(40.0)["rgb"], shown, (exe, cls))
        win.front = None                                   # (no window at all: the lock screen, a moment between two)
        self.assertEqual(ac.request(50.0)["rgb"], shown)

    def test_a_program_whose_path_cannot_be_read_keeps_the_last_color(self):
        ac, win, _ = make()
        win.show("discord.exe")
        settle(ac, 0.0)
        win.front = ("", "Window", 77)
        self.assertEqual(ac.request(30.0)["rgb"], (0x58, 0x65, 0xf2))

    def test_a_file_explorer_window_is_the_neutral_warm_white(self):
        ac, win, _ = make()
        win.show("explorer.exe", "CabinetWClass")
        self.assertEqual(settle(ac, 0.0), (0xf0, 0xe4, 0xd2))

    def test_the_rules_for_ignoring(self):
        self.assertTrue(ignored("glowstage.exe"))
        self.assertTrue(ignored("python.exe", "x", 7, own_pid=7))
        self.assertFalse(ignored("python.exe", "x", 7, own_pid=8))
        self.assertTrue(ignored("explorer.exe", "Shell_TrayWnd"))
        self.assertFalse(ignored("explorer.exe", "CabinetWClass"))
        self.assertFalse(ignored("discord.exe", "Chrome_WidgetWin_1"))
        self.assertTrue(ignored(""))

    def test_an_error_in_asking_windows_leaves_the_color_alone(self):
        def boom():
            raise OSError("no window station")
        ac = AppColor(lambda: {}, boom, lambda p: None, lambda p: "", None, own_pid=OWN)
        self.assertEqual(ac.request(0.0)["rgb"], tuple(int(START[i:i + 2], 16) for i in (1, 3, 5)))


class OptionTests(unittest.TestCase):
    def blue_app(self):
        return Windows({"blue.exe": icon(shapes=[(slice(4, 28), slice(4, 28), (30, 100, 220))])})

    def test_the_defaults(self):
        s = DEFAULTS["settings"]
        self.assertEqual((s["app_color_other"], s["app_color_pick"]), ("icon", "#3a6bff"))
        ac, _, _ = make()
        self.assertEqual((ac.other(), ac.pick()), ("icon", "#3a6bff"))

    def test_other_programs_take_their_icons_color_by_default(self):
        ac, win, _ = make(self.blue_app())
        win.show("blue.exe")
        self.assertTrue(205 <= hue_of("#%02x%02x%02x" % settle(ac, 0.0)) <= 230)

    def test_one_color_I_pick_is_used_for_other_programs_and_their_icons_are_not_read(self):
        ac, win, _ = make(self.blue_app(), {"app_color_other": "color", "app_color_pick": "#ff00aa"})
        win.show("blue.exe")
        self.assertEqual(settle(ac, 0.0), (255, 0, 170))
        self.assertEqual(win.read, [])
        self.assertEqual(ac.describe()["name"], "Name of blue.exe")

    def test_the_table_still_wins_with_one_color_picked(self):
        ac, win, _ = make(settings={"app_color_other": "color", "app_color_pick": "#ff00aa"})
        win.show("spotify.exe")
        self.assertEqual(settle(ac, 0.0), (0x1d, 0xb9, 0x54))

    def test_changing_the_option_changes_the_color_at_once_and_glides(self):
        ac, win, settings = make(self.blue_app())
        win.show("blue.exe")
        icon_color = settle(ac, 0.0)
        settings.update(app_color_other="color", app_color_pick="#ff8800")
        ask(ac, 10.0)
        self.assertEqual(ac.request(10.0)["rgb"], icon_color)         # (glides from where it was)
        self.assertEqual(ac.request(12.0)["rgb"], (255, 136, 0))

    def test_nonsense_in_the_settings_falls_back(self):
        ac, _, _ = make(settings={"app_color_other": "purple", "app_color_pick": "blue"})
        self.assertEqual((ac.other(), ac.pick()), ("icon", "#3a6bff"))
        self.assertEqual(appcolor.clean_pick("#ABCDEF"), "#abcdef")
        self.assertEqual(appcolor.clean_other("color"), "color")

    def test_describe_says_what_the_options_show(self):
        ac, win, _ = make()
        self.assertEqual(ac.describe(), {"name": "", "color": "", "other": "icon", "pick": "#3a6bff"})
        win.show("discord.exe")
        ask(ac, 0.0)
        self.assertEqual(ac.describe(), {"name": "Discord", "color": "#5865f2", "other": "icon", "pick": "#3a6bff"})


class LookTests(unittest.TestCase):
    def setUp(self):
        self.fx = EFFECTS["app_color"]

    def test_the_look_is_there(self):
        self.assertIsInstance(self.fx, Effect)
        d = self.fx.describe()
        self.assertEqual((d["id"], d["name"], d["uses"], d["group"], d["flows"]),
                         ("app_color", "The app you're in", [], "animation", False))

    def test_it_is_one_calm_color_on_every_pixel(self):
        st = LightState(mode="effect", effect="app_color")
        out = self.fx.render(0.0, 12, st, {}, {"appcolor": {"rgb": (88, 101, 242), "name": "Discord"}})
        self.assertEqual(out, [(88, 101, 242)] * 12)
        self.assertEqual(self.fx.render(5.0, 12, st, {}, {"appcolor": {"rgb": (88, 101, 242)}}), out)    # (it doesn't move)

    def test_without_a_program_yet_it_is_the_soft_warm_white(self):
        st = LightState(mode="effect", effect="app_color")
        self.assertEqual(self.fx.render(0.0, 3, st, {}, {}), [tuple(int(START[i:i + 2], 16) for i in (1, 3, 5))] * 3)
        self.assertEqual(self.fx.render(0.0, 0, st, {}, {}), [])

    def test_it_only_asks_when_a_light_shows_it(self):
        from glowstage import engine
        with open(engine.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertRegex(src, r'any\(st\.effect == "app_color" for _, st in targets\):\s+ctx\["appcolor"\]')

    def test_the_options_are_checked_by_the_window_call(self):
        from glowstage import api
        with open(api.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertIn('key == "app_color_other"', src)
        self.assertIn('key == "app_color_pick"', src)
        self.assertRegex(src, r'"appColor": self\._m\.engine\.appcolor\.describe\(\)')


if __name__ == "__main__":
    unittest.main()
