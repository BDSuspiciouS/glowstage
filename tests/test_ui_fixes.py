"""Window fixes that can be tried without a window: what makes Setup redraw (and what must not), the check that
tells a call worked before a success toast, and the guard that keeps a newer Arrange move from being forgotten.
The code is cut out of glowstage/ui/*.js and run with Node (tests/ui_fixes_runner.js)."""

import copy
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "ui_fixes_runner.js"


def run(case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def state():
    return {
        "devices": [{"id": "a", "name": "Desk", "online": True}], "locked": [], "hubs": [], "openrgb": {"status": "connected"},
        "razer": {"on": False}, "steelseries": {"on": False}, "genreAi": {"state": "downloading", "progress": 0.41, "active": "yamnet"},
        "settings": {"x": 1}, "drivers": [], "stage": {}, "schedules": [], "presets": [], "groups": [],
        "games": {
            "cs2": {"found": True, "connected": True, "inMatch": True, "team": "CT", "health": 100, "receiving": True},
            "lol": {"on": True, "inMatch": True, "team": "ORDER", "health": 90},
            "dota": {"found": True, "connected": True, "inMatch": False, "team": None, "health": 0, "receiving": False},
            "rl": {"found": True, "connected": True, "inMatch": True, "team": "blue", "boost": 33, "receiving": True},
            "elite": {"on": True, "found": True, "running": True, "where": "Sol"},
            "racing": {"on": True, "forzaPort": 5300, "f1Port": 20777, "outgaugePort": 4444, "gt7Address": "", "receiving": True,
                       "inRace": True, "game": "Forza", "seen": "Forza", "problem": ""},
            "wt": {"on": True, "port": 8111, "name": "me", "receiving": True, "inGame": True, "inVehicle": True, "kind": "tank"},
        },
        "obs": {"on": True, "port": 4455, "when": "both", "hasPassword": True, "status": "connected", "version": "30", "streaming": False,
                "recording": False, "scene": "Game", "scenes": ["Game", "Talk"], "live": False, "text": "Connected to OBS 30"},
        "mqtt": {"on": True, "host": "h", "port": 1883, "user": "", "tls": False, "base": "", "defaultBase": "glowstage/pc",
                 "hasPassword": False, "status": "connected", "text": "Connected", "lights": 4},
        "night": {"on": False, "from": "23:00", "to": "07:00", "max": 30}, "micMute": {"keys": [], "keyboards": []},
        "volumeKeys": {"keyboards": []}, "presence": {"on": False, "lights": "room"}, "updating": {"canInstall": False},
    }


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class SetupSignature(unittest.TestCase):
    def sigs(self, *changes):
        base = state()
        states = [base]
        for change in changes:
            s = copy.deepcopy(base)
            change(s)
            states.append(s)
        return run({"case": "signature", "states": states})["sigs"]

    def test_live_numbers_do_not_redraw(self):
        def live(s):
            s["games"]["cs2"]["health"] = 40
            s["games"]["lol"]["health"] = 10
            s["games"]["rl"]["boost"] = 90
            s["games"]["dota"]["health"] = 55
            s["obs"]["scene"] = "Talk"
            s["obs"]["streaming"] = True
            s["mqtt"]["lights"] = 9
            s["genreAi"]["active"] = "effnet"
            s["genreAi"]["progress"] = 0.42
            s["night"].update(active=True, until=99.0)
            s["micMute"].update(muted=True, shown=True)
            s["volumeKeys"].update(level=0.4, muted=True, shown=True)
            s["presence"].update(plan={"on": "17:00"}, going=True, lit=3)
            s["updating"].update(state="downloading", progress=0.3, message="Getting it")
        a, b = self.sigs(live)
        self.assertEqual(a, b)

    def test_what_setup_draws_redraws(self):
        changes = [
            lambda s: s["games"]["cs2"].update(inMatch=False),
            lambda s: s["games"]["cs2"].update(team="T"),
            lambda s: s["games"]["lol"].update(on=False),
            lambda s: s["games"]["dota"].update(connected=False),
            lambda s: s["games"]["rl"].update(receiving=False),
            lambda s: s["games"]["elite"].update(where="Colonia"),
            lambda s: s["games"]["racing"].update(problem="Port 5300 is busy"),
            lambda s: s["games"]["racing"].update(f1Port=20778),
            lambda s: s["games"]["racing"].update(seen="F1 24"),
            lambda s: s["games"]["wt"].update(inVehicle=False),
            lambda s: s["games"]["wt"].update(name="you"),
            lambda s: s["obs"].update(text="Live now"),
            lambda s: s["obs"].update(scenes=["Game"]),
            lambda s: s["obs"].update(hasPassword=False),
            lambda s: s["obs"].update(port=4456),
            lambda s: s["mqtt"].update(text="Not reachable"),
            lambda s: s["mqtt"].update(host="other"),
            lambda s: s["genreAi"].update(progress=0.6),
            lambda s: s["genreAi"].update(state="done"),
            lambda s: s["razer"].update(on=True),
            lambda s: s["settings"].update(x=2),
            lambda s: s.update(autoPaused=1_900_000_000),                   # "For an hour", pressed on this page
            lambda s: s.update(night={"on": True, "from": "23:00", "to": "07:00", "max": 30}),
            lambda s: s.update(quietHours={"on": False, "nightOn": True, "nightHours": ["23:00", "07:00"]}),
            lambda s: s.update(presence={"on": True, "lights": "room", "when": "sunset"}),
            lambda s: s.update(attention={"lights": "light:a", "groups": [], "glowLight": ""}),
            lambda s: s.update(updating={"canInstall": True}),
            lambda s: s.update(lockKeys={"which": ["caps"], "keyboards": [{"name": "Board"}]}),
            lambda s: s.update(sun={"sunrise": "06:30", "sunset": "17:10"}),
        ]
        sigs = self.sigs(*changes)
        for i, sig in enumerate(sigs[1:]):
            self.assertNotEqual(sigs[0], sig, f"change {i} did not redraw")


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class SuccessCheck(unittest.TestCase):
    def test_worked(self):
        r = run({"case": "callDone", "reply": {"ok": True, "result": None}})
        self.assertTrue(r["ok"])
        self.assertEqual(r["toasts"], [])
        self.assertTrue(run({"case": "callDone", "reply": {"ok": True}})["ok"])

    def test_failed_says_so_and_is_false(self):
        r = run({"case": "callDone", "reply": {"ok": False, "error": "nope"}})
        self.assertFalse(r["ok"])
        self.assertEqual(r["toasts"], [["nope", True]])
        self.assertFalse(run({"case": "callDone", "reply": None})["ok"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class ArrangeGuard(unittest.TestCase):
    def test_an_older_move_does_not_forget_a_newer_one(self):
        r = run({"case": "setStage"})
        self.assertEqual(r["afterFirst"], 0.5)      # (the second move is still waiting: its marker stays)
        self.assertIsNone(r["afterSecond"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class DialogFocusAndNesting(unittest.TestCase):
    def test_focus_goes_back_to_the_control_that_opened_it(self):
        self.assertEqual(run({"case": "modal"})["log"], ["focus:opener"])

    def test_focus_finds_the_same_control_in_a_redrawn_setup(self):
        # (Setup drew the page anew behind the window: the old button is gone, the same control is found again)
        log = run({"case": "modal", "redrawn": True, "inSettings": True, "found": True})["log"]
        self.assertEqual(log, ["focus:redrawn-opener"])

    def test_focus_never_goes_to_nothing_after_a_redraw(self):
        log = run({"case": "modal", "redrawn": True, "inSettings": True, "found": False})["log"]
        self.assertEqual(log, ["focus:h1"])                 # (the page's title takes it)
        log = run({"case": "modal", "redrawn": True, "inSettings": False})["log"]
        self.assertEqual(log, ["focus:h1"])

    def test_a_second_window_closes_the_first_properly(self):
        log = run({"case": "modal", "nested": True})["log"]
        self.assertEqual(log.count("closeA"), 1)
        self.assertEqual(log.count("closeB"), 1)
        self.assertLess(log.index("closeA"), log.index("title:B"))
        self.assertEqual(log[-1], "focus:opener")           # (what opened the first, not a button inside it)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class ColorsPageAccessibility(unittest.TestCase):
    def held(self, pressed, before, after):
        return run({"case": "holdFocus", "pressed": {"id": pressed[0], "cls": pressed[1]}, "before": before, "after": after})["log"]

    def test_add_a_color_keeps_the_focus_on_the_add_button(self):
        log = self.held(("add", "chip-add"), [("x0", "chip-x"), ("x1", "chip-x"), ("add", "chip-add")],
                        [("x0", "chip-x"), ("x1", "chip-x"), ("add2", "chip-add")])
        self.assertEqual(log, ["add2"])

    def test_removing_a_color_moves_to_the_next_remove_button(self):
        log = self.held(("x1", "chip-x"), [("x0", "chip-x"), ("x1", "chip-x"), ("x2", "chip-x"), ("add", "chip-add")],
                        [("n0", "chip-x"), ("n1", "chip-x"), ("add2", "chip-add")])
        self.assertEqual(log, ["n1"])
        log = self.held(("x2", "chip-x"), [("x0", "chip-x"), ("x1", "chip-x"), ("x2", "chip-x")], [("n0", "chip-x"), ("n1", "chip-x")])
        self.assertEqual(log, ["n1"])               # (the last one went: the new last one)

    def test_focus_is_never_left_on_nothing(self):
        log = self.held(("sw", "swatch"), [("sw", "swatch")], [])
        self.assertEqual(log, ["radio"])            # (the choice of colors above the row)

    def test_a_focus_outside_the_row_is_left_alone(self):
        r = run({"case": "holdFocus", "pressed": {"id": "elsewhere", "cls": "btn"}, "before": [("x0", "chip-x")], "after": []})
        self.assertEqual(r["log"], [])

    def test_sliders_say_their_unit(self):
        self.assertEqual(run({"case": "setSlider"})["attrs"]["aria-valuetext"], "60 percent")
        self.assertNotIn("aria-valuetext", run({"case": "setSlider", "own": True})["attrs"])    # (the Sync slider has its own words)

    def test_a_live_text_is_written_only_when_it_changes(self):
        self.assertEqual(run({"case": "setText", "texts": ["Now: Discord", "Now: Discord", "Now: Discord", "Now: Spotify"]})["writes"], 2)

    def test_static_names_and_state(self):
        index = (ROOT / "glowstage" / "ui" / "index.html").read_text(encoding="utf-8")
        for ident in ("fx-c1", "fx-c2", "show-colors-pick", "fx-mine-pick"):
            self.assertRegex(index, rf'<input type="color" id="{ident}"[^>]*aria-label="')
        self.assertIn("data-own-valuetext", index)
        app = (ROOT / "glowstage" / "ui" / "app.js").read_text(encoding="utf-8")
        for ident in ("fx-speed", "native-speed", "pulse-range"):
            self.assertIn(ident, app[app.index("rangeText(r)") - 120:app.index("rangeText(r)") + 20])
        self.assertIn('power.setAttribute("aria-label", `Turn ', app)
        stage = (ROOT / "glowstage" / "ui" / "stage.js").read_text(encoding="utf-8")
        self.assertIn("Plus and Minus", stage)


if __name__ == "__main__":
    unittest.main()
