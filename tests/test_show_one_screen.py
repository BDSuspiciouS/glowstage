"""The Light show page fits one screen: Intensity is one row under the stage, what the show hears is one slim strip, and
Sync is a folded row of Settings that says its state (and what needs you) without being opened. The code runs in Node
(tests/show_one_screen_runner.js) with a small stand-in for the page."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
HTML = (UI / "index.html").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
PAGE = HTML[HTML.index('<section id="page-show"'):HTML.index("<!-- Setup -->")]

SHOW = {"ai": True, "style": "Techno", "genres": ["Techno", "Electronic music"], "mood": "Exciting", "section": "drop",
        "bpm": 128, "half": False, "chord": "Am in C", "mine": False}


def run(case):
    out = subprocess.run(["node", str(Path(__file__).parent / "show_one_screen_runner.js")], input=json.dumps(case),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT, timeout=60).stdout
    return json.loads(out)


def row(sync, **audio):
    return run({"row": True, "audio": {"sync": sync, **audio}})["row"]


class Layout(unittest.TestCase):
    def test_intensity_is_one_row_with_its_two_words_around_the_slider(self):
        part = PAGE[PAGE.index("control-intensity"):PAGE.index('id="show-settings"')]
        order = [part.index(m) for m in ('id="show-int-val"', ">Smooth<", 'id="show-intensity"', ">Wild<")]
        self.assertEqual(order, sorted(order))
        self.assertRegex(CSS, r"\.control\.control-intensity \{[^}]*flex-direction: row")

    def test_sync_is_a_folded_row_that_keeps_its_parts(self):
        fold = PAGE[PAGE.index('data-fold="show:sync"'):]
        fold = fold[:fold.index('id="show-sync-note"')]
        summary = fold[:fold.index("</summary>")]
        self.assertIn('<strong>Sync</strong>', summary)
        self.assertIn('id="show-sync-val"', summary)
        for ident in ("show-sync", "show-sync-hint", "show-sync-auto", "show-sync-more"):
            self.assertIn(f'id="{ident}"', fold[len(summary):])
        self.assertIn("</details>", fold)                                    # (the note sits outside the fold)

    def test_the_readings_have_fixed_columns_so_nothing_jumps(self):
        rule = re.search(r"^\.readout \{([^}]*)\}", CSS, re.M).group(1)
        self.assertIn("repeat(3, minmax(0, 1fr))", rule)
        cell = re.search(r"^\.readout-cell \{([^}]*)\}", CSS, re.M).group(1)
        self.assertIn("height:", cell)
        self.assertIn("white-space: nowrap", cell)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class SyncRow(unittest.TestCase):
    def test_automatic(self):
        r = row({"ms": 0, "auto": True}, kind="local")
        self.assertEqual((r["value"], r["note"], r["auto"]), ("Automatic", "", False))

    def test_a_delay_you_set(self):
        r = row({"ms": 150, "auto": False}, kind="bluetooth", device="Headphones (WH-1000XM4)")
        self.assertEqual((r["value"], r["note"], r["auto"]), ("+150 ms, set by you", "", True))
        self.assertEqual(r["hint"], "Set for WH-1000XM4.")

    def test_bluetooth(self):
        self.assertEqual(row({"ms": 200, "auto": True}, kind="bluetooth")["value"], "+200 ms, for Bluetooth")

    def test_a_microphone_is_automatic_whatever_the_output_is(self):
        self.assertEqual(row({"ms": 0, "auto": True}, kind="microphone", source="default")["value"], "Automatic")

    def test_remote_desktop_is_said_without_opening(self):
        r = row({"ms": 0, "auto": True}, kind="remote")
        self.assertIn("Remote Desktop delays the sound", r["note"])
        self.assertEqual(row({"ms": 100, "auto": False}, kind="remote")["note"], "")      # (you have set it)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Readings(unittest.TestCase):
    def read(self, **show):
        return run({"readings": {"show": {**SHOW, **show}}})["readings"]

    def test_one_reading_each_with_its_label(self):
        r = self.read()
        self.assertFalse(r["hidden"])
        self.assertEqual([c["seen"] for c in r["cells"]], ["AI hearsTechno", "Right nowDrop", "Tempo128 BPM", "HarmonyAm in C"])      # (each with its small label)
        self.assertEqual(r["cells"][0]["title"], "AI hears: Techno · Techno, Electronic music · Exciting")
        self.assertEqual(r["cells"][1]["heard"], "Right now: Drop, Everything goes")
        self.assertEqual(r["cells"][2]["heard"], "Tempo: 128 BPM")
        self.assertEqual([c["hot"] for c in r["cells"]], [False, True, False, False])
        self.assertEqual(r["live"], "")                                   # (not read out as it changes, as before)

    def test_a_small_word_shows_when_it_is_news(self):
        r = self.read(half=True, ai=False, aiError="The AI model is missing")
        self.assertEqual(r["cells"][2]["seen"], "Tempo128 BPMHalf time")
        self.assertEqual(r["cells"][0]["seen"], "StyleTechnoThe AI model is missing")
        self.assertEqual(r["cells"][2]["heard"], "Tempo: 128 BPM, Half time")      # (said once)

    def test_no_show_no_strip(self):
        self.assertTrue(run({"readings": {"show": None}})["readings"]["hidden"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class JumpAndSlider(unittest.TestCase):
    def test_a_jump_to_sync_opens_its_fold_first(self):
        out = run({"jump": "show:#show-sync"})
        self.assertEqual(out["page"], "show")
        self.assertEqual(out["landed"], {"row": True, "control": True, "open": True})

    def test_ctrl_k_and_setup_search_find_sync(self):
        out = subprocess.run(["node", "-e", "const C = require('./glowstage/ui/commands.js');"
                              "process.stdout.write(JSON.stringify(['sync', 'bluetooth delay', 'latency'].map(q => (C.findSettings(q)[0] || {}).go)))"],
                             capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT, timeout=60).stdout
        self.assertEqual(json.loads(out), ["show:#show-sync"] * 3)

    def test_the_slider_still_saves_and_does_not_jump_back(self):
        out = run({"slider": True, "audio": {"sync": {"ms": 200, "auto": True}, "kind": "bluetooth"}})
        self.assertEqual(out["keys"]["calls"], [["set_show_sync", 250]])      # (two steps up, sent once)
        self.assertEqual(out["keys"]["value"], "+250 ms, set by you")
        self.assertEqual(out["keys"]["said"], "+250 ms")
        self.assertEqual(out["drag"], {"value": "0 ms, set by you", "at": "20", "calls": [["set_show_sync", 0]]})


if __name__ == "__main__":
    unittest.main()
