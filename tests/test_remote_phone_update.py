"""The phone remote after 0.9.10: the weather and app looks, sound alerts on and off, "Find me",
the breathing lengths, and the page's script."""
import json
import re
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from glowstage import effects
from glowstage.breathe import LENGTHS, PATTERNS
from glowstage.config import Config
from glowstage.devices.base import Device
from glowstage.manager import DeviceManager
from glowstage.paths import UI_DIR
from glowstage.remote import LOOKS, Remote


class FakeLight(Device):
    def __init__(self, dev_id, group="room"):
        super().__init__(dev_id, f"Name {dev_id}")
        self.group = group
        self.online = True

    def apply(self, state):
        pass


class FakeAlerts:
    """Stands in for manager.soundalerts: no microphone, no listening thread."""

    def __init__(self):
        self.on, self.last, self.missing, self.error = False, None, False, ""
        self.configured = []

    def configure(self, raw):
        self.configured.append(raw)
        self.on = bool(raw["on"])

    def describe(self):
        return {"on": self.on, "last": self.last, "missing": self.missing, "error": self.error}


class FakeAttention:
    def __init__(self):
        self.calls, self.fail = [], ""

    def notify(self, color, ids=None, rounds=1, now=None):
        if self.fail:
            raise ValueError(self.fail)
        self.calls.append((color, ids, rounds))
        return 2


class PhoneCatchesUp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i, group in (("desk", "pc"), ("lamp", "room")):
            self.m._register(FakeLight(i, group))
        self.m.update(None, {"on": True, "mode": "color", "color": "#123456", "brightness": 60})
        self.alerts, self.attention = FakeAlerts(), FakeAttention()
        self.m.soundalerts, self.m.attention = self.alerts, self.attention
        self.r = Remote(self.m, self.config, host="127.0.0.1")
        self.r.set_on(True)
        self.base = self.r.url().split("/?")[0]
        self.key = self.r.settings["token"]

    def tearDown(self):
        self.r.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def get(self, path):
        with urllib.request.urlopen(f"{self.base}{path}?k={self.key}", timeout=5) as r:
            return json.loads(r.read())

    def post(self, body, key=None):
        req = urllib.request.Request(f"{self.base}/api/do?k={self.key if key is None else key}",
                                     data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())

    def refused(self, body, code=400):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.post(body)
        self.assertEqual(e.exception.code, code)
        return json.loads(e.exception.read())["error"]

    def link(self, path):
        try:
            with urllib.request.urlopen(f"{self.base}/do/{path}?k={self.key}", timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    # ---- looks ----------------------------------------------------------------------------

    def test_the_new_looks_are_offered_and_can_be_chosen(self):
        ids = [x["id"] for x in self.get("/api/state")["looks"]]
        self.assertEqual(ids, [i for i, _ in LOOKS])
        self.assertEqual(len(ids), len(set(ids)))
        for look in ("weather", "app_color"):
            with self.subTest(look=look):
                self.assertIn(look, ids)
                self.assertEqual(effects.EFFECTS[look].group, "animation")
                state = self.post({"do": "effect", "effect": look})["state"]
                self.assertEqual(state["current"]["effect"], look)
                self.assertEqual(self.m.states["lamp"].effect, look)
        self.assertEqual(self.link("effect/weather")[0], 200)

    def test_looks_that_follow_something_else_stay_off_the_phone(self):
        ids = {i for i, _ in LOOKS}
        self.assertFalse(ids & {"breathe", "typing", "pc_load", "spectrum", "screen_sound"})
        self.assertFalse({i for i in ids if effects.EFFECTS[i].group != "animation"})

    # ---- sound alerts ---------------------------------------------------------------------

    def test_sound_alerts_in_the_state(self):
        self.assertEqual(self.get("/api/state")["sound"], {"on": False, "last": "", "problem": "", "clap": False})
        self.alerts.on, self.alerts.last = True, {"label": "Doorbell", "at": "21:04"}
        self.assertEqual(self.get("/api/state")["sound"], {"on": True, "last": "Doorbell, 21:04", "problem": "", "clap": False})
        self.alerts.missing = True
        self.assertEqual(self.get("/api/state")["sound"]["problem"], "The microphone isn't there")
        self.alerts.on = False                       # (off: nothing to complain about)
        self.assertEqual(self.get("/api/state")["sound"]["problem"], "")

    def test_sound_alerts_on_and_off(self):
        state = self.post({"do": "soundalerts", "on": True})["state"]
        self.assertTrue(state["sound"]["on"])
        state = self.post({"do": "soundalerts", "on": False})["state"]
        self.assertFalse(state["sound"]["on"])
        self.assertEqual(self.alerts.configured, [{"on": True}, {"on": False}])      # (the switch only, nothing else)

    def test_sound_alerts_refuse_bad_values(self):
        for on in ("true", 1, 0, None, [], "on"):
            with self.subTest(on=on):
                self.assertEqual(self.refused({"do": "soundalerts", "on": on}), "on must be true or false")
        self.refused({"do": "soundalerts"})
        self.assertEqual(self.alerts.configured, [])

    def test_sound_alerts_link(self):
        self.assertEqual(self.link("soundalerts/on")[0], 200)
        self.assertTrue(self.alerts.on)
        self.assertEqual(self.link("soundalerts/off")[0], 200)
        self.assertFalse(self.alerts.on)
        self.assertEqual(self.link("soundalerts/maybe")[0], 404)
        self.assertEqual(len(self.alerts.configured), 2)

    # ---- find me --------------------------------------------------------------------------

    def test_find_me_pulses_every_light(self):
        before = {i: (st.on, st.mode, st.color) for i, st in self.m.states.items()}
        self.post({"do": "findme"})
        self.assertEqual(len(self.attention.calls), 1)
        color, ids, rounds = self.attention.calls[0]
        self.assertRegex(color, r"^#[0-9a-f]{6}$")
        self.assertIsNone(ids)
        self.assertGreaterEqual(rounds, 2)
        self.assertEqual({i: (st.on, st.mode, st.color) for i, st in self.m.states.items()}, before)

    def test_find_me_says_why_it_could_not(self):
        self.attention.fail = "No light can show it now: they're off or left alone"
        self.assertEqual(self.refused({"do": "findme"}), self.attention.fail)

    def test_the_flash_link_still_works(self):
        code, body = self.link("flash/00e05a/2")
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertEqual(self.attention.calls, [("#00e05a", None, 2)])

    # ---- breathing ------------------------------------------------------------------------

    def test_breathing_patterns_and_lengths_match_the_exercise(self):
        b = self.get("/api/state")["breathe"]
        self.assertEqual([p["id"] for p in b["patterns"]], list(PATTERNS))
        self.assertEqual(b["lengths"], list(LENGTHS))
        self.assertIn(b["minutes"], LENGTHS)

    def test_breathing_starts_with_the_length_asked_for(self):
        self.post({"do": "breathe", "action": "start", "pattern": "box", "minutes": 5})
        try:
            self.assertEqual((self.m.breathe.pattern, self.m.breathe.minutes), ("box", 5))
        finally:
            self.m.breathe.cancel()

    def test_breathing_refuses_a_length_that_is_not_offered(self):
        for minutes in (2, 0, -3, 11, "3", None, True, 3.5, [3]):
            with self.subTest(minutes=minutes):
                self.assertEqual(self.refused({"do": "breathe", "action": "start", "minutes": minutes}),
                                 "Choose 1, 3, 5 or 10 minutes")
        self.assertFalse(self.m.breathe.active)

    # ---- the key --------------------------------------------------------------------------

    def test_every_new_route_needs_the_key(self):
        for body in ({"do": "soundalerts", "on": True}, {"do": "findme"}, {"do": "effect", "effect": "weather"}):
            for key in ("", "wrong"):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    self.post(body, key)
                self.assertEqual(e.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(f"{self.base}/do/soundalerts/on?k=wrong", timeout=5)
        self.assertEqual(e.exception.code, 403)
        self.assertEqual((self.alerts.configured, self.attention.calls), ([], []))

    def test_state_stays_small(self):
        self.assertLess(len(json.dumps(self.get("/api/state"))), 6000)

    # ---- why did my lights change? ------------------------------------------------------------

    def test_the_state_carries_only_the_newest_change(self):
        self.post({"do": "brightness", "value": 30})
        self.post({"do": "color", "color": "#ff0000"})
        last = self.get("/api/state")["lastChange"]
        self.assertEqual(set(last), {"at", "what", "by"})
        self.assertEqual(last["by"], "Phone")
        self.assertEqual(last, self.m.last_change())
        self.assertNotIn("changes", self.get("/api/state"))             # (the list is asked for when it opens)

    def test_the_list_is_newest_first_and_says_who(self):
        self.post({"do": "brightness", "value": 30})
        self.post({"do": "color", "color": "#ff0000"})
        body = self.get("/api/changes")
        self.assertTrue(body["ok"])
        # (the same list, without the window's way back: the phone has its own Undo)
        self.assertEqual(body["changes"], [{k: v for k, v in c.items() if k != "step"} for c in self.m.change_log()])
        self.assertEqual(body["changes"][0], self.get("/api/state")["lastChange"])
        self.assertGreaterEqual(len(body["changes"]), 2)
        self.assertEqual({c["by"] for c in body["changes"][:2]}, {"Phone"})
        self.assertLessEqual(len(body["changes"]), 30)

    def test_nothing_changed_yet(self):
        self.m._changes.clear()
        self.assertIsNone(self.get("/api/state")["lastChange"])
        self.assertEqual(self.get("/api/changes")["changes"], [])

    def test_the_list_needs_the_key(self):
        for key in ("", "wrong"):
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(f"{self.base}/api/changes?k={key}", timeout=5)
            self.assertEqual(e.exception.code, 403)
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(f"{self.base}/api/changes", timeout=5)
        self.assertEqual(e.exception.code, 403)

    def test_the_list_takes_no_post_and_odd_asks_get_a_plain_400(self):
        req = urllib.request.Request(f"{self.base}/api/changes?k={self.key}", data=b"{}", headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(e.exception.code, 404)                          # (the list is read-only: a POST is not a route)
        for body in ({"do": "changes"}, {"do": "change_log"}, {"do": ["changes"]}):
            with self.subTest(body=body):
                self.assertEqual(self.refused(body), "Unknown action")

    # ---- undo, redo and pausing the automatic looks ----------------------------------------------

    def test_undo_and_redo_from_the_phone(self):
        self.post({"do": "color", "color": "#ff0000"})
        self.assertTrue(self.get("/api/state")["canUndo"])
        self.assertFalse(self.get("/api/state")["canRedo"])
        self.assertEqual(self.refused({"do": "redo"}), "There's nothing to redo")
        state = self.post({"do": "undo"})["state"]
        self.assertTrue(state["canRedo"])
        self.assertEqual(self.m.states["lamp"].color, "#123456")
        self.post({"do": "redo"})
        self.assertEqual(self.m.states["lamp"].color, "#ff0000")

    def test_pause_the_automatic_looks(self):
        for choice in ("hour", "tomorrow"):
            with self.subTest(choice=choice):
                self.m.automations.resume()
                state = self.post({"do": "pause", "for": choice})["state"]
                self.assertGreater(self.m.automations.paused_until(), 0)
                self.assertEqual([n["id"] for n in state["notes"]], ["paused"])
        self.m.automations.resume()
        for odd in ("week", "", None, 60, ["hour"], {"a": 1}, True):
            with self.subTest(odd=odd):
                self.assertEqual(self.refused({"do": "pause", "for": odd}), "Pause for an hour or until tomorrow")
        self.refused({"do": "pause"})
        self.assertEqual(self.m.automations.paused_until(), 0)

    def test_redo_and_pause_need_the_key(self):
        for body in ({"do": "redo"}, {"do": "pause", "for": "hour"}):
            for key in ("", "wrong"):
                with self.assertRaises(urllib.error.HTTPError) as e:
                    self.post(body, key)
                self.assertEqual(e.exception.code, 403)
        self.assertEqual(self.m.automations.paused_until(), 0)


class PhonePage(unittest.TestCase):
    def setUp(self):
        self.html = (UI_DIR / "phone.html").read_text(encoding="utf-8")

    def test_the_script_is_valid(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node isn't installed")
        script = re.search(r"<script>(.*)</script>", self.html, re.S).group(1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "phone.js"
            path.write_text(script, encoding="utf-8")
            done = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_the_new_controls_have_names(self):
        for ident in ("sound", "find"):
            self.assertIn(f'id="{ident}"', self.html)
        self.assertRegex(self.html, r'id="sound"[^>]*role="switch"[^>]*aria-labelledby="sound-name"')

    def test_the_change_line_and_list_have_names(self):
        for ident in ("last-change", "changes", "changes-list", "changes-close", "undo", "redo", "pause-hour", "pause-tomorrow"):
            self.assertIn(f'id="{ident}"', self.html)
        self.assertRegex(self.html, r'id="last-change"[^>]*aria-expanded="false"[^>]*aria-controls="changes"')
        self.assertRegex(self.html, r'id="changes-list" role="list"')
        self.assertIn('"/api/changes"', self.html)

    def test_the_change_line_reads_like_the_window(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node isn't installed")
        script = re.search(r"<script>(.*)</script>", self.html, re.S).group(1)
        line = re.search(r"const changeLine = [^\n]+", script).group(0)
        probe = "const clock = s => 'T' + s;\n" + line + "\nconsole.log(changeLine({what: 'Preset Cozy', by: 'Phone', at: 5}));"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "line.js"
            path.write_text(probe, encoding="utf-8")
            done = subprocess.run([node, str(path)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "Preset Cozy · Phone · T5"), done.stderr)

    def test_server_text_never_goes_through_innerhtml(self):
        for use in re.findall(r"innerHTML\s*=\s*([^;]+);", self.html):
            self.assertIn(use.strip(), ('""',), use)          # (only ever cleared, never filled)


if __name__ == "__main__":
    unittest.main()
