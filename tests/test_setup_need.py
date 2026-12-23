"""Setup says which tab needs you: a line under the title (a button that goes there) and the sidebar's orange dot on the tab,
with its words in the tab's name. The head of Setup lines up with its cards. The code is cut out of glowstage/ui/setup.js and
run with Node (tests/setup_need_runner.js)."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_need_runner.js"
UI = ROOT / "glowstage" / "ui"
HTML = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
SETUP = (UI / "setup.js").read_text(encoding="utf-8")

LAMP = {"text": "Floor lamp isn't paired yet", "tabs": {"lights": "Floor lamp isn't paired yet"}}
BOTH = {"text": "2 things need you in Setup",
        "tabs": {"lights": "Floor lamp isn't paired yet", "app": "Glowstage Service isn't running"}}


def run(*steps):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"steps": steps}), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Painted(unittest.TestCase):
    def test_the_line_and_the_tab_say_what_needs_you(self):
        r = run(LAMP)
        got = r["seen"][0]
        self.assertFalse(got["hidden"])
        self.assertEqual(got["words"], LAMP["text"])
        lights, games, app = got["tabs"]
        self.assertEqual(lights, {"dot": True, "label": "Lights, Floor lamp isn't paired yet", "title": LAMP["text"]})
        self.assertEqual(games, {"dot": False, "label": None, "title": None})
        self.assertFalse(app["dot"])
        self.assertEqual(r["landed"], [LAMP["text"]])                    # (the line is a way there)

    def test_lights_and_the_service_give_both_tabs_the_dot(self):
        lights, games, app = run(BOTH)["seen"][0]["tabs"]
        self.assertEqual(lights["label"], "Lights, Floor lamp isn't paired yet")
        self.assertEqual(app["label"], "App, Glowstage Service isn't running")
        self.assertTrue(lights["dot"] and app["dot"])
        self.assertFalse(games["dot"])

    def test_it_all_goes_when_nothing_needs_you(self):
        got = run(BOTH, None)["seen"][1]
        self.assertTrue(got["hidden"])
        self.assertEqual(got["words"], "")
        for tab in got["tabs"]:
            self.assertEqual(tab, {"dot": False, "label": None, "title": None})


class Head(unittest.TestCase):
    def test_the_line_replaces_the_subtitle_and_is_a_hidden_button_until_needed(self):
        head = HTML[HTML.index('id="setup-title"'):HTML.index('id="setup-find"')]
        self.assertNotIn("page-sub", head)
        self.assertRegex(head, r'<button id="setup-need" class="setup-need" type="button" hidden>')
        self.assertIn('class="need-dot" aria-hidden="true"', head)

    def test_the_line_takes_no_room_so_the_page_does_not_jump(self):
        self.assertRegex(CSS, r"\.setup-need \{ position: absolute; top: 100%")
        self.assertRegex(CSS, r"\.setup-need\[hidden\], \.need-dot\[hidden\] \{ display: none; \}")

    def test_the_head_is_as_wide_as_the_cards_and_the_scrollbar_keeps_its_room(self):
        body = re.search(r"\.setup-body \{[^}]*max-width: (\d+)px", CSS).group(1)
        head = re.search(r"#page-setup \.page-head \{[^}]*max-width: (\d+)px", CSS).group(1)
        self.assertEqual(head, body)
        self.assertRegex(CSS, r"\.main:has\(> #page-setup:not\(\[hidden\]\)\) \{ scrollbar-gutter: stable; \}")

    def test_the_tab_dot_takes_no_room_and_shows_in_contrast_themes(self):
        self.assertRegex(CSS, r"\.set-tabs \.need-dot \{ position: absolute;")
        forced = CSS[CSS.index("forced-colors: active"):]
        self.assertRegex(forced, r"\.nav-badge, \.need-dot[^{]*\{ background: Mark; \}")

    def test_the_line_is_painted_even_while_you_type_in_a_field(self):
        render = SETUP[SETUP.index("function renderSettings("):]
        self.assertLess(render.index("paintSetupNeed();"), render.index("isTextLike(active)) return;"))


if __name__ == "__main__":
    unittest.main()
