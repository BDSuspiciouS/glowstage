"""The layout checks of tools/window_check.py (tools/layout_check.py and layout_check.js): what the page script measures on a
small fake page (run with Node), and how the thresholds and sentences turn that into problems. Nothing here opens the app."""

import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "layout_check_runner.js"
APP = (ROOT / "glowstage" / "ui" / "app.js").read_text(encoding="utf-8")


def load_tool():
    spec = importlib.util.spec_from_file_location("layout_check_under_test", ROOT / "tools" / "layout_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lc = load_tool()
NODE = shutil.which("node")


def el(tag="div", rect=(0, 0, 100, 30), **kw):
    return {"tag": tag, "rect": list(rect), **kw}


def row(*children, rect=(0, 0, 900, 40)):
    return el("div", rect, **{"class": "row", "children": list(children)})


def scan(body, narrow=False, width=1000, height=800, **page):
    """Run the page script on a fake page (a list of elements inside <main class="main">)."""
    main = el("main", (0, 0, width, height), **{"class": "main", "children": body})
    with tempfile.TemporaryDirectory() as tmp:
        script, fake = Path(tmp) / "script.js", Path(tmp) / "page.json"
        script.write_text(lc.script(narrow), encoding="utf-8")
        fake.write_text(json.dumps({"width": width, "height": height, "body": [main], **page}), encoding="utf-8")
        r = subprocess.run([NODE, str(RUNNER), str(script), str(fake)], capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise AssertionError(r.stderr)
    return json.loads(r.stdout)


@unittest.skipUnless(NODE, "Node is needed")
class PageScript(unittest.TestCase):
    def test_the_script_parses(self):
        with tempfile.TemporaryDirectory() as tmp:
            for narrow in (False, True):
                f = Path(tmp) / f"s{narrow}.js"
                f.write_text(lc.script(narrow), encoding="utf-8")
                r = subprocess.run([NODE, "--check", str(f)], capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_healthy_page_gives_nothing(self):
        body = [el("h3", text="Automatic"), row(
            el("span", (0, 0, 120, 20), text="Name"), el("select", (130, 0, 200, 32)), el("input", (340, 0, 120, 32), attrs={"type": "text"}),
            el("input", (470, 0, 80, 32), attrs={"type": "checkbox"}), el("button", (560, 0, 80, 32), text="Save"))]
        found = scan(body)
        self.assertEqual(lc.findings_to_problems("setup", found), [])

    def test_the_stacked_row_is_found_with_its_heading(self):
        body = [el("h3", text="Automatic"), row(
            el("span", (0, 0, 40, 200), text="Name", **{"class": "row-name"}),
            el("select", (50, 0, 300, 100), **{"class": "pick"}))]
        found = scan(body)
        problems = lc.findings_to_problems("setup", found)
        self.assertEqual(len(problems), 2, problems)
        self.assertTrue(any("tall control" in p and "select" in p and "300x100" in p and "[Automatic]" in p and "select.pick" in p for p in problems), problems)
        self.assertTrue(any("tall text" in p and '"Name"' in p and "10 lines" in p and "[Automatic]" in p for p in problems), problems)

    def test_what_is_tall_on_purpose_is_left_out(self):
        body = [row(
            el("textarea", (0, 0, 300, 150)), el("canvas", (0, 0, 300, 300), **{"class": "wheel"}),
            el("button", (0, 0, 120, 120), **{"class": "preset-tile", "text": "Movie night"}),
            el("button", (0, 0, 120, 120), text="Card", children=[el("img"), el("span", (0, 0, 10, 10), text="x")]),
            el("select", (0, 0, 200, 120), attrs={"multiple": ""}),
            el("select", (0, 0, 200, 120), attrs={"data-layout-ok": ""}),
            el("div", (0, 0, 100, 100), attrs={"data-layout-ok": ""}, children=[el("select", (0, 0, 200, 120))]),
            el("input", (0, 0, 20, 120), attrs={"type": "color"}),
            el("p", (0, 0, 300, 160), text="A long explaining paragraph that is meant to be many lines high, so nothing is wrong here at all.", children=[]))]
        found = scan(body)
        self.assertEqual(found["tallControls"], [])
        self.assertEqual(lc.findings_to_problems("setup", found), [])

    def test_hidden_things_and_closed_dialogs_are_left_out(self):
        modal = el("div", (0, 0, 400, 400), id="modal", hidden=True, children=[el("select", (0, 0, 300, 100)), el("span", (0, 0, 0, 20), text="Gone")])
        hidden_page = el("section", (0, 0, 900, 700), hidden=True, children=[el("select", (0, 0, 300, 100))])
        found = scan([modal, hidden_page, el("select", (0, 0, 300, 100), hidden=True)])
        self.assertEqual(lc.findings_to_problems("home", found), [])

    def test_an_open_dialog_is_scanned(self):
        modal = el("div", (0, 0, 400, 400), id="modal", children=[el("h2", text="Breathe"), el("button", (0, 0, 60, 200), text="Start")])
        found = scan([modal])
        problems = lc.findings_to_problems("breathe", found)
        self.assertTrue(any("button" in p and "60x200" in p for p in problems), problems)

    def test_clipped_content_is_found_but_a_scroll_strip_and_off_to_the_side_are_not(self):
        body = [
            el("div", (0, 0, 200, 40), style={"overflowX": "hidden"}, **{"class": "clip"}, children=[el("span", (150, 0, 150, 20), text="Too wide here")]),
            el("div", (0, 50, 200, 40), style={"overflowX": "auto"}, **{"class": "strip"}, children=[el("span", (150, 50, 400, 20), text="Scrolls")]),
            el("div", (0, 100, 200, 40), style={"overflowX": "hidden"}, **{"class": "slides"}, children=[el("span", (260, 100, 100, 20), text="Next slide")]),
            el("div", (0, 150, 200, 40), style={"overflowX": "hidden"}, **{"class": "menuwrap"}, children=[el("div", (150, 150, 200, 20), style={"position": "absolute"}, text="Menu")]),
            el("div", (0, 200, 200, 40), style={"overflowX": "hidden"}, **{"class": "dots"}, children=[el("span", (0, 200, 400, 20), style={"textOverflow": "ellipsis"}, text="Cut with dots")]),
        ]
        problems = lc.findings_to_problems("setup", scan(body))
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("clipped", problems[0])
        self.assertIn("100 px outside main > div.clip", problems[0].replace("main.main", "main"))

    def test_a_page_that_scrolls_sideways_is_found(self):
        found = scan([], pageScroll=[1180, 1000])
        problems = lc.findings_to_problems("home", found)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("page scrolls sideways: 1180 px of content in 1000 px", problems[0])

    def test_text_squeezed_to_nothing_is_found_but_not_screen_reader_text(self):
        body = [row(el("span", (0, 0, 0, 20), text="Brightness", **{"class": "lbl"}), el("span", (0, 0, 1, 1), text="Hidden for sight", **{"class": "sr-only"}),
                    el("span", (0, 0, 0, 20), text="Faded", style={"opacity": "0"}), el("span", (0, 0, 0, 0), **{"class": "empty"}))]
        problems = lc.findings_to_problems("setup", scan(body))
        self.assertEqual(len(problems), 1, problems)
        self.assertIn('squeezed text: "Brightness" has 0 px of width', problems[0])

    def test_overlapping_controls_are_found_but_touching_and_nested_are_not(self):
        body = [
            el("button", (0, 0, 100, 32), text="A"), el("button", (80, 10, 100, 32), text="B"),            # 20 x 22 over each other
            el("button", (300, 0, 100, 32), text="C"), el("button", (400, 0, 100, 32), text="D"),          # only touching
            el("button", (600, 0, 100, 32), text="E"), el("select", (610, 5, 50, 20)),                     # one in the other
            el("button", (0, 300, 100, 32), text="F"), el("button", (50, 300, 100, 32), text="G", style={"position": "fixed"}),   # floats over the page
        ]
        problems = [p for p in lc.findings_to_problems("home", scan(body)) if "overlap" in p]
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("20x22 px overlap", problems[0])

    BOX = {"backgroundColor": "rgb(30, 30, 34)"}

    def close(self, *body, **page):
        return [p for p in lc.findings_to_problems("home", scan(list(body), **page)) if "no room under text" in p]

    def test_a_text_that_sticks_to_what_is_under_it_is_found(self):
        hint = el("p", (0, 0, 300, 20), text="Newest first.", **{"class": "hint"})
        edges = {f"border{side}{what}": v for side in ("Top", "Right", "Bottom", "Left") for what, v in (("Width", "1px"), ("Color", "rgb(255, 0, 0)"))}
        for what, under in {
            "card": el("div", (0, 20, 300, 40), style=self.BOX, **{"class": "under"}),
            "bordered": el("div", (0, 22, 300, 40), style=edges, **{"class": "under"}),
            "divided": el("div", (0, 20, 300, 40), style={"borderTopWidth": "1px", "borderTopColor": "rgb(60, 60, 60)"}, **{"class": "under"}),
            "titled": el("h3", (0, 20, 300, 20), text="Used last", **{"class": "under"}),
            "over it": el("div", (0, 18, 300, 40), style=self.BOX, **{"class": "under"}),
        }.items():
            with self.subTest(what):
                found = self.close(hint, under)
                self.assertEqual(len(found), 1, found)
                self.assertIn('"Newest first." is ', found[0])
                self.assertIn("under)", found[0])

    def test_air_side_by_side_and_what_is_in_the_block_itself_are_fine(self):
        text = el("p", (0, 0, 300, 20), text="Newest first.")
        clear = {"borderTopWidth": "1px", "borderTopColor": "rgba(0, 0, 0, 0)", "backgroundColor": "rgba(255, 255, 255, 0)"}
        for what, body in {
            "4 px of air": [text, el("div", (0, 24, 300, 40), style=self.BOX)],
            "padding counts as air": [el("p", (0, 0, 300, 26), text="Newest first.", style={"paddingBottom": "6px"}), el("div", (0, 26, 300, 40), style=self.BOX)],
            "next to it": [text, el("div", (300, 20, 300, 40), style=self.BOX)],
            "above it": [el("div", (0, 0, 300, 40), style=self.BOX), el("p", (0, 40, 300, 20), text="Newest first.")],
            "nothing to see": [text, el("div", (0, 20, 300, 40), style=clear)],
            "its own card": [el("div", (0, 0, 300, 40), style=self.BOX, children=[text])],
            "a second line": [text, el("p", (0, 20, 300, 20), text="What did it.")],
            "a dot": [text, el("span", (0, 20, 10, 10), style=self.BOX)],
            "floating": [text, el("div", (0, 20, 300, 40), style={**self.BOX, "position": "absolute"})],
        }.items():
            with self.subTest(what):
                self.assertEqual(self.close(*body), [])

    def test_what_a_scrolling_list_cuts_off_sticks_to_nothing(self):
        cut = el("div", (0, 0, 300, 100), style={"overflowY": "auto"}, children=[el("div", (0, 90, 300, 40), style=self.BOX)])
        self.assertEqual(self.close(cut, el("p", (0, 100, 300, 20), text="3 presets.")), [])
        text_cut = el("div", (0, 0, 300, 100), style={"overflowY": "auto"}, children=[el("p", (0, 85, 300, 40), text="Half in view")])
        self.assertEqual(self.close(text_cut, el("div", (0, 100, 300, 30), style=self.BOX)), [])

    def test_the_narrow_pass_only_looks_at_widths(self):
        body = [el("select", (0, 0, 300, 100)), el("span", (0, 0, 0, 20), text="Brightness")]
        found = scan(body, narrow=True)
        self.assertEqual(found["tallControls"], [])
        self.assertEqual(found["tallText"], [])
        problems = lc.findings_to_problems("setup", found, narrow=True)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("(setup, 600 px wide)", problems[0])


class Thresholds(unittest.TestCase):
    def tall(self, kind, height, **extra):
        return {"tallControls": [{"kind": kind, "path": "div > x", "heading": "Setup", "width": 100, "height": height, "text": "", **extra}]}

    def test_select_and_input_limit_is_64_and_button_limit_is_80(self):
        for kind, limit in (("select", 64), ("input", 64), ("button", 80)):
            with self.subTest(kind=kind):
                self.assertEqual(lc.findings_to_problems("v", self.tall(kind, limit)), [])
                found = lc.findings_to_problems("v", self.tall(kind, limit + 1))
                self.assertEqual(len(found), 1)
                self.assertIn(f"{kind} is 100x{limit + 1} px (over {limit}): div > x [Setup]", found[0])

    def test_text_is_tall_over_four_lines_and_only_when_short(self):
        def text(content, length=10):
            return {"tallText": [{"path": "span", "heading": "", "height": content, "content": content, "lineHeight": 20, "width": 30, "length": length, "text": "Name"}]}
        self.assertEqual(lc.findings_to_problems("v", text(80)), [])
        self.assertEqual(len(lc.findings_to_problems("v", text(100))), 1)
        self.assertEqual(lc.findings_to_problems("v", text(400, length=41)), [])

    def test_overflow_and_sideways_ignore_rounding(self):
        self.assertEqual(lc.findings_to_problems("v", {"sideways": [{"path": "page", "scroll": 1002, "client": 1000}]}), [])
        self.assertEqual(lc.findings_to_problems("v", {"overflow": [{"path": "a", "heading": "", "over": 2, "width": 50, "container": "b"}]}), [])
        self.assertEqual(len(lc.findings_to_problems("v", {"overflow": [{"path": "a", "heading": "", "over": 3, "width": 50, "container": "b"}]})), 1)

    def test_squeezed_means_under_four_px(self):
        q = lambda w: {"squeezed": [{"path": "span", "heading": "", "width": w, "height": 20, "text": "Hi"}]}
        self.assertEqual(len(lc.findings_to_problems("v", q(3.9))), 1)
        self.assertEqual(lc.findings_to_problems("v", q(4)), [])

    def test_a_list_scrolled_under_its_header_is_no_overlap(self):
        def problems(scrolled):
            head = {"class": "head", "rect": [0, 0, 300, 40], "style": {"position": "sticky"}, "children": [
                {"tag": "input", "id": "find", "attrs": {"type": "search"}, "rect": [0, 0, 300, 34]}]}
            card = {"tag": "button", "class": "card", "text": "Aurora", "rect": [0, 10, 140, 60]}
            body = [{"class": "list", "rect": [0, 0, 300, 400], "style": {"overflowY": "auto"}, "scrolled": scrolled, "children": [head, card]}]
            return [p for p in lc.findings_to_problems("effects", scan(body)) if "overlap" in p]
        self.assertEqual(problems(200), [])
        self.assertEqual(len(problems(0)), 1)               # (at its top nothing passes under it: then it is a real one)

    def test_overlap_needs_more_than_four_px_both_ways(self):
        def pair(dx, dy):
            return {"controls": [{"path": "a", "x": 0, "y": 0, "r": 100, "b": 30, "free": False}, {"path": "b", "x": 100 - dx, "y": 30 - dy, "r": 200, "b": 60, "free": False}]}
        self.assertEqual(lc.findings_to_problems("v", pair(4, 10)), [])
        self.assertEqual(lc.findings_to_problems("v", pair(10, 4)), [])
        self.assertEqual(len(lc.findings_to_problems("v", pair(5, 5))), 1)

    def test_text_needs_four_px_of_air(self):
        def near(gap):
            row = {"path": "p.hint", "heading": "", "text": "Newest first.", "gap": gap, "kind": "box", "next": "div.card"}
            return lc.findings_to_problems("home", {"close": [row]})
        self.assertEqual(near(lc.CLOSE_MIN), [])
        self.assertEqual(len(near(3.9)), 1)
        self.assertIn('"Newest first." is 0 px above a box (div.card)', near(0)[0])

    def test_many_findings_are_counted_not_listed(self):
        found = {"tallControls": [{"kind": "select", "path": f"s{i}", "heading": "", "width": 10, "height": 100, "text": ""} for i in range(10)]}
        problems = lc.findings_to_problems("v", found)
        self.assertEqual(len(problems), lc.MAX_PER_KIND + 1)
        self.assertIn("and 4 more", problems[-1])


class FakeDevTools:
    def __init__(self, fail_on_scan=False):
        self.calls, self.scripts, self.fail_on_scan = [], [], fail_on_scan

    def call(self, method, **params):
        self.calls.append((method, params))
        return {}

    def js(self, expression):
        if expression == "window.innerHeight":
            return 700
        if "(function (opts)" in expression:
            self.scripts.append(expression)
            if self.fail_on_scan:
                raise KeyboardInterrupt
            return {"width": 1000, "height": 700, "tallControls": [{"kind": "select", "path": "main > select", "heading": "Automatic", "width": 300, "height": 100, "text": ""}]}
        return None


class Driving(unittest.TestCase):
    def setUp(self):
        self._sleep = lc.time.sleep
        lc.time.sleep = lambda s: None

    def tearDown(self):
        lc.time.sleep = self._sleep

    def test_every_view_is_scanned_once_and_the_window_size_is_not_touched_by_default(self):
        d = FakeDevTools()
        problems = lc.layout_problems(d)
        self.assertEqual(len(d.scripts), len(lc.LAYOUT_VIEWS))
        self.assertEqual(d.calls, [])
        self.assertEqual(len(problems), len(lc.LAYOUT_VIEWS))
        self.assertTrue(all("tall control" in p and "[Automatic]" in p for p in problems))

    def test_the_narrow_pass_sets_600_and_always_puts_the_window_back(self):
        d = FakeDevTools()
        lc.layout_problems(d, narrow=True)
        methods = [m for m, _ in d.calls]
        self.assertEqual(methods, ["Emulation.setDeviceMetricsOverride", "Emulation.clearDeviceMetricsOverride"])
        self.assertEqual(d.calls[0][1]["width"], 600)
        self.assertEqual(d.calls[0][1]["height"], 700)
        self.assertEqual(len(d.scripts), 2 * len(lc.LAYOUT_VIEWS))
        self.assertTrue(any('"narrow": true' in s for s in d.scripts))
        broken = FakeDevTools(fail_on_scan=True)
        calls_before = len(broken.calls)
        with self.assertRaises(KeyboardInterrupt):
            lc.layout_problems(broken, narrow=True)    # (the wide pass fails first: nothing to put back yet)
        self.assertEqual(len(broken.calls), calls_before)

    def test_the_dialogs_are_scanned_too_each_once(self):
        views = lc.dialog_views(["openCycle()", "openFocus()", "openPresetMenu(S.data.presets[0])"])
        self.assertEqual(list(views), ["openCycle", "openPresetMenu"])        # (the focus timer has a view of its own)
        self.assertIn("await openPresetMenu(S.data.presets[0]);", views["openPresetMenu"])
        d = FakeDevTools()
        lc.layout_problems(d, dialogs=["openCycle()", "openFocus()"])
        self.assertEqual(len(d.scripts), len(lc.LAYOUT_VIEWS) + 1)

    def test_a_view_that_cannot_be_opened_is_reported_and_the_rest_go_on(self):
        class Flaky(FakeDevTools):
            def js(self, expression):
                if "openBreathe" in expression:
                    raise RuntimeError("openBreathe is not defined")
                return super().js(expression)
        problems = lc.layout_problems(Flaky())
        self.assertTrue(any("layout (breathe) could not be scanned" in p for p in problems))
        self.assertEqual(len([p for p in problems if "tall control" in p]), len(lc.LAYOUT_VIEWS) - 1)

    def test_the_views_only_call_functions_the_app_has(self):
        for fn in ("go", "closeSheet", "switchTab", "openFocus", "closeModal", "openBreathe", "openSleepTimer", "openSearch", "closeSearch"):
            self.assertIn(f"function {fn}(", APP, fn)
        for page in ("home", "presets", "show", "setup"):
            self.assertIn(f"go('{page}')", " ".join(lc.LAYOUT_VIEWS.values()))

    def test_window_check_runs_the_layout_checks_with_a11y_or_layout(self):
        source = (ROOT / "tools" / "window_check.py").read_text(encoding="utf-8")
        self.assertIn('"--a11y" in sys.argv or "--layout" in sys.argv', source)
        self.assertIn("layout_check.layout_problems(d", source)
        self.assertIn("dialogs=DIALOGS", source)
        self.assertIn('"--layout-narrow" in sys.argv', source)


if __name__ == "__main__":
    unittest.main()
