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


if __name__ == "__main__":
    unittest.main()
