"""Home, Presets, the Light show and the Color & effects panel are as calm as Setup: one short line under a control, the rest
folded under "How it works", and a light's name on Home can wrap to two lines and carries its full name. The notes of the
Effects tab are read out of app.js with Node (tests/calm_pages_runner.js); the rest are static checks on the source."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
APP = (UI / "app.js").read_text(encoding="utf-8")
HTML = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")

# the most words a visible line under a control or heading may have (the status lines that tell what is happening now excepted)
LINE_BUDGET = 15
SHORT_BUDGET = 12

words = lambda text: len(re.findall(r"\S+", text))


def read_notes():
    out = subprocess.run(["node", str(Path(__file__).parent / "calm_pages_runner.js")], capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class EffectsTab(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.notes = read_notes()

    def test_every_look_has_one_short_line_and_the_rest_folded(self):
        for fx, (line, more) in self.notes["fx"].items():
            with self.subTest(fx=fx):
                self.assertLessEqual(words(line), LINE_BUDGET, line)
                self.assertEqual(line.count(". "), 0, f"{fx}: one sentence only")
                self.assertTrue(more, f"{fx}: nothing under How it works")

    def test_the_rest_of_a_look_is_not_the_line_said_again(self):
        for fx, (line, more) in self.notes["fx"].items():
            with self.subTest(fx=fx):
                self.assertNotIn(line.rstrip("."), more)

    def test_the_privacy_words_are_kept_in_the_fold(self):
        said = {fx: more for fx, (line, more) in self.notes["fx"].items()}
        for fx in ("app_color", "album_colors", "key_heat", "typing", "pc_load"):
            self.assertRegex(said[fx], r"keeps? (and sends )?nothing|sends nothing|saves and sends nothing", fx)

    def test_the_note_of_the_tab_is_one_line_and_a_fold(self):
        self.assertIn("const [say, more] = fxNote(fx, audio, mineOn);", APP)
        self.assertIn('setNoteMore($("#fx-note-more"),', APP)
        self.assertNotIn('$("#fx-note").textContent = !fx', APP)
        self.assertIn('id="fx-note-more"', HTML)

    def test_the_notes_that_tell_what_is_happening_now_stay_short(self):
        # (the light show look, the sun, the screen: a line that says what is going on, the how under the fold)
        show = APP[APP.index("function showNote("):APP.index("/* ---- light show page ---- */")]
        self.assertIn("return [ear, more];", show)
        self.assertRegex(show, r"return \[`\$\{genre\}")
        sun = APP[APP.index("function sunNote("):APP.index("const SHOW_SECTIONS")]
        self.assertIn('return ["Follows the sun through the day.", how];', sun)

    def test_the_pulse_notes_are_short_and_the_rest_is_folded(self):
        for line in ("This look already moves to the music.", "Built-in effects can't pulse.", "The light swells on each beat."):
            self.assertIn(f'"{line}"', APP)
            self.assertLessEqual(words(line), 8)
        self.assertEqual(HTML.count('class="pulse-more note-more"'), 2)         # (one under each tab's switch)
        self.assertIn('setNoteMore($(".pulse-more", box), "pulse-" + box.closest(".tab-panel").id,', APP)


class LightShowPage(unittest.TestCase):
    def test_the_hints_under_the_sliders_are_short(self):
        body = APP[APP.index("function renderSync("):APP.index("/* Windows' \"Show animations\" off")]
        hint = body[body.index('$("#show-sync-hint").textContent'):body.index("// (the why")]
        for line in re.findall(r'"([^"]+)"', hint):
            self.assertLessEqual(words(line), LINE_BUDGET, line)
        self.assertNotIn("Bluetooth plays the sound about 0.2 s late", hint)         # (that is the why, under How it works)
        self.assertIn('setNoteMore($("#show-sync-more"), "show-sync",', body)
        self.assertIn("Bluetooth plays the sound about 0.2 s late, so the lights wait for it.", body)

    def test_the_sub_lines_of_the_cards_are_short(self):
        for line in ("Hears the room: for a record player, a party or a band.", "The sound this PC plays. No microphone.",
                     "The cover's colors, changing with each song.", "Every color comes from yours; the moves stay the same.",
                     "The music picks them, following the chords.", "Needs quiet hours (Setup)"):
            self.assertIn(f'"{line}"', APP)
            self.assertLessEqual(words(line), LINE_BUDGET, line)

    def test_the_listen_notes_keep_the_privacy_line_short_and_fold_the_rest(self):
        self.assertIn('const MIC_NOTE = ["Heard on this PC and thrown away: nothing is recorded, saved or sent.",', APP)
        self.assertIn('const APP_NOTE = ["Heard on this PC and thrown away: nothing is recorded, saved or sent.",', APP)
        self.assertIn('setNoteMore($("#show-listen-more"), "show-listen-" + which, more)', APP)
        self.assertIn("Windows shows its microphone icon in the taskbar", APP)
        self.assertIn('id="show-listen-more"', HTML)
        self.assertIn('id="show-colors-more"', HTML)
        self.assertIn('id="show-sync-more"', HTML)

    def test_how_it_works_is_a_fold_and_keeps_its_ids(self):
        card = HTML[HTML.index('class="card control control-note"'):HTML.index("</section>", HTML.index('class="card control control-note"'))]
        self.assertIn('<details class="fold" data-fold="info:show-how">', card)
        self.assertIn('id="show-how"', card)
        self.assertIn('id="show-ai-get"', card)
        self.assertLess(card.index("<details"), card.index('id="show-how"'))            # (the long text sits inside the fold)
        self.assertLess(card.index('id="show-how"'), card.index("</details>"))

    def test_the_calmer_at_night_row_keeps_its_mark_and_says_where_quiet_hours_are_set(self):
        self.assertIn('data-find="show_calmer_night"', HTML)
        self.assertIn("Set quiet hours in Setup → Schedule.", HTML)


class PresetsAndHome(unittest.TestCase):
    def test_the_presets_page_has_one_line_and_a_fold(self):
        head = HTML[HTML.index('id="presets-title"'):HTML.index('id="take-turns"')]
        sub = re.search(r'<p class="page-sub">([^<]+)</p>', head).group(1)
        self.assertEqual(sub, "One click sets every light.")
        self.assertIn('data-fold="info:presets"', head)
        self.assertIn("Presets also show up in the tray menu. Drag one to change the order.", head)

    def test_the_empty_states_say_one_thing(self):
        self.assertEqual(HTML.count("Check that your lights are on and on the same Wi-Fi or network."), 2)
        self.assertNotIn("looks for lights on your network all the time", HTML + APP)
        self.assertLessEqual(words("Check that your lights are on and on the same Wi-Fi or network."), LINE_BUDGET)

    def test_a_card_name_wraps_to_two_lines_before_it_is_cut(self):
        rule = re.search(r"^\.tile-name \{([^}]*)\}", CSS, re.M).group(1)
        self.assertIn("-webkit-line-clamp: 2", rule)
        self.assertIn("line-clamp: 2", rule)
        self.assertNotIn("nowrap", rule)
        self.assertIn("overflow-wrap: break-word", rule)               # (one long word with no space wraps too, but only when it doesn't fit)
        self.assertIn("overflow: hidden", rule)

    def test_the_name_gets_the_room_of_the_card_head(self):
        # ("Commander Core" broke as "Commande / r Core": the lock button and the gaps took the name's room)
        lock = re.search(r"^\.tile-lock \{[^}]*\}", CSS, re.M | re.S).group(0)
        self.assertIn("width: 24px", lock)
        self.assertIn("gap: 8px", re.search(r"^\.tile-top \{([^}]*)\}", CSS, re.M).group(1))

    def test_a_card_carries_its_full_name(self):
        tile = APP[APP.index("function updateTile("):APP.index("function renderTiles(")]
        self.assertIn("node.setAttribute(\"aria-label\", d.name);", tile)
        self.assertIn("open.title = d.name;", tile)                    # (the tooltip shows the whole name)
        self.assertIn("`${d.name}${isLocked(d.id) ? \", left alone\" : \"\"}, open color and effects`", tile)
        group = APP[APP.index("function makeGroupCard("):APP.index("function makeGroupCard(") + 900]
        self.assertIn('h("div", { class: "tile-text", title: name }', group)

    def test_the_card_does_not_grow_much(self):
        # (a name takes at most two lines at 14 px; the card has no fixed height to break)
        rule = re.search(r"^\.tile-name \{([^}]*)\}", CSS, re.M).group(1)
        self.assertRegex(rule, r"line-height: 1\.[0-3]")
        self.assertIn("min-width: 0", CSS[CSS.index(".tile-line .tile-name"):][:80])

    def test_the_home_notes_lost_their_second_thoughts(self):
        for gone in ("Don't see it? It waits behind a blinking shield", "It answers now, but this can make the light show stutter",
                     "Update with one click: Glowstage gets it from GitHub, checks it and restarts."):
            self.assertNotIn(gone, APP)


class Folds(unittest.TestCase):
    def test_the_hosts_of_the_folds_exist_and_start_hidden(self):
        for host in ("fx-note-more", "show-sync-more", "show-listen-more", "show-colors-more", "fx-weather-more"):
            self.assertRegex(HTML, rf'<div id="{host}" class="note-more" hidden></div>')
        self.assertIn(".note-more[hidden] { display: none; }", CSS)

    def test_the_helper_draws_a_fold_only_when_the_words_change(self):
        fn = APP[APP.index("function setNoteMore("):APP.index("function renderEffects()")]
        self.assertIn("host.hidden = !more;", fn)
        self.assertIn("if (host.dataset.sig === sig) return;", fn)
        self.assertIn("moreInfo(key, more)", fn)

    def test_every_key_is_prefixed_by_its_page(self):
        keys = re.findall(r'setNoteMore\([^,]+,\s*("[^"]+"|`[^`]+`)', APP)
        self.assertTrue(keys)
        for key in keys:
            self.assertRegex(key, r'^["`](fx|pulse|show)')


if __name__ == "__main__":
    unittest.main()
