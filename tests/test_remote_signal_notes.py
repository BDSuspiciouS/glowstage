"""The lines at the top of the phone page that say what the PC's window says: rain on the way, the PC's internet
being down, lights dimmed for being idle (with a way back), the next schedule (with Skip and Undo skip) and a light
that keeps dropping off. Each shows only while it is true, in a fixed order, four at most; the actions go through the
phone's one authenticated path ("do": "note") and do what the window's buttons do.
No real device, network or clock: the clocks are stand-ins, the forecast is a fake, the lights are fakes, the
manager is only built and never started, and the server (where one is used) listens on 127.0.0.1 only."""

import datetime
import json
import shutil
import subprocess
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

from glowstage.config import Config
from glowstage.drops import DropLog
from glowstage.idledim import IdleDim, STEP_EVERY, STEPS
from glowstage.manager import DeviceManager
from glowstage.netwatch import DOWN_AFTER, NLM_IPV4_INTERNET, NetWatch
from glowstage.paths import UI_DIR
from glowstage.rainwatch import EVERY as EVERY_FORECAST, RainWatch
from glowstage.remote import NOTES_MAX, Remote
from glowstage.state import LightState
from tests import test_lock_keys as lk
from tests.test_idle_dim import FakeLight

RUNNER = Path(__file__).parent / "phone_mock_runner.js"
UP, DOWN = NLM_IPV4_INTERNET, 0x10
W0 = 1_800_000_000
BASE = W0 + 300                       # wall clock: 5 minutes into a quarter hour
MIN = 60.0
NOW = datetime.datetime(2026, 11, 30, 22, 0, 0)       # (a Monday evening)
EVERY = list(range(7))
PHONE = (UI_DIR / "phone.html").read_text(encoding="utf-8")


def entry(time="23:00", action="preset:Late night", **more):
    return {"time": time, "days": list(EVERY), "action": action, "enabled": True, **more}


class Rig(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.m.sun_times = lambda day: ("07:00", "17:30")
        self.fan, self.keys = FakeLight("fan"), FakeLight("keys")
        for d in (self.fan, self.keys):
            self.m._register(d)
        self.m.update(None, {"on": True, "mode": "color", "color": "#ffffff", "brightness": 100})
        # the idle dim, with the idle time and the clock in our hands
        self.t, self.idle_for = 1000.0, 0.0
        self.d = self.m.idledim = IdleDim(self.m, clock=lambda: self.t, idle=lambda: self.idle_for,
                                          call_check=lambda: False, screen=lambda: None)
        self.config["settings"].update({"idle_dim": 10, "idle_dim_lights": "pc", "idle_dim_level": 20})
        # the internet and the rain, on one Wi-Fi light each could show (never sent anywhere: the worker is a stand-in)
        self.now, self.wall, self.flags = 1000.0, float(BASE), UP
        self.lamp = lk.Keyboard("wled:1", "wled", 10)
        self.lamp.name = "Desk strip"
        self.m._register(self.lamp)
        self.m.workers[self.lamp.id] = SimpleNamespace(submit=lambda st, instant=False: None)
        self.m.states[self.lamp.id] = LightState.from_dict({"on": True, "mode": "color", "color": "#00ff00", "brightness": 60})
        self.steps, self.current = [0.0] * 8, 0.0
        self.nw = self.m.netwatch = NetWatch(self.m, connectivity=lambda: self.flags, clock=lambda: self.now, threaded=False)
        self.rw = self.m.rainwatch = RainWatch(self.m, fetch=self.forecast, place=lambda: (52.37, 4.89),
                                               clock=lambda: self.now, wall=lambda: self.wall, threaded=False)
        # the drops, on a fixed clock at midday
        self.drop_time = time.mktime((2026, 11, 30, 12, 0, 0, 0, 0, -1))
        self.m.drops = DropLog(lambda: self.drop_time)
        self.r = Remote(self.m, self.config, host="127.0.0.1")
        self.r._now = lambda: NOW

    def tearDown(self):
        self.r.stop()
        self.rw.stop()
        self.nw.stop()
        self.m.locks.stop()
        self.m._stop.set()
        with self.config.lock:
            self.config.closed = True
        self.tmp.cleanup()

    # ---- making things true ------------------------------------------------------------------

    def forecast(self, url):
        w0 = int(self.wall // 900 * 900)
        return {"utc_offset_seconds": 3600, "current": {"time": w0, "interval": 900, "precipitation": self.current},
                "minutely_15": {"time": [w0 + 900 * k for k in range(8)], "precipitation": list(self.steps)}}

    def rain_in_ten_minutes(self):
        self.config["settings"].update(rain_watch=True, rain_watch_light=self.lamp.id)
        self.steps = [0, 0, 0.5, 0, 0, 0, 0, 0]
        self.rw.poll()

    def internet_down(self, seconds=2 * 60):
        self.config["settings"].update(net_watch=True, net_watch_light=self.lamp.id)
        self.nw.poll()
        self.flags = DOWN
        self.nw.poll()
        for _ in range(int(seconds // 5)):
            self.now += 5
            self.nw.poll()

    def dim(self):
        self.idle_for = 10 * MIN
        self.d.tick()
        for _ in range(STEPS):
            self.t += STEP_EVERY
            self.d.tick()

    def drop(self, times=7, dev_id="wled:1"):
        for _ in range(times):
            self.m.drops.record(dev_id)
            self.drop_time += 60

    def schedules(self, *items):
        self.config.data["schedules"] = list(items)

    def notes(self):
        return self.r.state()["notes"]

    def ids(self):
        return [n["id"] for n in self.notes()]

    def texts(self):
        return [n["text"] for n in self.notes()]

    def act(self, **req):
        self.r.act({"do": "note", **req})

    def drawn(self, index=0):
        """What the phone sends back for the schedule note: its place and entry, after a trip through JSON."""
        n = next(n for n in self.notes() if "entry" in n)
        return json.loads(json.dumps({"index": n["index"], "entry": n["entry"]}))


class Quiet(Rig):
    def test_nothing_to_say_when_nothing_is_going_on(self):
        self.assertEqual(self.notes(), [])


class Rain(Rig):
    def test_rain_on_the_way_has_its_time_and_no_button(self):
        self.rain_in_ten_minutes()
        note = self.notes()[0]
        self.assertEqual((note["id"], note["action"]), ("rain", ""))
        self.assertRegex(note["text"], r"^Rain expected around \d\d:\d\d$")
        self.assertEqual(note["text"], self.rw.describe()["text"])

    def test_raining_now(self):
        self.config["settings"].update(rain_watch=True, rain_watch_light=self.lamp.id)
        self.current = 0.5
        self.rw.poll()
        self.assertEqual(self.notes(), [{"id": "rain", "text": "Raining now", "action": ""}])

    def test_it_goes_when_the_rain_is_over_or_it_is_switched_off(self):
        self.rain_in_ten_minutes()
        self.assertEqual(self.ids(), ["rain"])
        self.steps = [0.0] * 8
        self.now += 5 * 60 * 6          # (past the next question: the forecast is dry now)
        self.wall += 5 * 60 * 6
        self.rw.poll()
        self.assertEqual(self.ids(), [])
        self.rain_in_ten_minutes()
        self.config["settings"]["rain_watch"] = False
        self.assertEqual(self.ids(), [])

    def test_a_dry_forecast_says_nothing(self):
        self.config["settings"].update(rain_watch=True, rain_watch_light=self.lamp.id)
        self.rw.poll()
        self.assertEqual(self.rw.describe()["state"], "dry")
        self.assertEqual(self.ids(), [])


class Internet(Rig):
    def test_down_for_a_while_has_no_button(self):
        self.internet_down(2 * 60)
        self.assertEqual(self.notes(), [{"id": "internet", "text": "The PC's internet is down (2 minutes)", "action": ""}])

    def test_a_blip_is_not_a_note(self):
        self.internet_down(DOWN_AFTER - 10)
        self.assertEqual(self.ids(), [])

    def test_it_goes_when_the_internet_is_back(self):
        self.internet_down()
        self.flags = UP
        self.nw.poll()
        self.assertEqual(self.ids(), [])

    def test_the_time_goes_on(self):
        self.internet_down(2 * 60)
        self.now += 3 * 60
        self.assertEqual(self.texts(), ["The PC's internet is down (5 minutes)"])


class IdleDimNote(Rig):
    def test_it_appears_while_dimmed_and_ends_with_the_dim(self):
        self.assertEqual(self.ids(), [])
        self.dim()
        self.assertEqual(self.notes(), [{"id": "idledim", "action": "Bring them back",
                                         "text": "The PC's lights are dimmed: nobody at the keys for 10 minutes"}])
        self.idle_for = 0.0                     # (a key press)
        self.d.tick()
        self.assertEqual(self.ids(), [])

    def test_the_text_follows_the_setting(self):
        self.config["settings"]["idle_dim"] = 30
        self.idle_for = 30 * MIN
        self.d.tick()
        self.assertIn("for 30 minutes", self.texts()[0])

    def test_bring_them_back_does_what_a_key_press_does(self):
        self.dim()
        dimmed = {d.id: d.cap for d in (self.fan, self.keys)}
        self.assertTrue(all(c is not None for c in dimmed.values()))
        self.act(id="idledim")
        self.assertFalse(self.d.active)
        self.assertEqual({d.id: d.cap for d in (self.fan, self.keys)}, {"fan": None, "keys": None})
        self.assertEqual(self.ids(), [])
        self.assertEqual(self.m.change_log()[0]["what"], "Back at their own brightness")      # (told like the key press tells it)

    def test_the_dim_starts_again_only_after_a_new_idle_stretch(self):
        self.dim()
        self.act(id="idledim")
        for _ in range(5):                       # (still idle: the same stretch)
            self.t += 10
            self.d.tick()
        self.assertFalse(self.d.active)
        self.idle_for = 0.0                      # (a key press, then idle again)
        self.d.tick()
        self.idle_for = 10 * MIN
        self.d.tick()
        self.assertTrue(self.d.active)
        self.assertEqual(self.ids(), ["idledim"])

    def test_nothing_to_bring_back_is_refused(self):
        with self.assertRaises(ValueError):
            self.act(id="idledim")


class NextSchedule(Rig):
    def test_within_two_hours_with_skip(self):
        self.schedules(entry())
        note = self.notes()[0]
        self.assertEqual((note["id"], note["text"], note["action"]), ("skip", "Late night at 23:00", "Skip the next one"))
        self.assertEqual(note["index"], 0)
        self.assertEqual(note["entry"]["time"], "23:00")

    def test_further_away_than_two_hours_says_nothing(self):
        self.schedules(entry(time="00:30"))          # (2.5 hours after 22:00)
        self.assertEqual(self.ids(), [])
        self.schedules(entry(time="00:30", action="off"), entry(time="23:30", action="off"))      # (the nearer one counts)
        self.assertEqual(self.texts(), ["All off at 23:30"])

    def test_the_edge_of_two_hours_is_in(self):
        self.schedules(entry(time="00:00"))
        self.assertEqual(self.texts(), ["Late night at 00:00 tomorrow"])

    def test_a_switched_off_entry_is_not_a_note(self):
        self.schedules(entry(enabled=False))
        self.assertEqual(self.ids(), [])

    def test_skip_does_what_the_window_does(self):
        self.schedules(entry())
        self.act(id="skip", **self.drawn())
        self.assertEqual(self.config.data["schedules"][0]["skip"], "2026-11-30")
        self.assertEqual(self.notes()[0]["id"], "unskip")
        self.assertEqual(self.texts(), ["Skipping Late night at 23:00"])
        self.assertEqual(self.notes()[0]["action"], "Undo skip")

    def test_undo_skip_brings_it_back(self):
        self.schedules(entry())
        self.act(id="skip", **self.drawn())
        self.act(id="unskip", **self.drawn())
        self.assertNotIn("skip", self.config.data["schedules"][0])
        self.assertEqual(self.ids(), ["skip"])

    def test_the_skipped_one_shows_before_a_later_one(self):
        self.schedules(entry(), entry(time="23:30", action="off"))
        self.act(id="skip", **self.drawn())
        self.assertEqual(self.texts(), ["Skipping Late night at 23:00"])

    def test_the_same_entry_after_the_list_changed_is_found_again(self):
        self.schedules(entry(time="08:00", action="off"), entry())
        asked = self.drawn()
        self.assertEqual(asked["index"], 1)
        self.schedules(entry(time="09:00", action="off"), entry(time="08:00", action="off"), entry())     # (the entry moved to place 2)
        self.act(id="skip", **asked)
        self.assertEqual([s.get("skip") for s in self.config.data["schedules"]], [None, None, "2026-11-30"])

    def test_a_list_that_changed_is_refused_and_nothing_is_skipped(self):
        self.schedules(entry())
        asked = self.drawn()
        self.schedules(entry(time="23:10"))
        with self.assertRaises(ValueError) as why:
            self.act(id="skip", **asked)
        self.assertIn("Look at the list again", str(why.exception))
        self.assertNotIn("skip", self.config.data["schedules"][0])

    def test_a_list_with_two_alike_after_a_change_is_refused(self):
        self.schedules(entry())
        asked = self.drawn()
        self.schedules(entry(), entry())
        with self.assertRaises(ValueError):
            self.act(id="skip", index=7, entry=asked["entry"])
        self.assertTrue(all("skip" not in s for s in self.config.data["schedules"]))

    def test_nonsense_is_refused_without_an_error_page(self):
        self.schedules(entry())
        for bad in ({}, {"index": 0}, {"index": 0, "entry": "x"}, {"index": 0, "entry": []}, {"index": "a", "entry": {"time": []}},
                    {"index": True, "entry": {"time": "5", "days": 3}}):
            for which in ("skip", "unskip"):
                with self.subTest(bad=bad, which=which), self.assertRaises(ValueError):
                    self.act(id=which, **bad)
        self.assertNotIn("skip", self.config.data["schedules"][0])

    def test_a_one_time_entry_has_no_button(self):
        self.schedules(entry(date="2026-11-30"))
        note = self.notes()[0]
        self.assertEqual((note["id"], note["action"]), ("next", ""))
        self.assertNotIn("entry", note)

    def test_a_wake_up_that_has_begun_has_no_button(self):
        self.schedules(entry(time="22:30", action="wake:45"))        # (starts at 21:45: under way at 22:00)
        note = self.notes()[0]
        self.assertEqual(note["action"], "")

    def test_nothing_without_a_name_for_what_it_does(self):
        self.schedules(entry(action="unknown"))
        self.assertEqual(self.ids(), [])

    def test_a_damaged_list_does_not_break_the_state(self):
        self.config.data["schedules"] = [None, 5, "x", entry()]
        self.assertEqual(self.ids(), ["skip"])
        self.assertEqual(self.notes()[0]["index"], 3)


class Drops(Rig):
    def test_a_light_that_keeps_dropping_off(self):
        self.drop(7)
        self.assertEqual(self.notes(), [{"id": "drops", "action": "",
                                         "text": "Desk strip keeps dropping off (7 times today). Advice in Glowstage on the PC"}])

    def test_not_for_one_or_two_drops(self):
        self.drop(2)
        self.assertEqual(self.ids(), [])

    def test_older_drops_say_the_last_day(self):
        self.drop(3)
        self.drop_time += 13 * 3600           # (after midnight, still inside 24 hours)
        self.assertEqual(self.texts(), ["Desk strip keeps dropping off (3 times in the last day). Advice in Glowstage on the PC"])

    def test_it_goes_when_the_count_falls_or_the_light_is_forgotten(self):
        self.drop(4)
        self.assertEqual(self.ids(), ["drops"])
        self.drop_time += 25 * 3600
        self.assertEqual(self.ids(), [])
        self.drop(4)
        self.m.drops.forget("wled:1")
        self.assertEqual(self.ids(), [])

    def test_the_worst_light_is_named(self):
        self.drop(3, "fan")
        self.drop(5, "wled:1")
        self.assertIn("Desk strip", self.texts()[0])
        self.assertEqual(self.ids().count("drops"), 1)


class OrderAndCap(Rig):
    def everything(self):
        self.schedules(entry())
        self.dim()
        self.drop(5)
        self.internet_down()
        self.rain_in_ten_minutes()

    def test_what_needs_you_comes_first_and_four_is_the_most(self):
        self.m.automations.pause(60)
        self.everything()
        got = self.ids()
        self.assertEqual(got, ["paused", "idledim", "skip", "drops"])
        self.assertEqual(len(got), NOTES_MAX)

    def test_without_the_pause_the_read_only_ones_follow_in_order(self):
        self.everything()
        self.assertEqual(self.ids(), ["idledim", "skip", "drops", "internet"])

    def test_the_read_only_ones_in_their_order(self):
        self.drop(5)
        self.internet_down()
        self.rain_in_ten_minutes()
        self.assertEqual(self.ids(), ["drops", "internet", "rain"])

    def test_the_lines_that_were_there_before_keep_their_place(self):
        self.dim()
        self.m.automations.active = "live"
        self.rain_in_ten_minutes()
        self.assertEqual(self.ids(), ["idledim", "live", "rain"])

    def test_every_one_goes_when_it_is_over(self):
        self.everything()
        self.idle_for = 0.0
        self.d.tick()
        self.schedules()
        self.m.drops.forget("wled:1")
        self.flags = UP
        self.nw.poll()
        self.steps = [0.0] * 8
        self.now += EVERY_FORECAST + 5
        self.wall += EVERY_FORECAST + 5
        self.rw.poll()
        self.assertEqual(self.ids(), [])


class OverTheKey(Rig):
    """The actions are the phone's one door: /api/do with the key. No key, no change."""

    def setUp(self):
        super().setUp()
        self.r.set_on(True)
        self.base, self.key = self.r.url().split("/?")[0], self.r.settings["token"]

    def post(self, body, key):
        url = f"{self.base}/api/do" + (f"?k={key}" if key is not None else "")
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, None

    def test_the_key_is_required(self):
        self.dim()
        self.schedules(entry())
        for body in ({"do": "note", "id": "idledim"}, {"do": "note", "id": "skip", **self.drawn()}):
            for key in (None, "", "wrong"):
                with self.subTest(body=body["id"], key=key):
                    self.assertEqual(self.post(body, key)[0], 403)
        self.assertTrue(self.d.active)
        self.assertNotIn("skip", self.config.data["schedules"][0])

    def test_with_the_key_the_state_in_the_answer_has_the_notes(self):
        self.dim()
        self.schedules(entry())
        code, body = self.post({"do": "note", "id": "idledim"}, self.key)
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertFalse(self.d.active)
        self.assertEqual([n["id"] for n in body["state"]["notes"]], ["skip"])
        code, body = self.post({"do": "note", "id": "skip", **self.drawn()}, self.key)
        self.assertEqual((code, [n["id"] for n in body["state"]["notes"]]), (200, ["unskip"]))

    def test_a_refused_one_is_a_plain_answer(self):
        self.schedules(entry())
        asked = self.drawn()
        self.schedules(entry(time="23:20"))
        code, body = self.post({"do": "note", "id": "skip", **asked}, self.key)
        self.assertEqual(code, 400)
        self.assertNotIn("skip", self.config.data["schedules"][0])

    def test_the_state_without_the_key_has_no_notes(self):
        self.dim()
        try:
            urllib.request.urlopen(f"{self.base}/api/state", timeout=5)
            self.fail("answered without the key")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 403)

    def test_the_entry_of_a_schedule_note_fits_the_request_limit(self):
        self.config.data["presets"] = [{"name": "x" * 40}]      # (a time for a preset that is gone has no note)
        self.schedules(entry(action="preset:" + "x" * 40, lights="group:" + "y" * 40, then="z" * 40))
        body = json.dumps({"do": "note", "id": "skip", **self.drawn()})
        self.assertLess(len(body), 4096)


class ThePage(unittest.TestCase):
    def test_the_page_sends_a_schedule_note_s_entry_back(self):
        block = PHONE[PHONE.index("function renderNotes"):PHONE.index("function renderNotes") + 1200]
        self.assertIn('do: "note", id: n.id, index: n.index, entry: n.entry', block)
        self.assertIn("n.text", block)
        self.assertIn("n.action", block)
        self.assertIn('"note"', PHONE[PHONE.index("const ONCE"):PHONE.index("const ONCE") + 300])

    def test_the_text_goes_in_as_text_never_as_markup(self):
        block = PHONE[PHONE.index("function renderNotes"):PHONE.index("function renderNotes") + 1200]
        self.assertIn("t.textContent = n.text", block)
        self.assertNotIn("innerHTML", block)

    def test_the_preview_lists_the_flags(self):
        text = (UI_DIR / "phone-mock.js").read_text(encoding="utf-8")
        for flag in ("idledim", "next", "drops", "internet", "rain"):
            self.assertIn(flag, text)


@unittest.skipUnless(shutil.which("node"), "needs Node on the PC")
class ThePreview(unittest.TestCase):
    def run_it(self, search):
        out = subprocess.run(["node", str(RUNNER), str(UI_DIR / "phone-mock.js"), search], capture_output=True, text=True,
                             encoding="utf-8", timeout=60)
        return json.loads(out.stdout)["first"]["notes"]

    def test_the_flags_show_the_notes_in_the_same_words(self):
        notes = self.run_it("?mock&rain&idledim&next")
        self.assertEqual([n["id"] for n in notes], ["idledim", "skip", "rain"])
        self.assertEqual([n["text"] for n in notes], ["The PC's lights are dimmed: nobody at the keys for 10 minutes",
                                                      "Late night at 23:00", "Rain expected around 17:45"])
        self.assertEqual([n["action"] for n in notes], ["Bring them back", "Skip the next one", ""])

    def test_no_flag_no_notes_and_four_at_most(self):
        self.assertEqual(self.run_it("?mock"), [])
        self.assertEqual(len(self.run_it("?mock&paused&night&rain&idledim&next&drops&internet")), 4)
        self.assertEqual([n["id"] for n in self.run_it("?mock&drops&internet")], ["drops", "internet"])
