"""Setup is calm: the sections the user reads most (Automatic, App, Lights, Home Assistant, ...) stay short. The real
glowstage/ui/setup.js is drawn with a small stand-in for the page (tests/setup_short_runner.js, run with Node) and the words
you read without opening a fold are counted: titles, hints, button names. The choices of a menu and what sits inside a fold
("How it works", "Keyboard keys", "Advanced") don't count, because they are not read until opened.

Before the sections were shortened the same sample drew these counts (words in view, with everything off / with everything on):
Automatic 459 / 1133, App 428 / 912, Lights 205, Razer 80 / 86, SteelSeries 109 / 111, Home Assistant 239 / 240,
Phone remote 69 / 153, Backups 49. The budgets below are at most about half of that."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_short_runner.js"
SETUP = (ROOT / "glowstage" / "ui" / "setup.js").read_text(encoding="utf-8")


def draw(which, state="off", dump=False):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"which": which, "state": state, "dump": dump}),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


# (section, words in view with everything off, with everything on)
BUDGETS = [
    ("automaticSection", 240, 420),
    ("appSection", 200, 260),
    ("lightsSection", 110, 110),
    ("razerSection", 40, 50),
    ("steelseriesSection", 40, 40),
    ("mqttSection", 30, 45),
    ("phoneSection", 40, 90),
    ("backupSection", 40, 40),
    ("hubsSection", 20, 20),
    ("addSection", 30, 30),
    ("openrgbSection", 35, 35),
]

# the rows of the keyboard, in the order Setup draws them, and the command line
KEY_ROWS = ["lock-keys", "mic-mute", "signal-keys", "volume-keys", "timer-keys", "game-keys", "hotkey-glow"]


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Words(unittest.TestCase):
    def test_each_section_stays_under_its_budget(self):
        for which, off, on in BUDGETS:
            for state, budget in (("off", off), ("on", on)):
                with self.subTest(section=which, everything=state):
                    got = draw(which, state)["words"]
                    self.assertLessEqual(got, budget, f"{which} shows {got} words ({state}), the budget is {budget}")

    def test_no_line_in_view_in_automatic_or_app_is_a_paragraph(self):
        # (a hint under a row or a heading is one short sentence or two: the rest is under How it works)
        for which in ("automaticSection", "appSection"):
            for state in ("off", "on"):
                for text in draw(which, state, dump=True)["texts"]:
                    with self.subTest(section=which, everything=state, text=text[:40]):
                        self.assertLessEqual(len(text.split()), 32, text)

    def test_the_sections_have_a_how_it_works_for_what_was_cut(self):
        for which in ("automaticSection", "lightsSection", "phoneSection", "mqttSection"):
            with self.subTest(section=which):
                self.assertIn("How it works", draw(which)["folds"])

    def test_razer_and_steelseries_explain_themselves_behind_their_own_line(self):
        for which, name, cut in (("razerSection", "Razer devices (beta)", "Chroma"), ("steelseriesSection", "SteelSeries devices (beta)", "two zones")):
            with self.subTest(section=which):
                got = draw(which, dump=True)
                self.assertEqual(got["folds"], [f"{name} · Off"])
                self.assertNotIn(cut, " ".join(got["texts"]))


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class AppFolds(unittest.TestCase):
    def test_the_key_rows_and_the_command_line_are_inside_a_fold(self):
        got = draw("appSection", "on")
        for key in KEY_ROWS + ["command-line"]:
            with self.subTest(row=key):
                self.assertIn(key, got["folded"])
                self.assertNotIn(key, got["visible"])

    def test_the_folds_are_named_by_what_is_inside(self):
        folds = draw("appSection", "on")["folds"]
        for start in ("Keyboard keys: ", "Advanced: "):
            self.assertTrue(any(f.startswith(start) for f in folds), folds)

    def test_what_most_people_change_stays_in_view(self):
        got = draw("appSection", "off")["visible"]
        for key in ["theme", "ui_zoom", "close_to_tray", "autostart", "check_updates", "auto-update", "hotkeys", "show_strobe",
                    "soft_flashes"]:
            with self.subTest(row=key):
                self.assertIn(key, got)

    def test_the_command_line_and_the_key_rows_are_drawn_in_a_fold_in_the_source(self):
        a = SETUP.index("function appSection()")
        body = SETUP[a:SETUP.index('/* "Change keys": every hotkey action', a)]
        keys = body.index('foldable("app-keyboard-keys"')
        advanced = body.index('foldable("app-advanced"')
        for call in ("lockKeysRows()", "micMuteRows()", "signalKeysRows()", "volumeRows()", "timerKeysRows()", "gameKeysRows()", "hotkeyGlowRows()"):
            self.assertGreater(body.index(call), keys, call)
            self.assertLess(body.index(call), body.index('h("h4", { class: "set-sub", text: "Help and about" })'), call)
        self.assertGreater(body.index("commandLineRows("), advanced)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class AutomaticRows(unittest.TestCase):
    MARKS = ["auto_game", "auto_video", "auto_call", "auto_show", "app-looks", "attention", "sound-alerts", "clap", "net-watch",
             "rain-watch", "air-watch", "busy", "away_lights", "idle_dim", "battery", "obs", "auto_live", "obs-scenes"]

    def test_every_row_of_automatic_is_still_there(self):
        # (in view when it is on, in its group's fold when it is off: tests/test_setup_automatic.py)
        got = draw("automaticSection", "off")
        for key in self.MARKS:
            with self.subTest(row=key):
                self.assertEqual((got["visible"] + got["folded"]).count(key), 1)

    def test_the_explanations_are_in_one_fold_at_the_end(self):
        self.assertEqual(draw("automaticSection", "on")["folds"][-1], "How it works")
        a = SETUP.index("function automaticSection()")
        self.assertLess(SETUP.index("obsLooks(pick),", a), SETUP.index("automaticInfo());", a))

    def test_what_a_privacy_note_said_is_still_said(self):
        # (something that leaves the PC, the microphone, the camera: a short line stays in view)
        texts = " ".join(draw("automaticSection", "on", dump=True)["texts"])
        for needle in ("only checks whether they are in use", "Open-Meteo", "rough location", "thrown away", "nothing is recorded, saved or sent",
                       "real smoke alarm"):
            with self.subTest(note=needle):
                self.assertIn(needle, texts)

    def test_the_obs_connection_fields_show_only_while_obs_is_on(self):
        self.assertIn('o.on ? h("div", { class: "toggle-row", style: "cursor:default" }, h("span", { text: "Port of OBS\'s WebSocket server" }), port) : null',
                      SETUP)
        self.assertIn('o.on ? h("label", { class: "toggle-row" }, h("span", { text: "It counts when you" })', SETUP)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class OtherSections(unittest.TestCase):
    def test_home_assistant_off_is_the_switch_and_one_line_with_the_broker_in_a_fold(self):
        off = draw("mqttSection", "off")
        self.assertIn("Broker settings", off["folds"])
        self.assertIn("mqtt-broker", off["folded"])
        self.assertIn("mqtt", off["visible"])
        on = draw("mqttSection", "on")
        self.assertNotIn("Broker settings", on["folds"])
        self.assertIn("mqtt-broker", on["visible"])

    def test_razer_lists_its_devices_only_while_it_is_on(self):
        self.assertEqual(draw("razerSection", "off")["controls"], 1)
        on = draw("razerSection", "on")
        self.assertEqual(on["controls"], 1)                      # (the switch is the row's control; the ticks are in its fold, "Devices you have")
        self.assertGreater(on["foldedControls"], 1)
        self.assertEqual(len(on["folds"]), 1)                    # (the row's own line)
        self.assertEqual(draw("razerSection", "off")["foldedControls"], 0)

    def test_lights_keep_their_buttons(self):
        # (a light is one row now: Find and More on it, the rest of its buttons in its More menu (tests/test_setup_lights.py):
        # 4 lights, 2 buttons each, and the search and the choices)
        r = draw("lightsSection")                      # (the two settings at their default are behind one line now)
        self.assertGreaterEqual(r["controls"] + r["foldedControls"], 12)
        self.assertEqual(r["foldedControls"], 2)

    def test_the_service_line_still_says_what_does_not_work_and_how_to_fix_it(self):
        texts = draw("appSection", "off", dump=True)["texts"]
        at = [i for i, t in enumerate(texts) if t.startswith("Glowstage Service")]
        self.assertEqual(len(at), 1)
        line = [" ".join(texts[at[0]:at[0] + 3])]      # (its title, the short line under it and its button)
        for needle in ("isn't running", "Updates can't install", "OpenRGB can't start as administrator", "Restart Glowstage Service"):
            self.assertIn(needle, line[0])


if __name__ == "__main__":
    unittest.main()
