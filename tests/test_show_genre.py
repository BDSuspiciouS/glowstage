"""Music styles, on the Light show page: how many styles the show can tell apart, and the enhanced AI you can get for it. It was a
section of Setup's Games tab, where nobody looks for it, with a link to it under Listen to. The row runs with Node from the real
glowstage/ui/app.js (tests/show_genre_runner.js)."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
HTML = (UI / "index.html").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
COMMANDS = (UI / "commands.js").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
GENRE = {"state": "idle", "progress": 0, "message": "", "installed": False, "mb": 18, "name": "Discogs-EffNet",
         "maker": "Music Technology Group", "license": "CC BY-NC-SA 4.0", "licenseUrl": "license", "aboutUrl": "about"}
GETTING = {"state": "downloading", "progress": 0.42, "message": "Downloading the enhanced genre AI… 8 of 18 MB"}
DONE = {"state": "done", "progress": 1.0, "installed": True, "message": "The enhanced genre AI is installed"}


def run(*steps):
    out = subprocess.run(["node", str(Path(__file__).parent / "show_genre_runner.js")], input=json.dumps({"steps": list(steps)}),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def at(**over):
    return {"genre": {**GENRE, **over}}


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class TheRow(unittest.TestCase):
    def one(self, **over):
        return run(at(**over))["shots"][0]

    def test_the_line_says_how_many_styles_it_knows(self):
        self.assertEqual(self.one()["value"], "Knows about 50")
        self.assertEqual(self.one(**DONE)["value"], "Knows 400")
        self.assertEqual(self.one(**GETTING)["value"], "Getting 400, 42%")
        self.assertEqual(self.one(state="failed", message="Couldn't get the enhanced genre AI: no internet")["value"], "Couldn't get the 400")

    def test_the_button_says_what_it_gets_and_how_big_it_is(self):
        r = self.one()
        self.assertEqual(r["buttons"], ["Get the enhanced AI · 18 MB"])
        self.assertEqual(r["folded"], ["License", "About the model"])
        self.assertLessEqual(len(r["seen"].split()), 35)

    def test_while_it_downloads_there_is_a_bar_and_no_button(self):
        r = self.one(**GETTING)
        self.assertEqual((r["buttons"], r["bar"]), ([], "width:42%"))
        self.assertIn("8 of 18 MB", r["seen"])

    def test_after_a_failure_it_says_why_and_can_try_again(self):
        r = self.one(state="failed", message="Couldn't get the enhanced genre AI: no internet")
        self.assertEqual(r["buttons"], ["Try again"])
        self.assertIn("no internet", r["seen"])

    def test_once_it_is_there_it_can_go_again(self):
        r = self.one(**DONE)
        self.assertEqual(r["buttons"], ["Remove"])
        self.assertNotIn("is installed", r["seen"])          # (the line says it: once is enough)
        self.assertIn("runs on this PC, offline", r["text"])

    def test_the_license_and_the_maker_are_named_in_every_state(self):
        for over in ({}, GETTING, DONE, {"state": "failed", "message": "x"}):
            r = self.one(**over)
            self.assertIn("free for non-commercial use (CC BY-NC-SA 4.0)", r["text"])
            self.assertIn("Music Technology Group", r["text"])
            self.assertNotRegex(r["text"] + r["value"], r"\[object|undefined|NaN|null")

    def test_nothing_known_hides_the_row(self):
        self.assertTrue(run({"genre": None})["shots"][0]["hidden"])
        self.assertFalse(self.one()["hidden"])

    def test_the_buttons_do_it(self):
        r = run(at(), {"click": "Get the enhanced AI · 18 MB"}, at(**DONE), {"click": "Remove"})
        self.assertEqual(r["calls"], [["genre_ai_install"], ["genre_ai_remove"]])
        self.assertEqual(r["toasts"], ["Back to the built-in genre AI"])

    def test_it_is_only_drawn_again_when_something_changed(self):
        # (the page refreshes every second: a redraw would take the focus and close nothing for no reason)
        r = run(at(), at(), at(**GETTING), at(**{**GETTING, "progress": 0.421}), at(**DONE), at(**DONE))["shots"]
        self.assertEqual([s["fills"] for s in r], [1, 1, 2, 2, 3, 3])

    def test_the_focus_goes_to_the_row_when_the_button_you_used_is_gone(self):
        r = run(at(), {"focus": "Get the enhanced AI · 18 MB"}, at(**GETTING))["shots"]
        self.assertEqual(r[-1]["focus"], "show-genre-line")

    def test_it_says_when_it_arrived_once(self):
        said = ["Enhanced genre AI is on: the show now knows 400 music styles"]
        self.assertEqual(run(at(), at(**GETTING), at(**DONE), at(**DONE))["toasts"], said)
        self.assertEqual(run(at(**DONE), at(**DONE))["toasts"], [])          # (it was there already)


class ItsPlace(unittest.TestCase):
    def test_it_left_setup(self):
        self.assertNotIn("genreSection", SETUP)
        self.assertNotIn("set-genre", SETUP + APP + HTML)
        self.assertNotIn("show-ai-get", APP + HTML)

    def test_it_is_a_row_of_the_light_show_settings(self):
        card = HTML[HTML.index('id="show-settings"'):HTML.index("<!-- Setup -->")]
        for ident in ("show-genre-row", "show-genre-line", "show-genre-val", "show-genre"):
            self.assertEqual(card.count(f'id="{ident}"'), 1, ident)

    def test_the_arrival_is_told_on_every_page(self):
        body = APP[APP.index("\nfunction render() {"):]
        self.assertLess(body.index("genreArrived(S.data.genreAi);"), body.index('if (S.page === "home")'))

    def test_search_finds_it(self):
        row = next(line for line in COMMANDS.splitlines() if "Music styles the light show knows" in line)
        self.assertIn('go: "show:#show-genre-line"', row)
        self.assertIn('where: "Light show"', row)

    def test_every_line_of_the_card_has_one_height(self):
        self.assertRegex(CSS, re.compile(r"\.show-row > \.game-row, \.show-row > \.fold > summary \{ min-height: 34px; \}"))


if __name__ == "__main__":
    unittest.main()
