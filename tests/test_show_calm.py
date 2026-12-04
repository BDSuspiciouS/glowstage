"""The Light show page scans like Setup: what you watch while it runs comes first (status line, stage, live tiles, Intensity,
Sync), and what is set once is one row each in one "Settings" card: name and value on the row, the details folded under it.
The order and the folds are read from index.html; the value lines and the fold opening of a Ctrl+K jump run in Node
(tests/show_calm_runner.js) with a small stand-in for the page."""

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
CSS = (UI / "style.css").read_text(encoding="utf-8")

PAGE = HTML[HTML.index('<section id="page-show"'):HTML.index("<!-- Setup -->")]
SETTINGS = PAGE[PAGE.index('id="show-settings"'):PAGE.index('class="card control control-note"')]
ROWS = ["Strobe", "Calmer at night", "Start by itself", "Listen to", "Colors", "Lights in the show"]


def run(case):
    out = subprocess.run(["node", str(Path(__file__).parent / "show_calm_runner.js")], input=json.dumps(case),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


class Order(unittest.TestCase):
    def test_what_you_watch_comes_first_and_the_settings_after(self):
        order = [PAGE.index(m) for m in ('id="show-sub"', 'class="stage card"', 'id="plot-hud"', 'id="show-intensity"',
                                         'id="show-sync"', 'id="show-settings"', 'class="card control control-note"')]
        self.assertEqual(order, sorted(order))

    def test_intensity_and_sync_stay_out_of_the_settings_card(self):
        for ident in ("show-intensity", "show-sync", "show-sync-auto", "show-sync-more"):
            self.assertNotIn(f'id="{ident}"', SETTINGS)

    def test_the_rows_come_in_the_agreed_order_and_say_their_name(self):
        names = re.findall(r"<strong>([^<]+)</strong>", SETTINGS)
        self.assertEqual(names, ROWS)

    def test_one_row_each(self):
        self.assertEqual(len(re.findall(r'class="show-row[ "]', SETTINGS)), len(ROWS))
        self.assertEqual(SETTINGS.count('role="heading"'), 1)      # ("Settings" itself)

    def test_every_control_keeps_its_id(self):
        for ident in ("show-strobe", "show-calm", "show-calm-note", "show-auto", "show-listen-pc", "show-listen-app", "show-listen-mic",
                      "show-app-pick", "show-mic-pick", "show-listen-more", "show-colors-music", "show-colors-mine", "show-colors-album",
                      "show-colors-paste", "show-colors-more", "show-colors-album-box", "show-colors-box", "show-colors", "show-colors-tray",
                      "show-colors-recent", "show-colors-pick", "show-album-now", "show-album-dots", "show-lights-pick"):
            self.assertEqual(HTML.count(f'id="{ident}"'), 1, ident)
        self.assertIn('id="show-lights"', HTML)      # (the Choose lights button of the header stays)
        self.assertIn('data-find="show_calmer_night"', SETTINGS)


class Folds(unittest.TestCase):
    def fold(self, key):
        start = SETTINGS.index(f'data-fold="{key}"')
        return SETTINGS[start:SETTINGS.index("</details>", start)]

    def test_the_switches_and_the_picker_button_are_on_the_row_itself(self):
        self.assertNotIn("<details", SETTINGS[:SETTINGS.index("<details")])      # (Strobe, Calmer at night, Start by itself)
        tail = SETTINGS[SETTINGS.index("</details>", SETTINGS.index('data-fold="show:colors"')):]
        self.assertNotIn("<details", tail)
        self.assertIn('id="show-lights-pick"', tail)

    def test_listen_to_folds_its_three_choices(self):
        fold = self.fold("show:listen")
        for ident in ("show-listen-pc", "show-listen-app", "show-listen-mic", "show-app-pick", "show-mic-pick", "show-listen-sub"):
            self.assertIn(f'id="{ident}"', fold)
        self.assertNotIn('id="show-listen-val"', fold[fold.index("</summary>"):])      # (the value is on the row's line)
        self.assertLess(fold.index('id="show-listen-val"'), fold.index("</summary>"))

    def test_colors_folds_the_picker_the_tray_and_the_cover(self):
        fold = self.fold("show:colors")
        for ident in ("show-colors-music", "show-colors-mine", "show-colors-album", "show-colors-paste", "show-colors", "show-colors-tray",
                      "show-colors-pick", "show-album-now", "show-colors-sub"):
            self.assertIn(f'id="{ident}"', fold)
        self.assertLess(fold.index('id="show-colors-val"'), fold.index("</summary>"))

    def test_a_jump_goes_to_the_row_and_opens_what_hides_it(self):
        i = APP.index('if (where.startsWith("show:"))')
        branch = APP[i:APP.index("S.findKey = where;", i)]
        self.assertLess(branch.index("unfoldTo(list[0])"), branch.index("landOn("))
        self.assertIn('.closest(".show-row, .control")', branch)

    def test_the_jump_targets_of_ctrl_k_sit_where_a_jump_can_find_them(self):
        for ident in ("show-calm", "show-listen-app", "show-listen-pc"):
            self.assertIn(f'id="{ident}"', SETTINGS)

    def test_the_rows_have_their_style_next_to_the_show_rules(self):
        self.assertIn(".show-row > .fold > summary", CSS)
        self.assertLess(CSS.index(".show-controls {"), CSS.index(".show-row {"))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Values(unittest.TestCase):
    def test_listen_to_says_what_it_listens_to(self):
        self.assertEqual(run({"listen": {}})["listen"], "What this PC plays")
        self.assertEqual(run({"listen": {"source": "default"}})["listen"], "A microphone")
        self.assertEqual(run({"listen": {"app": {"exe": "spotify.exe", "name": "Spotify", "state": "ok"}}, "apps": [{"exe": "spotify.exe", "name": "Spotify", "playing": True}]})["listen"], "Spotify")

    def test_colors_says_where_they_come_from(self):
        self.assertEqual(run({"colors": True})["colors"], "Follow the music")
        mine = {"settings": {"show_colors": ["#ff0000", "#00ff00", "#0000ff"]}}
        self.assertEqual(run({"colors": True, "data": mine})["colors"], "My colors (3)")
        album = {"settings": {"show_colors_source": "album"}, "album": {"colors": ["#112233"], "playing": True, "text": "Song"}}
        self.assertEqual(run({"colors": True, "data": album})["colors"], "From the album cover")

    def test_lights_in_the_show_counts_the_lights_that_join(self):
        lights = [{"id": f"l{i}"} for i in range(8)]
        self.assertEqual(run({"lights": True, "devices": lights, "data": {"showExcluded": ["l1", "l5"]}})["lights"], "6 of 8")
        self.assertEqual(run({"lights": True, "devices": lights})["lights"], "8 of 8")
        self.assertEqual(run({"lights": True, "devices": []})["lights"], "No lights yet")

    def test_a_jump_into_a_folded_control_opens_every_fold_around_it(self):
        self.assertEqual(run({"unfold": True})["unfold"], {"inner": True, "outer": True})


if __name__ == "__main__":
    unittest.main()
