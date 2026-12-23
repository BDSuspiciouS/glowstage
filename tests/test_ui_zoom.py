"""Setup -> App -> "Text and control size": 90%, 100%, 115%, 130% or 150% of the whole window.

Read as text, without a browser: the setting and its values (config, API, window, Ctrl+K, preview), where the size
is put on the page and when (on <html> before the first paint, like the look of the window), the keys that step
through it and that they don't collide with the others, the small-window layouts that follow the size, and every
place that measures pixels (each one either divides or multiplies by the size, or is unaffected and says why)."""

import json
import logging
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from glowstage import winutil
from glowstage.api import Api
from glowstage.config import DEFAULTS, Config

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
INDEX = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
STAGE = (UI / "stage.js").read_text(encoding="utf-8")
MOCK = (UI / "mock.js").read_text(encoding="utf-8")
COMMANDS = (UI / "commands.js").read_text(encoding="utf-8")

SIZES = (90, 100, 115, 130, 150)


def code(source: str) -> str:
    """The script without its comments (a comment may say "clientX" without measuring anything)."""
    return re.sub(r"[ \t]//[^\r\n]*", "", re.sub(r"/\*.*?\*/", "", source, flags=re.S))


def body_of(source: str, start: str, end: str | None = None) -> str:
    """The text from `start` to `end` (or to the end of the file)."""
    at = source.index(start)
    return source[at:source.index(end, at + len(start))] if end else source[at:]


class TheSetting(unittest.TestCase):
    def test_the_sizes_are_these_five_and_100_is_the_default(self):
        self.assertEqual(winutil.UI_ZOOMS, SIZES)
        self.assertEqual(DEFAULTS["settings"]["ui_zoom"], 100)
        self.assertIn("const UI_ZOOMS = [90, 100, 115, 130, 150];", APP)

    def test_the_window_offers_exactly_those_sizes(self):
        row = body_of(SETUP, '"data-find": "ui_zoom"', 'row("close_to_tray"')
        self.assertIn('"Text and control size"', row)
        self.assertIn("UI_ZOOMS.map(", row)
        self.assertIn('callRaw("set_setting", "ui_zoom", Number(e.target.value))', row)
        self.assertIn("100% (default)", row)

    def test_css_has_a_size_for_every_value_but_100(self):
        for size in SIZES:
            rule = re.search(r'html\[data-zoom="%d"\] body \{ zoom: ([0-9.]+); \}' % size, CSS)
            if size == 100:
                self.assertIsNone(rule, "100% is how the window is, it needs no rule")
            else:
                with self.subTest(size=size):
                    self.assertIsNotNone(rule)
                    self.assertAlmostEqual(float(rule.group(1)), size / 100)

    def test_ctrl_k_finds_it_and_the_row_is_marked(self):
        self.assertRegex(COMMANDS, r'name: "Text and control size", where: "Setup · App", go: "ui_zoom"')
        self.assertIn('"data-find": "ui_zoom"', SETUP)
        words = re.search(r'go: "ui_zoom",\s*words: "([^"]+)"', COMMANDS).group(1).split()
        for word in ("text", "bigger", "zoom", "accessibility"):
            self.assertIn(word, words)

    @unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
    def test_ctrl_k_finds_it_by_a_few_words(self):
        from tests.test_setup_find import search
        got = search(["text size", "bigger text", "zoom"])
        for typed in got:
            with self.subTest(typed=typed):
                self.assertIn("ui_zoom", [r["go"] for r in got[typed]][:3])

    def test_the_preview_takes_zoom_from_the_address(self):
        self.assertRegex(MOCK, r"ui_zoom: Number\(\(location\.search\.match\(/\[\?&\]zoom=\(90\|100\|115\|130\|150\)\\b/\) \|\| \[\]\)\[1\]\) \|\| 100")
        self.assertIn('new URLSearchParams(location.search).get("zoom")', INDEX)


class TheApi(unittest.TestCase):
    def api(self):
        logging.disable(logging.CRITICAL)      # (a refused value is logged: not needed in the test output)
        self.addCleanup(logging.disable, logging.NOTSET)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = Config(Path(tmp.name) / "config.json")
        cfg.save_soon = lambda: None
        self.addCleanup(setattr, cfg, "closed", True)
        return Api(SimpleNamespace(config=cfg, manager=None)), cfg

    def test_each_offered_size_is_kept_as_a_number(self):
        api, cfg = self.api()
        for sent, kept in [(90, 90), (100, 100), (115, 115), (130, 130), (150, 150), ("130", 130), ("150%", 150), (115.0, 115)]:
            with self.subTest(sent=sent):
                self.assertEqual(api.set_setting("ui_zoom", sent), {"ok": True, "result": None})
                self.assertEqual(cfg["settings"]["ui_zoom"], kept)
                self.assertIs(type(cfg["settings"]["ui_zoom"]), int)

    def test_anything_else_is_refused_and_leaves_the_size_alone(self):
        api, cfg = self.api()
        api.set_setting("ui_zoom", 130)
        for sent in (None, "", "abc", 0, 80, 101, 200, -100, 1e30, float("nan"), float("inf"), 115.5, True, False, [], [130], {}, "x" * 500, "１３０", "13 0", 10 ** 30):
            with self.subTest(sent=repr(sent)[:30]):
                got = api.set_setting("ui_zoom", sent)
                self.assertFalse(got["ok"])
                self.assertEqual(got["error"], "Choose a size from the list")
                self.assertEqual(cfg["settings"]["ui_zoom"], 130)

    def test_the_cleaners_agree(self):
        self.assertEqual(winutil.clean_zoom("115"), 115)
        self.assertEqual(winutil.clean_zoom("nope"), 100)
        self.assertEqual(winutil.clean_zoom(None), 100)
        self.assertEqual(winutil.clean_zoom(True), 100)
        self.assertIsNone(winutil.parse_zoom(120))

    def test_the_settings_checks_of_the_odd_values_test_know_the_choice(self):
        source = (ROOT / "tests" / "test_api_inputs.py").read_text(encoding="utf-8")
        self.assertIn('s["ui_zoom"] in winutil.UI_ZOOMS', source)


class AppliedBeforeTheFirstPaint(unittest.TestCase):
    def test_the_head_script_puts_the_size_on_html_like_the_look(self):
        head = INDEX[:INDEX.index('<link rel="stylesheet"')]
        self.assertIn('document.documentElement.setAttribute("data-theme"', head)      # (the pattern this follows)
        self.assertIn('document.documentElement.setAttribute("data-zoom", String(z));', head)
        self.assertIn('localStorage.getItem("glowstage.zoom")', head)
        self.assertIn("[90, 100, 115, 130, 150].indexOf(Number(z)) >= 0 ? Number(z) : 100", head)
        self.assertLess(head.index("data-zoom"), head.index("fitWindow();\n    })();"))      # (the size first, then the layouts that depend on it)
        self.assertNotIn("defer", head)

    def test_the_size_is_set_in_css_on_the_body_so_the_window_keeps_its_size(self):
        self.assertNotRegex(CSS, r"html\[data-zoom[^\]]*\]\s*\{[^}]*zoom")
        self.assertNotRegex(CSS, r"(^|\n)(html|:root)\s*\{[^}]*\bzoom\s*:")

    def test_app_js_follows_a_change_and_keeps_it_for_the_next_start(self):
        apply = body_of(APP, "function applyZoom(setting)", "/** Ctrl+=")
        self.assertIn('root.setAttribute("data-zoom", String(z))', apply)
        self.assertIn('localStorage.setItem("glowstage.zoom", String(z))', apply)
        self.assertIn("fitWindow();", apply)
        self.assertIn("applyZoom(S.data.settings && S.data.settings.ui_zoom);", body_of(APP, "function render()", "/* ====="))

    def test_an_unknown_size_is_100(self):
        self.assertIn("UI_ZOOMS.includes(Number(setting)) ? Number(setting) : 100", APP)
        self.assertIn("UI_ZOOMS.includes(z) ? z / 100 : 1", body_of(APP, "function uiZoom()", "function applyZoom"))


class TheKeys(unittest.TestCase):
    def test_ctrl_equals_minus_and_zero_step_and_reset(self):
        keys = body_of(APP, "function bindZoomKeys()", "function render()")
        self.assertIn('e.key === "=" || e.key === "+" ? 1', keys)
        self.assertIn('e.key === "-" || e.key === "_" ? -1', keys)
        self.assertIn('e.key === "0" ? 0', keys)
        self.assertIn("e.preventDefault();", keys)
        self.assertIn("(e.ctrlKey || e.metaKey)", keys)
        self.assertIn("bindZoomKeys();", body_of(APP, "function bindKeys()", "/* ===== end of keys"))
        step = body_of(APP, "async function stepZoom(dir)", "function bindZoomKeys")
        self.assertIn("UI_ZOOMS[clamp(at + dir, 0, UI_ZOOMS.length - 1)]", step)
        self.assertIn("dir === 0 ? 100", step)
        self.assertIn('callRaw("set_setting", "ui_zoom", to)', step)

    def test_a_refused_save_puts_the_old_size_back(self):
        step = body_of(APP, "async function stepZoom(dir)", "function bindZoomKeys")
        self.assertIn("applyZoom(was);", step)
        self.assertIn('toast((r && r.error) || "Couldn\'t save that", true)', step)

    def test_the_key_list_names_them(self):
        self.assertIn('["Ctrl+=  Ctrl+−  Ctrl+0", "Text and control size: bigger, smaller, back to 100%"]', APP)

    def test_no_other_key_in_the_window_uses_ctrl_with_these_keys(self):
        """Every place in the three scripts that reads Ctrl or Cmd: a handler that steps aside when Ctrl is down, a Ctrl-click, the recorder
        of Setup > Change keys (which this one leaves alone while it listens), the search box (Ctrl+K) and this one."""
        allowed = [
            r"\|\| e\.altKey \|\| e\.ctrlKey \|\| e\.metaKey\) return",                 # (arrows on the wheel and the key board, the stage)
            r"e\.altKey \|\| e\.ctrlKey \|\| e\.metaKey \|\| e\.shiftKey\) return",      # (arrows between tabs)
            r"e\.defaultPrevented \|\| e\.ctrlKey \|\| e\.altKey \|\| e\.metaKey",         # (the keys of the window: 1-9, L, S, + and -)
            r"selectStrip\([^)]*e\.ctrlKey \|\| e\.shiftKey \|\| e\.metaKey\)",            # (Ctrl-click adds a light to the selection)
            r"if \(!\(e\.ctrlKey \|\| e\.metaKey\) \|\| e\.altKey \|\| e\.shiftKey \|\| e\.key\.toLowerCase\(\) !== \"k\"\) return;",   # (Ctrl+K)
            r"if \(!\(e\.ctrlKey \|\| e\.metaKey\) \|\| e\.altKey \|\| e\.defaultPrevented\) return;",                                   # (this one)
            r"const modsOf = e => \[e\.ctrlKey && \"Ctrl\"",                                                                                      # (the recorder)
        ]
        for name, source in (("app.js", APP), ("setup.js", SETUP), ("stage.js", STAGE)):
            for line in source.splitlines():
                if re.search(r"e\.(ctrlKey|metaKey)", line):
                    with self.subTest(file=name, line=line.strip()[:90]):
                        self.assertTrue(any(re.search(pattern, line) for pattern in allowed), line.strip())
        self.assertIn('.closest(".hk-key.is-capturing")', body_of(APP, "function bindZoomKeys()", "function render()"))
        self.assertIn('"hk-key" + (a.key ? "" : " is-empty")', SETUP)       # (the recorder's buttons are the ones that guard names)
        self.assertIn('btn.classList.add("is-capturing")', SETUP)

    def test_the_window_keys_do_not_take_equals_minus_or_zero_with_ctrl(self):
        window = body_of(APP, "function windowKey(e)", "async function nudgeAll")
        self.assertRegex(window.split("\n")[1], r"e\.defaultPrevented \|\| e\.ctrlKey")
        self.assertNotRegex(window, r'k === "0"')


class SmallWindowLayoutsFollowTheSize(unittest.TestCase):
    """A media query sees the screen's pixels and not the size: with 150% the window is a third narrower in page
    pixels. The layouts for small windows are therefore chosen by data-fit, which index.html works out from the
    window's width and height divided by the size."""

    def test_no_layout_is_left_on_a_width_or_height_media_query(self):
        self.assertNotRegex(CSS, r"@media \((max|min)-(width|height)")

    def test_every_old_breakpoint_is_still_there_as_a_fit_flag(self):
        for flag in ("w1180", "w1100", "w860", "w720", "h760"):
            with self.subTest(flag=flag):
                self.assertIn(f'html[data-fit~="{flag}"]', CSS)
                self.assertIn(flag[1:], body_of(INDEX, "function fitWindow()", "</script>"))

    def test_a_fit_rule_has_no_more_weight_than_the_media_query_it_replaces(self):
        """:where() keeps the weight of the rule the same, so a later rule that used to win still wins."""
        for m in re.finditer(r'(?<!:where\()html\[data-fit~="(w\d+|h\d+)"\](.*)', CSS):
            with self.subTest(flag=m.group(1)):
                self.assertTrue(m.group(2).lstrip().startswith("{"), m.group(0)[:80])      # (only the one variable rule)

    def test_the_flags_are_worked_out_in_page_pixels(self):
        fit = body_of(INDEX, "function fitWindow()", "(function () {\n      var z = null")
        self.assertIn("window.innerWidth / z", fit)
        self.assertIn("window.innerHeight / z", fit)
        self.assertIn("[1180, 1100, 860, 720].forEach", fit)
        self.assertIn("if (h <= 760)", fit)
        self.assertIn('root.style.setProperty("--vw", (w / 100) + "px")', fit)
        self.assertIn('root.style.setProperty("--vh", (h / 100) + "px")', fit)

    def test_the_flags_follow_the_window_and_a_new_size(self):
        self.assertIn('window.addEventListener("resize", fitWindow);', APP)
        self.assertIn("fitWindow();", body_of(APP, "function applyZoom(setting)", "/** Ctrl+="))

    def test_viewport_units_are_the_page_pixel_variables(self):
        self.assertNotRegex(re.sub(r"var\(--v[wh], 1v[wh]\)", "", re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)), r"\d(vw|vh)\b")
        for variable in ("--vw", "--vh"):
            self.assertIn(f"var({variable}, 1v{variable[-1]})", CSS)      # (1vw is what it was when the page has not set them)

    def test_the_body_is_the_height_of_the_window_and_scrolls_inside(self):
        self.assertIn("html, body { height: 100%; }", CSS)
        body = body_of(CSS, "\nbody {", "\n}")
        self.assertIn("overflow: hidden;", body)
        self.assertIn("grid-template-rows: 100%;", body)


class EveryPlaceThatMeasuresPixels(unittest.TestCase):
    """grep of getBoundingClientRect, clientX / clientY, offset*, client*, devicePixelRatio and canvas sizes: each is listed here."""

    def test_the_list_is_complete(self):
        found = {}
        for name, source in (("app.js", APP), ("setup.js", SETUP), ("stage.js", STAGE), ("commands.js", COMMANDS)):
            for what in ("getBoundingClientRect", "clientX", "clientY", "pageX", "pageY", "offsetX", "offsetY", "offsetWidth", "offsetHeight",
                         "clientWidth", "clientHeight", "elementFromPoint", "devicePixelRatio", "visualViewport", "innerWidth", "innerHeight", "movementX"):
                found[(name, what)] = code(source).count(what)
        self.assertEqual({k: v for k, v in found.items() if v}, {
            ("app.js", "getBoundingClientRect"): 10, ("app.js", "clientX"): 5, ("app.js", "clientY"): 3,
            ("app.js", "elementFromPoint"): 1, ("app.js", "devicePixelRatio"): 1, ("app.js", "clientWidth"): 2,
            ("app.js", "offsetWidth"): 1,
            # (the jumps of the Effects tab, markFxJump: the group titles and the sticky part are compared on the screen's scale;
            # the sticky part's height goes back as a page length; clientHeight only tells whether the list is at its end)
            # (the bar with the look that is on, placeFxBar: the settings and the sticky part, both on the screen's scale)
            # (usedByLine adds two offsetHeight: how much a delete window's card grew, and its offsetTop how much room there is
            # above it; both in page pixels, and go back as a page length)
            ("app.js", "offsetHeight"): 3, ("app.js", "clientHeight"): 1,
            # (setup.js: the Search index bar's height, and the More menu of a row: it sits under its button, which is on the screen's
            # scale, so the button's place and the window's size are divided by uiZoom() before they become the menu's place on the page;
            # where the page beside the side bar starts is divided by it too)
            ("setup.js", "offsetHeight"): 2, ("setup.js", "offsetWidth"): 2, ("setup.js", "getBoundingClientRect"): 2,
            ("setup.js", "innerWidth"): 1, ("setup.js", "innerHeight"): 1,
            # (seeTab: the chosen tab's place in its row is compared with how far the row is scrolled, all in page pixels)
            ("setup.js", "clientWidth"): 3,
            ("stage.js", "getBoundingClientRect"): 2, ("stage.js", "clientX"): 1, ("stage.js", "clientY"): 1,
            ("stage.js", "devicePixelRatio"): 2,
        }, "a new place that measures pixels: say here what it does with the size, then add it to this list")

    def test_sliders_are_a_share_of_their_own_width(self):
        slider = body_of(APP, "function bindSlider(", "const set = v")
        self.assertIn("(e.clientX - r.left) / r.width", slider)
        self.assertIn("both numbers are on the screen's scale", slider)

    def test_the_color_wheel_is_a_share_of_its_own_radius(self):
        wheel = body_of(APP, "function bindWheel()", "const done")
        self.assertIn("e.clientX - (r.left + r.width / 2)", wheel)
        self.assertIn("Math.hypot(dx, dy) / (r.width / 2)", wheel)
        self.assertIn("the pointer and this box are both on the screen's scale", wheel)

    def test_the_wheel_picture_is_big_enough_for_the_biggest_size(self):
        size = int(re.search(r'<canvas id="wheel" width="(\d+)"', INDEX).group(1))
        self.assertGreaterEqual(size, 250 * 1.5 * 1.5)      # (250 page pixels at 150%, on a screen with 1.5 times the dots)
        self.assertRegex(CSS, r"#wheel \{ width: 100%; height: 100%;")

    def test_the_kelvin_slider_is_a_share_of_its_own_width(self):
        self.assertIn("2200 + clamp((e.clientX - r.left) / r.width, 0, 1) * 4300", APP)

    def test_the_keyboard_painter_hands_the_screen_position_straight_to_elementFromPoint(self):
        paint = body_of(APP, "const keyAt = (x, y) =>", "const stroke")
        self.assertIn("document.elementFromPoint(x, y)", paint)
        self.assertIn("whatever the \"Text and control size\"", paint)
        stroke = body_of(APP, "const stroke = e =>", "board.addEventListener(\"pointerdown\"")
        self.assertIn("[e.clientX, e.clientY]", stroke)       # (screen to screen: nothing is turned into a page position)
        self.assertNotIn("uiZoom", stroke)

    def test_the_effect_cards_draw_with_more_dots_at_a_bigger_size(self):
        loop = body_of(APP, "function animatePreviews(ts)", "ctx.clearRect")
        self.assertIn("dpr = (window.devicePixelRatio || 1) * uiZoom()", loop)
        self.assertIn("Math.round(cv.clientWidth * dpr)", loop)
        self.assertIn("Math.round(14 * dpr)", loop)
        self.assertIn("Math.floor(cv.clientWidth / 9)", loop)      # (page pixels in, a count of dots out: nothing to scale)

    def test_the_stage_works_in_its_own_pixels(self):
        fit = body_of(STAGE, "const fit = () =>", "ST.fit = fit;")
        self.assertIn("ST.zoom = uiZoom();", fit)
        self.assertIn("ST.w = r.width / ST.zoom; ST.h = r.height / ST.zoom;", fit)
        self.assertIn("Math.round(r.width * ST.dpr)", fit)         # (the picture has a dot for each dot of the screen: sharp)
        self.assertIn("Math.round(r.height * ST.dpr)", fit)
        draw = body_of(STAGE, "function drawStage(ts)", "layoutStage();")
        self.assertIn("uiZoom() !== ST.zoom", draw)                 # (a new size makes the picture again)
        self.assertIn("ctx.setTransform(ST.dpr * ST.zoom, 0, 0, ST.dpr * ST.zoom, 0, 0)", body_of(STAGE, "layoutStage();", "const arranging"))

    def test_dragging_a_light_divides_the_pointer_by_the_size(self):
        pos = re.search(r"const pos = e => \{.*\};", STAGE).group(0)
        self.assertIn("(e.clientX - r.left) / z", pos)
        self.assertIn("(e.clientY - r.top) / z", pos)
        self.assertIn("z = ST.zoom || 1", pos)
        bind = body_of(STAGE, "function bindStage()", "$(\"#arrange\")")
        self.assertEqual(len(re.findall(r"e\.clientX", bind)), 1)       # (every pointer position in the stage comes from pos())
        self.assertEqual(len(re.findall(r"e\.clientY", bind)), 1)
        self.assertEqual(len(re.findall(r"= pos\(e\)", bind)), 2)

    def test_the_stage_hit_test_and_drag_math_stay_in_its_own_pixels(self):
        """Hit areas (9 and 14 page pixels around a light) and the stage width the drag divides by are in the same pixels as pos()."""
        self.assertIn("const dx = (x - g.x0) / ST.bands.usable;", STAGE)
        self.assertIn("const W = ST.w, H = ST.h, padX = 26;", STAGE)

    def test_setups_space_under_the_tabs_stays_in_page_pixels(self):
        self.assertIn('setProperty("--index-h", (nav.offsetHeight + 6) + "px")', SETUP)
        self.assertIn("page pixels in, page pixels out", SETUP)

    def test_nothing_else_reads_a_size_to_place_a_popup(self):
        """The tooltips are CSS (left/top: 50% beside the icon), the dialogs and the search box are centered by CSS and no code places them."""
        for name, source in (("app.js", APP), ("setup.js", SETUP), ("stage.js", STAGE)):
            with self.subTest(file=name):
                self.assertNotRegex(source, r"style\.(left|top|right|bottom|width|height|maxHeight|transform)\s*=\s*[^;]*(\.(offset|client)(Width|Height|Left|Top)|getBoundingClientRect)")
        self.assertIn("content: attr(data-tip)", CSS)

    def test_drag_to_reorder_uses_the_browsers_own_drag_and_no_pixels(self):
        drag = body_of(APP, "function presetDrag(card, p)", "function ")
        self.assertIn("dragover", drag)
        self.assertNotRegex(drag, r"client[XY]|getBoundingClientRect|offset[XY]")


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class TheStageAtEverySize(unittest.TestCase):
    """The real stage.js under Node (tests/stage_runner.js), with the screen showing everything `zoom` times bigger: the pointer
    and the canvas are on the screen's scale, so a light must still be grabbed, dragged and saved where the pointer is."""

    def same(self, got, want):
        """Equal, but numbers only to the last few digits (a pointer scaled by 1.15 and divided again is not exactly where it was)."""
        if isinstance(want, dict):
            self.assertEqual(sorted(got), sorted(want))
            for key in want:
                self.same(got[key], want[key])
        elif isinstance(want, list):
            self.assertEqual(len(got), len(want))
            for g, w in zip(got, want):
                self.same(g, w)
        elif isinstance(want, float) or isinstance(got, float):
            self.assertAlmostEqual(got, want, places=9)
        else:
            self.assertEqual(got, want)

    def test_the_same_drag_saves_the_same_place_at_every_size(self):
        from tests.test_stage_ui import ONE, STRIP, run
        base = run("drag", fixtures=ONE, stage=STRIP)
        self.assertEqual(len(base["calls"]), 1)
        for size in SIZES:
            with self.subTest(size=size):
                got = run("drag", fixtures=ONE, stage=STRIP, zoom=size / 100)
                self.assertTrue(got["grabbed"], "the light under the pointer is not grabbed")
                self.assertFalse(got["grabbedAfter"])
                self.same(got["calls"], base["calls"])
                self.same(got["during"], base["during"])

    def test_a_shaky_click_is_still_a_click_and_a_second_finger_still_waits(self):
        from tests.test_stage_ui import ONE, STRIP, run
        for size in SIZES:
            with self.subTest(size=size):
                self.assertEqual(run("click", fixtures=ONE, stage=STRIP, zoom=size / 100)["calls"], [])
                other = run("second", fixtures=ONE, stage=STRIP, zoom=size / 100)
                self.assertTrue(other["stillGrabbed"])
                self.assertEqual(len(other["calls"]), 1)

    def test_a_resize_during_a_drag_does_not_make_the_light_jump_at_any_size(self):
        from tests.test_stage_ui import ONE, STRIP, run
        base = run("resize", fixtures=ONE, stage=STRIP)
        for size in SIZES:
            with self.subTest(size=size):
                self.same(run("resize", fixtures=ONE, stage=STRIP, zoom=size / 100), base)


if __name__ == "__main__":
    unittest.main()
