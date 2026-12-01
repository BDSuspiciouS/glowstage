"""The light show in the colors of the album cover (Light show -> Colors -> From the album cover).

The setting `show_colors_source` ("music", "mine" or "album"), the engine keeping the media reader going
while the show uses the cover, the show being handed the cover's colors once for each cover, and the
window's wiring. Nothing here starts PowerShell, the app or a real light: the reader is a stand-in, the
sound is a quiet snapshot, and the one DeviceManager has no provider or discovery started."""

import json
import tempfile
import time
import unittest
from pathlib import Path

from glowstage import api as api_module, audio, overview, show
from glowstage.albumcolors import AlbumColors, NEUTRAL_PALETTE
from glowstage.config import DEFAULTS, Config
from glowstage.manager import DeviceManager
from glowstage.state import LightState
from tests import test_lock_keys as lk
from tests.test_album_colors import Reader, Rig, RED, GREEN, BLUE
from tests.test_ui_a11y import JS
from tests.test_ui_keyboard import UI

FPS = 30
INDEX = (UI / "index.html").read_text(encoding="utf-8")
MOCK = (UI / "mock.js").read_text(encoding="utf-8")
APP = JS["app.js"]


class QuietSound:
    """Stands in for the audio analyzer: silence, nothing opened."""
    source, device, device_kind = "", "", "local"

    def request(self, pc_sound=False):
        return audio.quiet()


class Watching(show.ShowDirector):
    """The real show director that notes every time it is handed colors."""
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.handed = []

    def set_colors(self, hexes):
        self.handed.append(None if hexes is None else list(hexes))
        super().set_colors(hexes)


class TheSetting(unittest.TestCase):
    def test_it_is_in_the_defaults_and_follows_the_music_by_default(self):
        self.assertEqual(DEFAULTS["settings"]["show_colors_source"], "music")
        self.assertEqual(show.colors_source(DEFAULTS["settings"]), "music")

    def test_the_values(self):
        self.assertEqual(show.SHOW_COLOR_SOURCES, ("music", "mine", "album"))
        self.assertEqual(show.colors_source({"show_colors_source": "album"}), "album")
        self.assertEqual(show.colors_source({"show_colors_source": "album", "show_colors": ["#ff0000", "#00ff00"]}), "album")

    def test_a_config_from_before_goes_by_its_colors_as_it_always_did(self):
        self.assertEqual(show.colors_source({}), "music")
        self.assertEqual(show.colors_source({"show_colors": []}), "music")
        self.assertEqual(show.colors_source({"show_colors": ["#ff0000", "#00ff00"]}), "mine")
        # (the default key that a loaded old config gets must not take its colors away)
        self.assertEqual(show.colors_source({"show_colors_source": "music", "show_colors": ["#ff0000", "#00ff00"]}), "mine")

    def test_a_damaged_value_counts_as_not_set(self):
        for bad in (None, 5, "spotify", ["album"], {"a": 1}):
            self.assertEqual(show.colors_source({"show_colors_source": bad}), "music")
            self.assertEqual(show.colors_source({"show_colors_source": bad, "show_colors": ["#ff0000", "#00ff00"]}), "mine")
        self.assertEqual(show.colors_source({"show_colors": "not a list"}), "music")
        self.assertEqual(show.colors_source(None), "music")

    def test_an_old_config_file_loads_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"settings": {"setup_done": True, "show_colors": ["#ff0000", "#00ff00"]}}), encoding="utf-8")
            cfg = Config(path)
            self.assertEqual(cfg["settings"]["show_colors"], ["#ff0000", "#00ff00"])
            self.assertEqual(show.colors_source(cfg["settings"]), "mine")
            path.write_text(json.dumps({"settings": {"setup_done": True}}), encoding="utf-8")
            self.assertEqual(show.colors_source(Config(path)["settings"]), "music")


class TheCalls(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(Path(self.tmp.name) / "config.json")
        self.cfg["settings"]["setup_done"] = True
        self.cfg.save_soon = lambda: None

        class App:
            config = self.cfg
        self.api = api_module.Api.__new__(api_module.Api)
        self.api._app = App()

    def tearDown(self):
        self.tmp.cleanup()

    @property
    def s(self):
        return self.cfg["settings"]

    def test_the_cover_can_be_chosen_and_the_colors_you_picked_are_kept(self):
        self.assertTrue(self.api.set_show_colors(["#ff0000", "#00ff00"])["ok"])
        self.assertEqual(self.s["show_colors_source"], "mine")
        self.assertTrue(self.api.set_show_colors_source("album")["ok"])
        self.assertEqual(show.colors_source(self.s), "album")
        self.assertEqual(self.s["show_colors"], ["#ff0000", "#00ff00"])
        self.assertTrue(self.api.set_show_colors_source("mine")["ok"])
        self.assertEqual(show.colors_source(self.s), "mine")

    def test_the_music_choice_lets_the_music_pick_again(self):
        self.api.set_show_colors(["#ff0000", "#00ff00"])
        self.api.set_show_colors_source("album")
        self.assertTrue(self.api.set_show_colors_source("music")["ok"])
        self.assertEqual(show.colors_source(self.s), "music")
        self.assertEqual(self.s["show_colors"], [])

    def test_my_colors_needs_colors(self):
        got = self.api.set_show_colors_source("mine")
        self.assertFalse(got["ok"])
        self.assertEqual(show.colors_source(self.s), "music")

    def test_anything_else_is_refused_and_changes_nothing(self):
        for bad in ("spotify", "", None, 3, ["album"], {"x": 1}, True):
            with self.subTest(bad=bad):
                self.assertFalse(self.api.set_show_colors_source(bad)["ok"])
        self.assertEqual(self.s["show_colors_source"], "music")

    def test_picking_or_clearing_colors_moves_the_choice_with_them(self):
        self.api.set_show_colors_source("album")
        self.api.set_show_colors(["#ff0000", "#00ff00"])
        self.assertEqual(show.colors_source(self.s), "mine")
        self.api.set_show_colors([])
        self.assertEqual(show.colors_source(self.s), "music")

    def test_the_general_setting_call_leaves_it_alone(self):
        self.assertFalse(self.api.set_setting("show_colors_source", "album")["ok"])
        self.assertEqual(self.s["show_colors_source"], "music")


class TheCoverColors(unittest.TestCase):
    """What AlbumColors hands the show (show_colors)."""
    def test_none_before_any_cover(self):
        self.assertEqual(Rig().ac.show_colors(), [])

    def test_the_covers_colors_as_the_show_wants_them(self):
        rig = Rig((RED, GREEN, BLUE))
        rig.says()
        rig.ac.request(1.0)
        got = rig.ac.show_colors()
        self.assertEqual(got, [RED, GREEN, BLUE])
        self.assertEqual(show.clean_show_colors(got), got)       # (the show accepts them as they are)

    def test_a_cover_of_one_color_gets_a_second_for_the_show(self):
        rig = Rig((RED,))
        rig.says()
        rig.ac.request(1.0)
        got = rig.ac.show_colors()
        self.assertEqual(len(got), 2)
        self.assertEqual(got[0], RED)
        self.assertEqual(show.clean_show_colors(got), got)

    def test_it_does_not_move_while_the_colors_glide(self):
        rig = Rig((RED, GREEN))
        rig.says()
        rig.ac.request(1.0)
        before = rig.ac.show_colors()
        rig.ac.request(1.5)
        self.assertEqual(rig.ac.show_colors(), before)


class OnTheLights(unittest.TestCase):
    """The show on stand-in lights, through the engine's own frame."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))      # (nothing is started: no OpenRGB, Razer, SteelSeries or discovery)
        self.rig = Rig()
        eng = self.m.engine
        eng.album = self.rig.ac
        eng.audio = QuietSound()
        eng.show = Watching(eng.show.genre)
        self.dev = lk.Keyboard("strip", "wled", 12)
        self.dev.max_fps = 30
        self.m._register(self.dev)
        self.dev.streaming = True
        self.now = time.monotonic() + 100

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    @property
    def s(self):
        return self.m.config["settings"]

    @property
    def director(self):
        return self.m.engine.show

    def look(self, effect):
        self.m.states[self.dev.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": effect})

    def frame(self, n=1):
        for _ in range(n):
            self.now += 1 / FPS
            self.m.engine._frame(self.now)

    def test_the_director_is_the_watching_one(self):
        self.assertIsInstance(self.director, Watching)

    def test_the_reader_runs_while_the_show_uses_the_cover_and_stops_after(self):
        self.s["show_colors_source"] = "album"
        self.look("music_show")
        self.frame(10)
        self.assertEqual(self.rig.log, ["start"])               # (started once, kept going)
        self.s["show_colors_source"] = "music"                  # (switch the choice back)
        self.frame()
        self.assertEqual(self.rig.log, ["start", "stop"])
        self.frame(10)
        self.assertEqual(self.rig.log, ["start", "stop"])

    def test_it_stops_when_the_show_stops(self):
        self.s["show_colors_source"] = "album"
        self.look("music_show")
        self.frame(3)
        self.look("rainbow")
        self.frame()
        self.assertEqual(self.rig.log, ["start", "stop"])

    def test_it_stops_when_the_app_quits(self):
        self.s["show_colors_source"] = "album"
        self.look("music_show")
        self.frame(3)
        self.m.engine.stop()
        self.assertEqual(self.rig.log, ["start", "stop"])

    def test_the_other_choices_never_start_it(self):
        self.look("music_show")
        self.frame(5)
        self.s["show_colors"] = ["#ff0000", "#00ff00"]
        self.frame(5)
        self.assertEqual(self.rig.log, [])

    def test_the_choice_without_the_show_runs_nothing(self):
        self.s["show_colors_source"] = "album"
        self.look("rainbow")
        self.frame(5)
        self.assertEqual(self.rig.log, [])

    def test_the_album_look_still_runs_it_with_any_choice(self):
        self.look("album_colors")
        self.frame(3)
        self.assertEqual(self.rig.log, ["start"])
        self.look("rainbow")
        self.frame()
        self.assertEqual(self.rig.log, ["start", "stop"])

    def test_the_album_look_and_the_show_share_one_reader(self):
        self.s["show_colors_source"] = "album"
        self.look("music_show")
        dev2 = lk.Keyboard("strip2", "wled", 12)
        dev2.max_fps = 30
        self.m._register(dev2)
        dev2.streaming = True
        self.m.states[dev2.id] = LightState.from_dict({"on": True, "mode": "effect", "effect": "album_colors"})
        self.frame(5)
        self.assertEqual(self.rig.starts, 1)

    def test_the_show_gets_the_covers_colors_once_for_each_cover(self):
        self.s["show_colors_source"] = "album"
        self.look("music_show")
        self.frame(3)
        self.assertEqual(self.director.handed, [[]])            # (no cover yet: handed none once, the music picks)
        self.rig.says("One", "A")
        self.frame(60)                                          # (two seconds of frames, glide included)
        self.assertEqual(self.director.handed, [[], [RED, GREEN, BLUE]])
        self.rig.palette = ["#ff8800", "#2d9cff"]
        self.rig.says("Two", "B")
        self.frame(60)
        self.assertEqual(self.director.handed, [[], [RED, GREEN, BLUE], ["#ff8800", "#2d9cff"]])
        self.rig.says("Two again", "B")                         # (another song with the same cover colors: nothing new to hand over)
        self.frame(30)
        self.assertEqual(len(self.director.handed), 3)

    def test_nothing_playing_keeps_the_last_covers_colors(self):
        self.s["show_colors_source"] = "album"
        self.look("music_show")
        self.rig.says()
        self.frame(10)
        self.m.engine.album._on_line(json.dumps({"none": True}))
        self.frame(60)
        self.assertEqual(self.director.handed, [[RED, GREEN, BLUE]])       # (the cover's colors stay: not handed over again, not taken away)
        self.assertEqual(self.m.engine.show._mine is not None, True)

    def test_before_any_cover_the_usual_colors_are_used(self):
        self.s["show_colors_source"] = "album"
        self.look("music_show")
        self.frame(30)
        self.assertIsNone(self.director._mine)                  # (the music picks)
        self.m.engine.album._on_line(json.dumps({"none": True}))
        self.frame(30)
        self.assertIsNone(self.director._mine)

    def test_before_any_cover_your_saved_colors_are_not_used_either(self):
        self.s["show_colors"] = ["#ff0000", "#00ff00"]
        self.s["show_colors_source"] = "album"
        self.look("music_show")
        self.frame(10)
        self.assertIsNone(self.director._mine)

    def test_the_director_uses_the_cover(self):
        self.s["show_colors_source"] = "album"
        self.look("music_show")
        self.rig.says()
        self.frame(60)
        self.assertIsNotNone(self.director._mine)
        self.assertEqual(len(self.director._mine), 3)
        self.assertTrue(self.director.info()["mine"])

    def test_going_back_to_my_colors_or_the_music_hands_those_over(self):
        self.s["show_colors"] = ["#ff0000", "#00ff00"]
        self.s["show_colors_source"] = "album"
        self.look("music_show")
        self.rig.says()
        self.frame(30)
        self.s["show_colors_source"] = "mine"
        self.frame(3)
        self.assertEqual(len(self.director._mine), 2)
        self.assertEqual(self.director.handed[-1], ["#ff0000", "#00ff00"])
        self.s["show_colors_source"] = "music"
        self.s["show_colors"] = []
        self.frame(3)
        self.assertIsNone(self.director._mine)

    def test_a_config_from_before_shows_as_it_did(self):
        self.s["show_colors"] = ["#ff0000", "#00ff00"]
        self.s.pop("show_colors_source", None)
        self.look("music_show")
        self.frame(3)
        self.assertEqual(len(self.director._mine), 2)
        self.assertEqual(self.rig.log, [])

    def test_returning_to_the_cover_hands_it_over_again(self):
        self.s["show_colors_source"] = "album"
        self.look("music_show")
        self.rig.says()
        self.frame(30)
        self.s["show_colors_source"] = "music"
        self.frame(3)
        self.assertIsNone(self.director._mine)
        self.s["show_colors_source"] = "album"
        self.frame(3)
        self.assertEqual(len(self.director._mine), 3)


class TheOverview(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.m.show_running = lambda: True

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def item(self):
        got = overview.light_show(overview.Ctx(self.m, __import__("datetime").datetime(2026, 11, 30, 12, 0)))
        return got

    def test_it_says_so_when_the_show_uses_the_cover(self):
        self.assertEqual(self.item()["detail"], "Your lights move to the music.")
        self.m.config["settings"]["show_colors_source"] = "album"
        self.assertEqual(self.item()["detail"], "Your lights move to the music, in the colors of the album cover.")
        self.m.config["settings"]["show_colors_source"] = "music"
        self.assertEqual(self.item()["detail"], "Your lights move to the music.")


class TheWindow(unittest.TestCase):
    def test_the_third_choice_is_a_radio_with_a_name_in_the_same_group(self):
        self.assertIn('id="show-colors-album" type="button" role="radio" aria-checked="false">From the album cover</button>', INDEX)
        group = INDEX[INDEX.index('aria-label="Colors of the show"'):INDEX.index('id="show-colors-paste"')]
        for choice in ("show-colors-music", "show-colors-mine", "show-colors-album"):
            self.assertIn(f'id="{choice}"', group)

    def test_what_plays_now_is_a_status_with_the_colors_as_dots(self):
        self.assertIn('id="show-colors-album-box"', INDEX)
        self.assertIn('<span id="show-album-now" role="status">', INDEX)       # (only the song is the live part: the dots are not read out again with it)
        self.assertIn('id="show-album-dots"', INDEX)
        fn = APP[APP.index("function renderShowColors()"):APP.index("async function setShowColors(")]
        self.assertIn("`Now: ${a.text}`", fn)
        self.assertIn('albumDots($("#show-album-dots"), covers)', fn)
        dots = APP[APP.index("function albumDots("):APP.index("function renderAlbumPick(")]
        self.assertRegex(dots, r'class:\s*"fx-dot",\s*role:\s*"img",\s*"aria-label":\s*`A color of the cover: \$\{c\}`')
        self.assertIn('aria-checked", String(album)', fn)
        self.assertIn("rovingRadios($(\"#show-colors-music\").parentElement)", fn)        # (arrow keys move between all three)

    def test_the_hint_is_the_agreed_one_and_the_page_says_when_there_is_no_cover_yet(self):
        fn = APP[APP.index("function renderShowColors()"):APP.index("async function setShowColors(")]
        self.assertIn("The cover's colors, changing with each song.", fn)
        self.assertIn("Glowstage only reads what Windows' media flyout shows.", fn)      # (the privacy line stays, under How it works)
        self.assertIn("No cover yet: the music's own colors until one plays.", fn)

    def test_the_source_is_read_the_way_the_app_reads_it(self):
        self.assertIn('const showSource = () => S.data.settings.show_colors_source === "album" ? "album" : showColors().length >= SHOW_COLORS_MIN ? "mine" : "music";', APP)

    def test_the_clicks_are_wired(self):
        self.assertIn('$("#show-colors-album").addEventListener("click"', APP)
        self.assertIn('callRaw("set_show_colors_source", source)', APP)
        self.assertIn('if (showSource() !== "music") setShowColors([])', APP)

    def test_the_show_line_says_which_colors(self):
        self.assertIn("in the colors of the album cover", APP)

    def test_the_mock_does_it_too(self):
        self.assertIn("set_show_colors_source:", MOCK)
        self.assertIn("show_colors_source:", MOCK)
        self.assertIn("albumshow", MOCK)
        self.assertIn("data.album = { ...songs[at] }", MOCK)          # (with ?album the song, and so the colors, change)

    def test_every_call_the_window_makes_exists_in_the_api_and_the_mock(self):
        self.assertTrue(callable(getattr(api_module.Api, "set_show_colors_source", None)))
        self.assertIn("set_show_colors_source", MOCK)


if __name__ == "__main__":
    unittest.main()
