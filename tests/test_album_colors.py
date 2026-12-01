"""Album colors: the look in the colors of the cover of what the PC is playing (glowstage/albumcolors.py).
Nothing here starts PowerShell or touches a real light: the reader is a stand-in that the test drives,
the covers are pictures made here with Pillow, and the one DeviceManager has no providers started."""

import colorsys
import io
import json
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from glowstage import albumcolors
from glowstage.albumcolors import AlbumColors, GLIDE, MAX_LINE, NEUTRAL_PALETTE, neutral_slots, palette_of, read_lines, slots
from glowstage.config import Config
from glowstage.effects import EFFECTS
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from tests import test_lock_keys as lk

FPS = 30
LOOK = EFFECTS["album_colors"]
STAGE = {"flow": True, "span": (0.0, 1.0, "front")}
RED, GREEN, BLUE = "#ff2020", "#20ff20", "#2020ff"


def rgb(hexed):
    return tuple(int(hexed[i:i + 2], 16) for i in (1, 3, 5))


def hue_of(hexed):
    return colorsys.rgb_to_hsv(*(v / 255 for v in rgb(hexed)))[0] * 360


def peak_of(hexed):
    return max(rgb(hexed))


def bands(*colors, size=96):
    """A cover of vertical bands, one for each color."""
    img = Image.new("RGB", (size, size))
    width = size // len(colors)
    for i, c in enumerate(colors):
        img.paste(c, (i * width, 0, size if i == len(colors) - 1 else (i + 1) * width, size))
    return img


class Reader:
    """Stands in for the PowerShell reader: counts starts and stops, and can be made to die."""
    def __init__(self, log, on_line, fail=False):
        self.on_line, self.up, self.fail, self.log = on_line, False, fail, log

    def start(self):
        if self.fail:
            raise OSError("no PowerShell")
        self.up = True
        self.log.append("start")

    def alive(self):
        return self.up

    def stop(self):
        self.up = False
        self.log.append("stop")


class Rig:
    """An AlbumColors with a reader of its own, and the colors a cover "has" set by the test."""
    def __init__(self, palette=(RED, GREEN, BLUE), fail=False):
        self.log, self.readers, self.palette, self.loaded, self.fail = [], [], list(palette), [], fail
        self.ac = AlbumColors(reader_factory=self.make, load=self.load, cover_file=Path("C:/data/album_cover.img"))

    def make(self, on_line):
        r = Reader(self.log, on_line, self.fail)
        self.readers.append(r)
        return r

    def load(self, path):
        self.loaded.append(path)
        if isinstance(self.palette, Exception):
            raise self.palette
        return list(self.palette)

    def says(self, title="Song", artist="Artist", cover=True):
        line = {"title": title, "artist": artist, "app": "Spotify.exe"}
        if cover:
            line["cover"] = "C:/data/album_cover.img"
        self.ac._on_line(json.dumps(line))

    @property
    def starts(self):
        return self.log.count("start")


def at(ac, now):
    return ac.request(now)["colors"]


class PickingColors(unittest.TestCase):
    def test_a_colorful_cover_gives_its_colors_left_to_right(self):
        got = palette_of(bands((220, 30, 30), (30, 200, 60), (40, 70, 230)))
        self.assertEqual(len(got), 3)
        self.assertTrue(hue_of(got[0]) < 12 or hue_of(got[0]) > 348, got)
        self.assertTrue(100 < hue_of(got[1]) < 150, got)
        self.assertTrue(215 < hue_of(got[2]) < 250, got)
        for c in got:
            self.assertGreaterEqual(peak_of(c), 0.7 * 255 - 1)       # (made for LEDs)

    def test_never_more_than_five(self):
        many = bands((230, 30, 30), (230, 200, 30), (30, 200, 60), (30, 200, 220), (40, 70, 230), (200, 40, 220), (240, 120, 20))
        self.assertTrue(1 <= len(palette_of(many)) <= 5)

    def test_a_grey_cover_is_a_neutral_warm_white(self):
        got = palette_of(Image.new("RGB", (64, 64), (128, 128, 128)))
        self.assertEqual(len(got), 1)
        r, g, b = rgb(got[0])
        self.assertTrue(r >= g >= b, got)           # (warm, not blue-grey)
        self.assertGreater(b, 90)
        self.assertGreaterEqual(r, 0.7 * 255 - 1)   # (and bright enough to light a room)

    def test_a_dark_grey_cover_is_lifted_too(self):
        got = palette_of(Image.new("RGB", (64, 64), (40, 40, 40)))
        self.assertGreaterEqual(peak_of(got[0]), 0.7 * 255 - 1)
        r, g, b = rgb(got[0])
        self.assertTrue(r >= g >= b)

    def test_a_black_cover_still_gives_a_usable_warm_light(self):
        got = palette_of(Image.new("RGB", (64, 64), (0, 0, 0)))
        self.assertEqual(len(got), 1)
        self.assertGreaterEqual(peak_of(got[0]), 0.7 * 255 - 1)
        r, g, b = rgb(got[0])
        self.assertTrue(r >= g >= b)

    def test_a_very_dark_blue_cover_keeps_its_hue_and_is_lifted(self):
        got = palette_of(Image.new("RGB", (64, 64), (4, 10, 30)))
        self.assertTrue(205 < hue_of(got[0]) < 235, got)
        self.assertGreaterEqual(peak_of(got[0]), 0.7 * 255 - 1)

    def test_a_dark_cover_with_one_bright_color_is_that_color(self):
        img = Image.new("RGB", (96, 96), (6, 6, 6))
        img.paste((250, 160, 20), (20, 20, 80, 80))
        got = palette_of(img)
        self.assertTrue(any(25 < hue_of(c) < 50 for c in got), got)

    def test_every_color_is_a_lower_case_hex_color(self):
        for img in (bands((220, 30, 30), (40, 70, 230)), Image.new("RGB", (8, 8), (90, 90, 90)), Image.new("RGB", (8, 8))):
            for c in palette_of(img):
                self.assertRegex(c, r"^#[0-9a-f]{6}$")

    def test_a_file_that_is_a_picture_and_one_that_is_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            good, bad = Path(tmp) / "cover.img", Path(tmp) / "bad.img"
            bands((220, 30, 30), (40, 70, 230)).save(good, "PNG")      # (any format: the file has no extension that says which)
            bad.write_bytes(b"this is not a picture")
            self.assertEqual(len(albumcolors.read_palette(good)), 2)
            with self.assertRaises(ValueError):
                albumcolors.read_palette(bad)
            with self.assertRaises(ValueError):
                albumcolors.read_palette(Path(tmp) / "missing.img")

    def test_slots_are_always_five_and_keep_every_color(self):
        for count in (1, 2, 3, 4, 5):
            colors = ["#%02x0000" % (40 * (i + 1)) for i in range(count)]
            got = slots(colors)
            self.assertEqual(len(got), albumcolors.SLOTS)
            self.assertEqual({tuple(map(int, c)) for c in got}, {rgb(c) for c in colors})
        self.assertEqual([c[0] for c in slots(["#0a0000", "#140000", "#1e0000"])], [10, 10, 20, 20, 30])

    def test_the_neutral_palette_is_warm_and_quiet(self):
        self.assertEqual(len(NEUTRAL_PALETTE), 3)
        for c in NEUTRAL_PALETTE:
            r, g, b = rgb(c)
            self.assertGreaterEqual(r, b, c)         # (warm)
            self.assertLess(max(r, g, b) - min(r, g, b), 140, c)      # (not a loud color)


class Glide(unittest.TestCase):
    def test_before_any_cover_it_is_the_neutral_palette(self):
        rig = Rig()
        self.assertEqual(at(rig.ac, 5.0), neutral_slots())
        self.assertEqual(rig.ac.describe(), {"text": "", "playing": False, "colors": []})

    def test_a_new_cover_glides_over_two_seconds(self):
        rig = Rig()
        at(rig.ac, 10.0)
        rig.says()
        first = at(rig.ac, 10.0)
        self.assertEqual(first, neutral_slots())              # (the glide begins where it stood)
        half = at(rig.ac, 10.0 + GLIDE / 2)
        done = at(rig.ac, 10.0 + GLIDE)
        self.assertEqual(done, [tuple(int(round(v)) for v in c) for c in slots([RED, GREEN, BLUE])])
        for a, b, c in zip(first, half, done):
            for x in range(3):
                self.assertTrue(min(a[x], c[x]) <= b[x] <= max(a[x], c[x]), (a, b, c))
        self.assertNotEqual(half, first)
        self.assertNotEqual(half, done)
        self.assertEqual(at(rig.ac, 60.0), done)

    def test_it_is_gradual_never_a_jump_between_two_frames(self):
        rig = Rig((RED, "#ffff20"))
        at(rig.ac, 0.0)
        rig.says()
        at(rig.ac, 0.0)
        previous, worst = at(rig.ac, 0.0), 0
        for i in range(1, int(4 * FPS)):
            now = at(rig.ac, i / FPS)
            worst = max(worst, max(abs(a - b) for p, c in zip(previous, now) for a, b in zip(p, c)))
            previous = now
        self.assertLessEqual(worst, 12)       # (of 255, in a frame at 30 a second)

    def test_a_cover_that_comes_during_a_glide_goes_on_from_where_it_is(self):
        rig = Rig((RED, GREEN, BLUE))
        at(rig.ac, 0.0)
        rig.says("One")
        at(rig.ac, 0.0)
        middle = at(rig.ac, 1.0)
        rig.palette = ["#ffff20", "#20ffff"]
        rig.says("Two")
        self.assertEqual(at(rig.ac, 1.0), middle)             # (no jump at the change)
        self.assertEqual(at(rig.ac, 3.0), [tuple(int(round(v)) for v in c) for c in slots(["#ffff20", "#20ffff"])])

    def test_the_same_colors_again_do_not_start_another_glide(self):
        rig = Rig()
        at(rig.ac, 0.0)
        rig.says("One")
        at(rig.ac, 0.0)
        done = at(rig.ac, 5.0)
        rig.says("Two")                                         # (another song, the same colors)
        self.assertEqual(at(rig.ac, 5.0), done)
        self.assertEqual(at(rig.ac, 5.5), done)
        self.assertEqual(rig.ac.describe()["text"], "Two – Artist")

    def test_nothing_playing_keeps_the_last_colors(self):
        rig = Rig()
        at(rig.ac, 0.0)
        rig.says()
        at(rig.ac, 0.0)
        done = at(rig.ac, 5.0)
        rig.ac._on_line('{"none": true}')
        self.assertEqual(at(rig.ac, 6.0), done)
        self.assertEqual(at(rig.ac, 600.0), done)
        self.assertEqual(rig.ac.describe(), {"text": "Nothing playing", "playing": False, "colors": [RED, GREEN, BLUE]})
        rig.says("Back")
        self.assertEqual(rig.ac.describe()["text"], "Back – Artist")
        self.assertTrue(rig.ac.describe()["playing"])

    def test_a_cover_is_not_lost_when_a_song_without_one_follows_before_the_next_frame(self):
        rig = Rig()
        at(rig.ac, 0.0)
        rig.says("One")                                         # (a skipped song and the next one arrive between two frames)
        rig.says("Two", cover=False)
        at(rig.ac, 0.0)
        self.assertEqual(at(rig.ac, 5.0), [tuple(int(round(v)) for v in c) for c in slots([RED, GREEN, BLUE])])
        self.assertEqual(rig.ac.describe()["text"], "Two – Artist")
        rig.ac._on_line('{"none": true}')                       # (nor to a "nothing playing")
        rig.says("Three")
        rig.ac._on_line('{"none": true}')
        at(rig.ac, 6.0)
        self.assertEqual(rig.ac.describe()["colors"], [RED, GREEN, BLUE])

    def test_nothing_playing_before_any_cover_stays_neutral(self):
        rig = Rig()
        rig.ac._on_line('{"none": true}')
        self.assertEqual(at(rig.ac, 1.0), neutral_slots())
        self.assertEqual(rig.ac.describe()["text"], "Nothing playing")

    def test_a_song_without_a_cover_or_with_one_that_cannot_be_read_keeps_the_colors(self):
        rig = Rig()
        at(rig.ac, 0.0)
        rig.says("One")
        at(rig.ac, 0.0)
        done = at(rig.ac, 5.0)
        rig.says("No cover", cover=False)
        self.assertEqual(at(rig.ac, 6.0), done)
        self.assertEqual(rig.ac.describe()["text"], "No cover – Artist")
        rig.palette = ValueError("not a picture")
        rig.says("Broken")
        self.assertEqual(at(rig.ac, 7.0), done)
        self.assertEqual(rig.ac.describe()["text"], "Broken – Artist")

    def test_the_cover_is_only_read_from_the_one_file_in_the_data_folder(self):
        rig = Rig()
        rig.ac._on_line(json.dumps({"title": "T", "artist": "A", "cover": "C:/Users/someone/secret.png"}))
        self.assertEqual(rig.loaded, [Path("C:/data/album_cover.img")])

    def test_a_long_title_is_cut(self):
        rig = Rig()
        rig.says("T" * 500, "A" * 500)
        self.assertLessEqual(len(rig.ac.describe()["text"]), 2 * albumcolors.TEXT_MAX + 3)


class BrokenLines(unittest.TestCase):
    def test_lines_that_are_broken_odd_or_huge_are_ignored(self):
        rig = Rig()
        for line in ("", "   ", "not json", "{", "[1, 2]", "42", "null", '"text"', "{}", '{"title": ""}',
                     '{"error": "Windows did not answer"}', '{"none": false}',
                     json.dumps({"title": "x" * (MAX_LINE + 10), "cover": "C:/x"}), None, 5, b"bytes"):
            rig.ac._on_line(line)
        self.assertEqual(rig.loaded, [])
        self.assertEqual(rig.ac.describe(), {"text": "", "playing": False, "colors": []})
        self.assertEqual(at(rig.ac, 1.0), neutral_slots())

    def test_odd_values_in_a_good_line_do_no_harm(self):
        rig = Rig()
        rig.ac._on_line(json.dumps({"title": 5, "artist": ["a"], "cover": 7}))
        rig.ac._on_line(json.dumps({"title": None, "artist": "Only an artist"}))
        self.assertEqual(rig.ac.describe()["text"], "Only an artist")

    def test_the_reading_of_lines(self):
        got = []
        stream = io.BytesIO(b'{"a":1}\r\n\r\n\xff\xfe broken bytes\n' + b"x" * (MAX_LINE * 3) + b'\n{"b":2}\n{"last":3}')
        read_lines(stream, got.append)
        self.assertEqual(got[0], '{"a":1}')
        self.assertIn("broken bytes", got[2])            # (bad bytes become a mark, the line still comes)
        self.assertEqual(got[-2:], ['{"b":2}', '{"last":3}'])        # (the huge line went; the lines after it came)
        self.assertFalse(any(len(g) > MAX_LINE for g in got))
        self.assertEqual(len(got), 5)

    def test_a_line_exactly_at_the_limit_comes_and_one_over_does_not(self):
        got = []
        read_lines(io.BytesIO(b"a" * MAX_LINE + b"\n" + b"b" * (MAX_LINE + 1) + b"\nok\n"), got.append)
        self.assertEqual([len(g) for g in got], [MAX_LINE, 2])

    def test_a_line_that_goes_wrong_does_not_end_the_reading(self):
        got = []

        def take(line):
            got.append(line)
            if line == "boom":
                raise RuntimeError("boom")
        read_lines(io.BytesIO(b"one\nboom\nthree\n"), take)
        self.assertEqual(got, ["one", "boom", "three"])


class TheReaderComesAndGoes(unittest.TestCase):
    def test_nothing_runs_until_something_asks(self):
        rig = Rig()
        self.assertFalse(rig.ac.running())
        self.assertEqual(rig.readers, [])
        rig.ac.release()           # (nothing to stop)
        rig.ac.stop()
        self.assertEqual(rig.log, [])

    def test_it_starts_once_while_asked_and_stops_when_released(self):
        rig = Rig()
        for i in range(100):
            at(rig.ac, i / FPS)
        self.assertEqual(rig.log, ["start"])
        self.assertTrue(rig.ac.running())
        rig.ac.release()
        rig.ac.release()
        self.assertEqual(rig.log, ["start", "stop"])
        self.assertFalse(rig.ac.running())
        at(rig.ac, 10.0)
        self.assertEqual(rig.log, ["start", "stop", "start"])      # (a light shows the look again: a fresh one)
        rig.ac.stop()
        self.assertEqual(rig.log[-1], "stop")

    def test_a_reader_that_dies_is_started_again_after_a_pause_not_at_once(self):
        rig = Rig()
        at(rig.ac, 100.0)
        rig.readers[0].up = False
        for now in (100.0, 101.0, 104.9):
            at(rig.ac, now)
        self.assertEqual(rig.starts, 1)
        at(rig.ac, 105.1)
        self.assertEqual(rig.starts, 2)
        rig.readers[1].up = False                     # (dies again: the pause is longer)
        at(rig.ac, 105.2)
        at(rig.ac, 114.0)
        self.assertEqual(rig.starts, 2)
        at(rig.ac, 115.5)
        self.assertEqual(rig.starts, 3)

    def test_a_reader_that_keeps_dying_is_never_a_tight_loop(self):
        rig = Rig()
        for i in range(int(300 * FPS)):               # (five minutes of frames, the reader down every time)
            now = i / FPS
            at(rig.ac, now)
            for r in rig.readers:
                r.up = False
        self.assertLessEqual(rig.starts, 9)
        self.assertGreaterEqual(rig.starts, 5)

    def test_one_that_cannot_start_is_tried_again_later_not_every_frame(self):
        rig = Rig(fail=True)
        for i in range(int(60 * FPS)):
            at(rig.ac, i / FPS)
        self.assertLessEqual(len(rig.readers), 5)
        self.assertFalse(rig.ac.running())
        rig.fail = False
        at(rig.ac, 1000.0)
        self.assertTrue(rig.ac.running())

    def test_after_a_good_run_the_pause_starts_over(self):
        rig = Rig()
        at(rig.ac, 0.0)
        rig.readers[0].up = False
        at(rig.ac, 1.0)                               # (seen dead: the next one in 5 seconds)
        at(rig.ac, 6.1)                               # (second reader)
        self.assertEqual(rig.starts, 2)
        rig.readers[1].up = False
        at(rig.ac, 6.2)                               # (dead again: 10 seconds)
        at(rig.ac, 16.5)                              # (third reader)
        self.assertEqual(rig.starts, 3)
        for now in range(17, 40):                     # (it stays well for a good while)
            at(rig.ac, now)
        rig.readers[2].up = False
        at(rig.ac, 40.0)                              # (the pause is the first one again, not 20 seconds)
        at(rig.ac, 44.0)
        self.assertEqual(rig.starts, 3)
        at(rig.ac, 45.1)
        self.assertEqual(rig.starts, 4)

    def test_a_stopped_reader_is_not_left_running_when_it_dies(self):
        rig = Rig()
        at(rig.ac, 0.0)
        rig.readers[0].up = False
        at(rig.ac, 1.0)
        self.assertEqual(rig.log, ["start", "stop"])    # (the dead one is let go of)

    def test_a_reader_that_will_not_stop_does_not_break_the_look(self):
        rig = Rig()
        at(rig.ac, 0.0)
        rig.readers[0].stop = lambda: (_ for _ in ()).throw(OSError("busy"))
        rig.ac.release()
        self.assertFalse(rig.ac.running())


class TheScript(unittest.TestCase):
    def test_it_has_what_it_needs_and_nothing_to_send_anywhere(self):
        text = albumcolors.script_text(4321, Path("C:/Users/Some One/AppData/Local/Glowstage/album_cover.img"))
        self.assertIn("$parentPid = 4321", text)
        self.assertIn("'C:\\Users\\Some One\\AppData\\Local\\Glowstage\\album_cover.img'", text)
        for needed in ("GlobalSystemMediaTransportControlsSessionManager", "TryGetMediaPropertiesAsync", "OpenReadAsync",
                       "AsTask", "ReadAsync", "Start-Sleep"):
            self.assertIn(needed, text)
        for never in ("Invoke-WebRequest", "Invoke-RestMethod", "System.Net", "WebClient", "curl", "Start-Process"):
            self.assertNotIn(never, text)
        self.assertNotIn("__PARENT__", text)
        self.assertNotIn("__COVER__", text)

    def test_a_quote_in_the_path_is_doubled(self):
        self.assertIn("'C:\\O''Neil\\cover.img'", albumcolors.script_text(1, Path("C:/O'Neil/cover.img")))

    def test_it_fits_on_a_command_line_when_encoded(self):
        import base64
        encoded = base64.b64encode(albumcolors.script_text(1, albumcolors.COVER_FILE).encode("utf-16-le"))
        self.assertLess(len(encoded), 20000)         # (Windows takes about 32,000 characters)

    def test_the_cover_goes_to_one_file_in_the_data_folder(self):
        from glowstage.paths import DATA_DIR
        self.assertEqual(albumcolors.COVER_FILE.parent, DATA_DIR)


class OnTheLights(unittest.TestCase):
    """The look on real (stand-in) lights, through the engine's own frame."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))      # (nothing is started: no provider, no discovery)
        self.rig = Rig()
        self.m.engine.album = self.rig.ac
        self.dev = lk.Keyboard("strip", "wled", 12)
        self.dev.max_fps = 30
        self.m._register(self.dev)
        self.dev.streaming = True
        self.now = time.monotonic() + 100

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def look(self, effect, **extra):
        self.m.states[self.dev.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": effect, **extra})

    def frame(self, seconds=1 / FPS):
        self.now += seconds
        self.m.engine._frame(self.now)

    def test_the_reader_runs_only_while_a_light_shows_the_look(self):
        self.look("rainbow")
        for _ in range(10):
            self.frame()
        self.assertEqual(self.rig.log, [])                 # (zero work when no light shows it)
        self.look("album_colors")
        for _ in range(10):
            self.frame()
        self.assertEqual(self.rig.log, ["start"])
        self.look("rainbow")
        self.frame()
        self.assertEqual(self.rig.log, ["start", "stop"])
        for _ in range(10):
            self.frame()
        self.assertEqual(self.rig.log, ["start", "stop"])

    def test_nor_while_no_light_is_streaming_at_all(self):
        self.look("album_colors")
        self.frame()
        self.assertEqual(self.rig.log, ["start"])
        self.dev.streaming = False
        self.frame()
        self.assertEqual(self.rig.log, ["start", "stop"])

    def test_the_reader_stops_when_the_app_quits(self):
        self.look("album_colors")
        self.frame()
        self.m.engine.stop()
        self.assertEqual(self.rig.log, ["start", "stop"])

    def test_the_lights_show_the_covers_colors(self):
        self.look("album_colors", speed=50)
        self.frame()
        self.rig.says()
        for _ in range(int((GLIDE + 1) * FPS)):
            self.frame()
        got = np.array(self.dev.frames[-1], float)
        self.assertEqual(got.shape, (12, 3))
        top = {int(np.argmax(c)) for c in got if c.max() > 120}
        self.assertEqual(top, {0, 1, 2})                    # (red, green and blue all there)

    def test_it_respects_the_lights_brightness(self):
        self.look("album_colors", brightness=100)
        self.frame()
        full = np.array(self.dev.frames[-1], float).sum()
        self.m.engine._last.clear()
        self.look("album_colors", brightness=40)
        self.frame()
        dim = np.array(self.dev.frames[-1], float).sum()
        self.assertAlmostEqual(dim / full, 0.4, delta=0.05)

    def test_what_the_window_shows(self):
        self.rig.says("Blue Monday", "New Order")
        self.assertEqual(self.m.engine.album.describe()["text"], "Blue Monday – New Order")


class TheLook(unittest.TestCase):
    def render(self, n, t=0.0, speed=50, ctx=None, mem=None, **extra):
        st = LightState().patched({"mode": "effect", "effect": "album_colors", "speed": speed, **extra})
        return np.array(LOOK.render(t, n, st, {} if mem is None else mem, ctx or {}), float)

    def test_what_it_is(self):
        self.assertEqual((LOOK.id, LOOK.name, LOOK.group, LOOK.flows, LOOK.uses), ("album_colors", "Album colors", "animation", True, ("speed",)))

    def test_no_leds_no_frame(self):
        self.assertEqual(LOOK.render(0.0, 0, LightState(), {}, {}), [])

    def test_before_any_cover_it_is_warm_and_quiet(self):
        a = self.render(30)
        self.assertEqual(a.shape, (30, 3))
        self.assertTrue((a[:, 0] >= a[:, 2]).all())
        self.assertGreater(a.sum(axis=1).min(), 150)         # (never dark)

    def test_it_takes_the_colors_it_is_given(self):
        ctx = {"album": {"colors": slots([RED])}}
        a = self.render(20, ctx=ctx)
        self.assertTrue((a[:, 0] > 180).all())
        self.assertTrue((a[:, 1] < 70).all())
        self.assertTrue((a[:, 2] < 70).all())

    def test_the_cover_colors_flow_along_the_light(self):
        ctx = {"album": {"colors": slots([RED, GREEN, BLUE])}}
        a = self.render(60, ctx=ctx)
        top = {int(np.argmax(c)) for c in a}
        self.assertEqual(top, {0, 1, 2})

    def test_with_flow_the_lights_at_the_ends_of_the_stage_differ(self):
        ctx = {"album": {"colors": slots([RED, GREEN, BLUE])}}
        left = self.render(1, ctx={**ctx, "flow": True, "span": (0.0, 0.2, "front")})
        right = self.render(1, ctx={**ctx, "flow": True, "span": (0.8, 1.0, "front")})
        self.assertFalse(np.allclose(left, right, atol=20))

    def test_it_drifts_slowly_and_never_flashes(self):
        ctx = {"album": {"colors": slots([RED, GREEN, BLUE, "#ffff20", "#ff20ff"])}}
        for n in (1, 30):
            for speed in (1, 50, 100):
                series = np.array([self.render(n, t=100 + i / FPS, speed=speed, ctx=ctx) for i in range(FPS * 20)])
                if speed <= 50:      # (a blend that leaves the range of colors LEDs have is cut off there, so a channel can move quickly for a moment)
                    self.assertLess(np.abs(np.diff(series, axis=0)).max(), 40, (n, speed))      # (of 255, between two frames, on the most saturated colors there are)
                luma = series.mean(axis=2)
                crossings = 0
                for led in range(n):
                    x = luma[:, led] - luma[:, led].mean()
                    crossings = max(crossings, int(((x[:-1] < 0) & (x[1:] >= 0)).sum()))
                self.assertLessEqual(crossings / 20, 3, (n, speed))      # (never above three light-dark rounds a second)

    def test_the_same_on_every_light_at_the_same_time(self):
        ctx = {"album": {"colors": slots([RED, GREEN, BLUE])}}
        self.assertTrue(np.array_equal(self.render(30, t=7.0, ctx=ctx, mem={}), self.render(30, t=7.0, ctx=ctx, mem={"seed": 3})))

    def test_frames_stay_in_the_usual_budget(self):
        ctx_colors = {"album": {"colors": slots([RED, GREEN, BLUE, "#ffff20", "#ff20ff"])}}
        st = LightState().patched({"mode": "effect", "effect": "album_colors"})
        for ctx in ({}, ctx_colors, {**ctx_colors, **STAGE}):
            mem = {}
            LOOK.render(0.0, 300, st, mem, ctx)
            start = time.perf_counter()
            for i in range(300):
                LOOK.render(i / FPS, 300, st, mem, ctx)
            ms = (time.perf_counter() - start) / 300 * 1000
            print(f"album_colors flow={bool(ctx.get('flow'))}: {ms:.3f} ms/frame")
            self.assertLess(ms, 2.0)


class WiredIn(unittest.TestCase):
    """The look is offered everywhere the others are, and the window explains it."""
    @staticmethod
    def source(*parts):
        return (Path(__file__).resolve().parents[1] / Path(*parts)).read_text(encoding="utf-8")

    def test_the_engine_starts_the_reader_only_for_the_look(self):
        src = self.source("glowstage", "engine.py")
        self.assertRegex(src, r'album = show_album or any\(st\.effect == "album_colors" for _, st in targets\)')    # (or the light show uses the cover: show_album)
        self.assertRegex(src, r'if album:\s+ctx\["album"\] = self\.album\.request\(now\)')
        self.assertIn("self.album.release()", src)
        self.assertIn("self.album.stop()", src)

    def test_the_window_state_and_the_phone_remote_know_it(self):
        self.assertRegex(self.source("glowstage", "api.py"), r'"album": self\._m\.engine\.album\.describe\(\)')
        self.assertIn('("album_colors", (', self.source("glowstage", "remote.py"))

    def test_the_window_shows_the_look_and_says_what_it_reads(self):
        app, index, mock = self.source("glowstage", "ui", "app.js"), self.source("glowstage", "ui", "index.html"), self.source("glowstage", "ui", "mock.js")
        self.assertIn('id="fx-album"', index)
        self.assertIn('id="fx-album-now"', index)
        self.assertIn('"album_colors"', mock)
        self.assertEqual(app.count("album_colors:"), 4)                  # (the swatch, the palette, the preview and the note)
        self.assertIn('fx.id === "album_colors"', app)
        self.assertIn("Nothing playing", app)
        note = app[app.index('  album_colors: ["Your lights take'):]
        note = note[:note.index('\n')]
        for said in ("media flyout", "sends nothing anywhere", "one file", "overwritten", "only looks while a light shows this look"):
            self.assertIn(said, note)

    def test_the_script_is_in_the_code_so_the_build_carries_it(self):
        spec = self.source("glowstage.spec")
        self.assertNotIn("albumcolors", spec)        # (a module of the package: PyInstaller finds it; there is no separate file to bundle)
        self.assertIn("SCRIPT = r", self.source("glowstage", "albumcolors.py"))


if __name__ == "__main__":
    unittest.main()
