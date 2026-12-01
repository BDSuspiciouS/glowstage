"""Glowstage's timers in Home Assistant (mqtt.py): the countdown, the focus timer and the sleep timer as sensors, switches,
numbers and buttons, against the fake broker. The countdown runs on a fake clock, the other two are only asked for their
end, so nothing here depends on the time of day. Nothing is pulsed and no light, broker or service is real."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage import mqtt
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.mqtt import HomeAssistant, stamp
from tests.test_mqtt import BASE, PC, Broker, wait_for
from tests.test_remote_lights import FakeLight

NODE = mqtt.short(PC)
START = 1_700_000_000.0             # 2023-11-14 22:13:20 UTC: where the fake wall clock begins

SENSORS = {"countdown_end": ("sensor", "Countdown ends at", "timestamp"),
           "countdown_ringing": ("binary_sensor", "Countdown ringing", None),
           "focus_phase": ("sensor", "Focus timer", "enum"),
           "focus_end": ("sensor", "Focus phase ends at", "timestamp"),
           "sleep_end": ("sensor", "Lights off at", "timestamp")}
CONTROLS = {"focus": ("switch", "Focus timer"),
            "countdown_start": ("number", "Start a countdown (minutes)"),
            "countdown_done": ("button", "Countdown done"),
            "sleep_start": ("number", "Start the sleep timer (minutes)"),
            "sleep_cancel": ("button", "Cancel the sleep timer")}


class Clock:
    """The countdown's two clocks: monotonic and wall, moved together. The wall clock is read with a tiny
    different error each time, the way two real clocks read one after the other are."""

    def __init__(self):
        self.t, self.w, self.reads = 1000.0, START, 0

    def mono(self):
        return self.t

    def wall(self):
        self.reads += 1
        return self.w + 0.0004 * (self.reads % 5)

    def advance(self, seconds):
        self.t += seconds
        self.w += seconds


class Timers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i, group in (("desk", "pc"), ("lamp", "room")):
            self.m._register(FakeLight(i, group))
        self.m.update(None, {"on": True, "brightness": 60})
        self.clock = Clock()
        self.m.countdown._clock, self.m.countdown._wall = self.clock.mono, self.clock.wall
        self.m.countdown._pulse = lambda why="": None       # (a pulse would run the lights: not what is tested here)
        self.patches = [mock.patch("glowstage.mqtt.protect", lambda t: "enc:" + t),
                        mock.patch("glowstage.mqtt.unprotect", lambda b: b[4:] if b.startswith("enc:") else None)]
        for part in ("netwatch", "rainwatch", "busy", "micmute"):
            self.patches.append(mock.patch.object(getattr(self.m, part), "sync", lambda: None))
        for p in self.patches:
            p.start()
        self.broker = Broker()
        self.ha = HomeAssistant(self.m, self.config, retry=0.05, gap=0.02, coalesce=0.02, pc=PC)
        self.ha.start()

    def tearDown(self):
        self.ha.stop()
        self.broker.close()
        for part in (self.m.countdown, self.m.focus, self.m.sleep):
            part.stop()
        for p in self.patches:
            p.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    # ---- helpers ------------------------------------------------------------------------------

    def up(self):
        self.ha.set_options(True, "127.0.0.1", self.broker.port, "", False, "")
        self.assertTrue(wait_for(lambda: self.ha.describe()["status"] == "connected"))
        self.assertTrue(wait_for(lambda: self.cfg("sensor", "sleep_end") is not None and self.tstate("sleep_end") is not None
                                 and self.cstate("focus") is not None))

    def cfg(self, domain, key):
        kind = "control" if key in CONTROLS else "timer"
        raw = self.broker.retained.get(f"homeassistant/{domain}/glowstage_{NODE}_{kind}_{key}/config")
        return json.loads(raw) if raw else None

    def tstate(self, key):
        raw = self.broker.retained.get(f"{BASE}/timer/{key}/state")
        return raw.decode() if raw else None

    def cstate(self, key):
        raw = self.broker.retained.get(f"{BASE}/control/{key}/state")
        return raw.decode() if raw else None

    def send(self, key, payload, retain=False):
        self.broker.inject(f"{BASE}/control/{key}/set", payload, retain=retain)

    def quiet(self):
        time.sleep(0.3)         # (a command that does nothing shows as nothing: give it time to be wrong)

    def timer_configs(self):
        return sorted(t for t in self.broker.retained if t.endswith("/config") and ("_timer_" in t or any(
            f"_control_{k}/" in t for k in CONTROLS)))

    def stop_thread(self, part):
        """Let a timer's own thread end (it looks at the real clock), so the test moves the timer with its own times."""
        self.assertTrue(wait_for(lambda: part._thread is not None and part._thread.is_alive()))     # (start() makes it just after it says "running")
        part.stop()
        part._thread.join(3)

    def ring(self, minutes=1):
        self.m.countdown.start(minutes)
        self.clock.advance(minutes * 60 + 1)
        self.m.countdown.tick()

    # ---- discovery ----------------------------------------------------------------------------

    def test_every_timer_entity_is_announced_on_the_glowstage_device_with_its_own_topics(self):
        self.up()
        light = json.loads(self.broker.retained[f"homeassistant/light/glowstage_{NODE}_desk/config"])
        for key, (domain, name, device_class) in SENSORS.items():
            c = self.cfg(domain, key)
            self.assertIsNotNone(c, key)
            self.assertEqual(c["name"], name)
            self.assertEqual(c.get("device_class"), device_class)
            self.assertEqual(c["unique_id"], f"glowstage_{NODE}_timer_{key}")
            self.assertEqual(c["state_topic"], f"{BASE}/timer/{key}/state")
            self.assertNotIn("command_topic", c)
            self.assertEqual(c["device"], light["device"])
            self.assertEqual(c["availability_topic"], BASE + "/status")
        self.assertEqual(self.cfg("binary_sensor", "countdown_ringing")["payload_on"], "ON")
        self.assertEqual(self.cfg("sensor", "focus_phase")["options"], ["work", "break", "idle"])
        for key, (domain, name) in CONTROLS.items():
            c = self.cfg(domain, key)
            self.assertIsNotNone(c, key)
            self.assertEqual(c["name"], name)
            self.assertEqual(c["unique_id"], f"glowstage_{NODE}_control_{key}")
            self.assertEqual(c["command_topic"], f"{BASE}/control/{key}/set")
            self.assertEqual(c["device"], light["device"])
            self.assertEqual(c["availability_topic"], BASE + "/status")

    def test_the_switch_the_numbers_and_the_buttons_say_what_they_send(self):
        self.up()
        switch = self.cfg("switch", "focus")
        self.assertEqual((switch["payload_on"], switch["payload_off"], switch["state_on"], switch["state_off"]),
                         ("ON", "OFF", "ON", "OFF"))
        self.assertEqual(switch["state_topic"], f"{BASE}/control/focus/state")
        self.assertFalse(switch["optimistic"])
        for key, high in (("countdown_start", 180), ("sleep_start", 240)):
            number = self.cfg("number", key)
            self.assertEqual((number["min"], number["max"], number["step"], number["mode"]), (1, high, 1, "box"))
            self.assertEqual(number["unit_of_measurement"], "min")
            self.assertNotIn("state_topic", number)         # (starting something has no value to show back)
        for key in ("countdown_done", "sleep_cancel"):
            button = self.cfg("button", key)
            self.assertEqual(button["payload_press"], "PRESS")
            self.assertNotIn("state_topic", button)

    def test_all_ids_and_topics_are_different_and_the_old_entities_are_still_there(self):
        self.up()
        configs = [json.loads(self.broker.retained[t]) for t in self.timer_configs()]
        self.assertEqual(len(configs), 10)
        self.assertEqual(len({c["unique_id"] for c in configs}), 10)
        self.assertEqual(len({c["object_id"] for c in configs}), 10)
        self.assertEqual(len({c["state_topic"] for c in configs if "state_topic" in c}), 6)
        for key in mqtt.TIMERS:
            self.assertEqual(mqtt.safe_id(key), key)
        for key in ("preset", "show", "busy", "all_off", "all_on"):
            domain = mqtt.CONTROL_DOMAIN[key]
            self.assertIn(f"homeassistant/{domain}/glowstage_{NODE}_control_{key}/config", self.broker.retained, key)

    def test_a_light_cannot_take_the_id_of_a_new_control(self):
        for key in mqtt.CONTROLS:
            self.assertNotEqual(mqtt.safe_id("control_" + key), "control_" + key)

    def test_nothing_is_running_at_the_start(self):
        self.up()
        self.assertTrue(wait_for(lambda: self.tstate("focus_phase") == "idle"))
        self.assertEqual({k: self.tstate(k) for k in ("countdown_end", "focus_end", "sleep_end")},
                         {"countdown_end": "None", "focus_end": "None", "sleep_end": "None"})
        self.assertEqual((self.tstate("countdown_ringing"), self.cstate("focus")), ("OFF", "OFF"))

    # ---- the countdown ------------------------------------------------------------------------

    def test_the_countdown_end_follows_starting_and_stopping(self):
        self.up()
        number = self.m.countdown.start(10)
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START + 600)))
        self.m.countdown.start(5)                       # (the soonest one is the one that is told)
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START + 300)))
        self.m.countdown.cancel(number + 1)
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START + 600)))
        self.m.countdown.cancel()
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == "None"))
        self.assertEqual(self.tstate("countdown_ringing"), "OFF")

    def test_a_countdown_that_rings_turns_ringing_on_and_done_turns_it_off(self):
        self.up()
        self.m.countdown.start(30)
        self.ring(1)
        self.assertTrue(wait_for(lambda: self.tstate("countdown_ringing") == "ON"))
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START + 1800)))     # (the one that still runs)
        self.send("countdown_done", "PRESS")
        self.assertTrue(wait_for(lambda: self.tstate("countdown_ringing") == "OFF"))
        self.assertEqual(self.m.countdown.describe()["count"], 1)          # (the running one is not touched)
        self.assertEqual(self.tstate("countdown_end"), stamp(START + 1800))

    def test_done_with_nothing_ringing_does_nothing(self):
        self.up()
        self.m.countdown.start(10)
        self.send("countdown_done", "PRESS")
        self.quiet()
        self.assertEqual(self.m.countdown.describe()["count"], 1)

    def test_a_countdown_that_rang_for_ten_minutes_is_over_and_the_sensors_know(self):
        self.up()
        self.ring(1)
        self.assertTrue(wait_for(lambda: self.tstate("countdown_ringing") == "ON"))
        self.assertEqual(self.tstate("countdown_end"), "None")             # (a ringing one has no end any more)
        self.clock.advance(601)
        self.m.countdown.tick()
        self.assertTrue(wait_for(lambda: self.tstate("countdown_ringing") == "OFF"))

    def test_the_number_starts_a_countdown_with_that_many_minutes(self):
        self.up()
        self.send("countdown_start", "12")
        self.assertTrue(wait_for(lambda: self.m.countdown.describe() is not None))
        self.assertEqual(self.m.countdown.describe()["items"][0]["minutes"], 12)
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START + 720)))
        self.send("countdown_start", "7.0")             # (what some versions of Home Assistant send for a whole number)
        self.assertTrue(wait_for(lambda: self.m.countdown.describe()["count"] == 2))
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START + 420)))
        for edge in ("1", "180"):
            self.m.countdown.cancel()
            self.send("countdown_start", edge)
            self.assertTrue(wait_for(lambda: self.m.countdown.describe() is not None
                                     and self.m.countdown.describe()["items"][0]["minutes"] == int(edge)))

    def test_bad_countdown_numbers_start_nothing(self):
        self.up()
        for bad in ("0", "181", "-5", "+5", "1e1", " 12", "12 ", "12\n", "abc", "", "1.5", "12.00", "12.0.0", "99999", "0x10",
                    "٣", "ON", "PRESS", "12,3", b"\xff\xfe", "9" * 400, "{}", "null"):
            self.send("countdown_start", bad)
        self.quiet()
        self.assertIsNone(self.m.countdown.describe())
        self.assertEqual(self.ha.describe()["status"], "connected")

    def test_a_fourth_countdown_is_refused_and_the_log_says_why(self):
        self.up()
        for _ in range(3):
            self.m.countdown.start(10)
        with self.assertLogs("glowstage.mqtt", "INFO") as logged:
            self.send("countdown_start", "5")
            self.assertTrue(wait_for(lambda: any("not started" in line for line in logged.output)))
        self.assertEqual(self.m.countdown.describe()["count"], 3)

    def test_the_pc_sleeping_is_the_same_end_on_the_wall_clock_and_sends_nothing_new(self):
        self.up()
        self.m.countdown.start(60)
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START + 3600)))
        self.quiet()
        topic = f"{BASE}/timer/countdown_end/state"
        before = len(self.broker.sent(topic))
        # (the PC slept for ten minutes: the wall clock moved on, monotonic didn't. The countdown comes forward by
        # that, and the moment it ends, on the wall clock, is the one that was told.)
        self.clock.w += 600
        self.m.countdown.tick()
        self.m._changed()
        self.quiet()
        self.assertEqual(len(self.broker.sent(topic)), before)
        self.assertEqual(self.tstate("countdown_end"), stamp(START + 3600))

    def test_a_countdown_end_that_really_moves_is_sent_again(self):
        self.up()
        self.m.countdown.start(60)
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START + 3600)))
        self.clock.w -= 3600                            # (the PC's clock was set back an hour: the end is an hour earlier on it)
        self.m._changed()
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START)))

    # ---- the focus timer ----------------------------------------------------------------------

    def test_the_focus_switch_starts_and_stops_the_timer_and_the_sensors_follow(self):
        self.up()
        self.send("focus", "ON")
        self.assertTrue(wait_for(lambda: self.m.focus.active))
        self.stop_thread(self.m.focus)
        self.assertTrue(wait_for(lambda: self.cstate("focus") == "ON" and self.tstate("focus_phase") == "work"))
        self.assertEqual(self.tstate("focus_end"), stamp(self.m.focus.at))
        self.send("focus", "OFF")
        self.assertTrue(wait_for(lambda: not self.m.focus.active))
        self.assertTrue(wait_for(lambda: self.cstate("focus") == "OFF" and self.tstate("focus_phase") == "idle"))
        self.assertEqual(self.tstate("focus_end"), "None")

    def test_a_timer_started_anywhere_else_shows_and_the_phases_follow(self):
        self.up()
        t0 = time.time()        # (the timer's own thread looks at the real clock: it must find a phase that has just begun)
        self.m.focus.start(25, 5, 2, "", now=t0)
        self.stop_thread(self.m.focus)
        self.assertTrue(wait_for(lambda: self.cstate("focus") == "ON" and self.tstate("focus_phase") == "work"))
        self.assertEqual(self.tstate("focus_end"), stamp(t0 + 1500))
        self.m.focus.tick(t0 + 1501)                     # (the work is over: the break begins)
        self.assertTrue(wait_for(lambda: self.tstate("focus_phase") == "break"))
        self.assertEqual(self.tstate("focus_end"), stamp(t0 + 1501 + 300))
        self.m.focus.skip(t0 + 1600)                     # (back to work for the last round)
        self.assertTrue(wait_for(lambda: self.tstate("focus_phase") == "work"))
        self.assertEqual(self.tstate("focus_end"), stamp(t0 + 1600 + 1500))
        self.m.focus.skip(t0 + 1700)                     # (the last round is over: the timer is too)
        self.assertTrue(wait_for(lambda: self.tstate("focus_phase") == "idle" and self.cstate("focus") == "OFF"))
        self.assertEqual(self.tstate("focus_end"), "None")

    def test_the_focus_switch_on_with_no_light_on_stays_off_and_the_log_says_why(self):
        self.m.update(None, {"on": False})
        self.config["settings"]["focus_last"] = {"work": 25, "rest": 5, "rounds": 4, "look": ""}     # (no work light: nothing to switch the lights on)
        self.up()
        with self.assertLogs("glowstage.mqtt", "INFO") as logged:
            self.send("focus", "ON")
            self.assertTrue(wait_for(lambda: any("Switch some lights on first" in line for line in logged.output)))
        self.quiet()
        self.assertFalse(self.m.focus.active)
        self.assertEqual(self.cstate("focus"), "OFF")

    def test_the_focus_switch_on_again_does_not_start_over(self):
        self.up()
        self.m.focus.start(25, 5, 2, "", now=time.time())
        self.stop_thread(self.m.focus)
        at = self.m.focus.at
        self.send("focus", "ON")
        self.quiet()
        self.assertEqual(self.m.focus.at, at)

    def test_bad_focus_commands_do_nothing(self):
        self.up()
        for bad in ("on", "off", " ON", "ON\n", "TOGGLE", "", "1", "true", "{}", "ON" * 400, b"\xff\xfe", "PRESS"):
            self.send("focus", bad)
        self.quiet()
        self.assertFalse(self.m.focus.active)

    def test_a_stop_command_for_a_running_timer_needs_the_exact_word(self):
        self.up()
        self.m.focus.start(25, 5, 2, "", now=time.time())
        self.stop_thread(self.m.focus)
        for bad in ("off", "Off", "OFF ", "0", "false"):
            self.send("focus", bad)
        self.quiet()
        self.assertTrue(self.m.focus.active)

    # ---- the sleep timer ----------------------------------------------------------------------

    def test_the_number_starts_the_sleep_timer_and_the_button_cancels_it(self):
        self.up()
        self.send("sleep_start", "30")
        self.assertTrue(wait_for(lambda: self.m.sleep.active))
        self.stop_thread(self.m.sleep)
        until = self.m.sleep.until
        self.assertTrue(wait_for(lambda: self.tstate("sleep_end") == stamp(until)))
        self.send("sleep_cancel", "PRESS")
        self.assertTrue(wait_for(lambda: not self.m.sleep.active))
        self.assertTrue(wait_for(lambda: self.tstate("sleep_end") == "None"))

    def test_the_sleep_timer_ending_clears_the_sensor(self):
        self.up()
        self.m.sleep.start(15)
        self.stop_thread(self.m.sleep)
        self.assertTrue(wait_for(lambda: self.tstate("sleep_end") == stamp(self.m.sleep.until)))
        self.m.sleep.tick(self.m.sleep.until + 1)
        self.assertTrue(wait_for(lambda: self.tstate("sleep_end") == "None"))

    def test_a_clock_set_back_moves_the_sleep_end_and_home_assistant_hears_it(self):
        self.up()
        self.m.sleep.start(60)
        self.stop_thread(self.m.sleep)
        started, until = self.m.sleep.started, self.m.sleep.until
        self.m.sleep.tick(started + 600)                # (ten minutes in)
        self.m.sleep.tick(started + 300)                # (the clock was set back by five minutes: the time left stays what it was)
        self.assertTrue(wait_for(lambda: self.tstate("sleep_end") == stamp(until - 300)))

    def test_the_sleep_number_with_no_light_on_does_nothing_and_the_log_says_why(self):
        self.m.update(None, {"on": False})
        self.up()
        with self.assertLogs("glowstage.mqtt", "INFO") as logged:
            self.send("sleep_start", "30")
            self.assertTrue(wait_for(lambda: any("Switch some lights on first" in line for line in logged.output)))
        self.assertFalse(self.m.sleep.active)
        self.assertEqual(self.tstate("sleep_end"), "None")

    def test_bad_sleep_numbers_and_a_cancel_with_nothing_running_do_nothing(self):
        self.up()
        for bad in ("0", "241", "-1", "1e1", " 30", "30 ", "30\n", "abc", "", "30.5", "99999", "PRESS", b"\xff", "9" * 400):
            self.send("sleep_start", bad)
        for bad in ("press", "PRESS ", "ON", "", "1", b"\xff"):
            self.send("sleep_cancel", bad)
        self.quiet()
        self.assertFalse(self.m.sleep.active)
        self.m.sleep.start(30)
        self.stop_thread(self.m.sleep)
        for bad in ("press", "PRESS ", "ON", "", "1", b"\xff", "PRESS" * 100):
            self.send("sleep_cancel", bad)
        self.quiet()
        self.assertTrue(self.m.sleep.active)

    def test_a_countdown_button_needs_the_exact_press_too(self):
        self.up()
        self.ring(1)
        for bad in ("press", "PRESS ", "ON", "", "1", b"\xff", "PRESS" * 100):
            self.send("countdown_done", bad)
        self.quiet()
        self.assertTrue(self.m.countdown.ringing)

    # ---- kept commands, switching off, floods -------------------------------------------------

    def test_a_kept_command_is_not_run(self):
        self.up()
        self.ring(1)
        for key, payload in (("countdown_start", "12"), ("focus", "ON"), ("sleep_start", "30"), ("countdown_done", "PRESS"),
                             ("sleep_cancel", "PRESS")):
            self.send(key, payload, retain=True)
        self.quiet()
        self.assertEqual(self.m.countdown.describe()["count"], 1)      # (only the ringing one: no new countdown, and not done)
        self.assertTrue(self.m.countdown.ringing)
        self.assertFalse(self.m.focus.active)
        self.assertFalse(self.m.sleep.active)

    def test_switching_mqtt_off_removes_every_timer_entity_and_its_state(self):
        self.up()
        self.m.countdown.start(10)
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START + 600)))
        self.assertEqual(len(self.timer_configs()), 10)
        self.ha.set_options(False, "127.0.0.1", self.broker.port, "", False, "")
        self.assertTrue(wait_for(lambda: self.timer_configs() == []))
        self.assertTrue(wait_for(lambda: not any("/timer/" in t or "/control/focus/" in t for t in self.broker.retained)))
        self.assertTrue(wait_for(lambda: self.broker.retained.get(BASE + "/status") == b"offline"))
        self.assertEqual(self.ha.settings["known"], [])

    def test_switching_mqtt_on_again_announces_them_again_with_the_same_ids(self):
        self.up()
        first = {t: json.loads(self.broker.retained[t])["unique_id"] for t in self.timer_configs()}
        self.ha.set_options(False, "127.0.0.1", self.broker.port, "", False, "")
        self.assertTrue(wait_for(lambda: self.timer_configs() == []))
        self.ha.set_options(True, "127.0.0.1", self.broker.port, "", False, "")
        self.assertTrue(wait_for(lambda: {t: json.loads(self.broker.retained[t])["unique_id"] for t in self.timer_configs()} == first))

    def test_a_state_is_sent_once_for_one_change_and_not_over_and_over(self):
        self.up()
        self.m.countdown.start(10)
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START + 600)))
        topics = [f"{BASE}/timer/{k}/state" for k in mqtt.TIMERS] + [f"{BASE}/control/focus/state"]
        self.quiet()
        before = [len(self.broker.sent(t)) for t in topics]
        self.assertEqual(before, [2, 1, 1, 1, 1, 1])        # (the countdown end: "None", then the end; the rest: what they said when they were announced)
        for _ in range(30):
            self.m._changed()                           # (anything at all that the manager listeners hear)
            self.m.signal_changed()
        self.quiet()
        self.assertEqual([len(self.broker.sent(t)) for t in topics], before)

    def test_every_change_sends_one_state_to_the_one_topic_that_changed(self):
        self.up()
        self.quiet()
        topics = [f"{BASE}/timer/{k}/state" for k in mqtt.TIMERS] + [f"{BASE}/control/focus/state"]
        before = [len(self.broker.sent(t)) for t in topics]
        self.m.countdown.start(10)
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START + 600)))
        self.quiet()
        after = [len(self.broker.sent(t)) for t in topics]
        self.assertEqual([a - b for a, b in zip(after, before)], [1, 0, 0, 0, 0, 0])

    def test_a_second_going_by_sends_nothing(self):
        self.up()
        self.m.countdown.start(10)
        self.assertTrue(wait_for(lambda: self.tstate("countdown_end") == stamp(START + 600)))
        self.quiet()
        topic = f"{BASE}/timer/countdown_end/state"
        before = len(self.broker.sent(topic))
        for _ in range(20):
            self.clock.advance(1)
            self.m.countdown.tick()                     # (the countdown's own look, every second)
            self.m._changed()
        self.quiet()
        self.assertEqual(len(self.broker.sent(topic)), before)

    def test_home_assistant_starting_gets_the_timers_again(self):
        self.up()
        topics = self.timer_configs()
        states = [f"{BASE}/timer/{k}/state" for k in mqtt.TIMERS]
        before = [len(self.broker.sent(t)) for t in topics + states]
        self.broker.inject(mqtt.BIRTH, "online")
        self.assertTrue(wait_for(lambda: all(len(self.broker.sent(t)) > n for t, n in zip(topics + states, before))))

    def test_a_timer_that_cannot_be_read_does_not_hold_the_others_back(self):
        with mock.patch.object(self.m.focus, "describe", side_effect=RuntimeError("boom")):
            self.up()
            self.assertTrue(wait_for(lambda: self.cfg("sensor", "sleep_end") is not None and self.cfg("sensor", "countdown_end") is not None))
            self.assertIsNone(self.cfg("sensor", "focus_phase"))
        self.assertEqual(self.ha.describe()["status"], "connected")

    # ---- the modules know nothing of MQTT -----------------------------------------------------

    def test_the_timer_modules_know_nothing_of_mqtt(self):
        root = Path(mqtt.__file__).parent
        for name in ("countdown", "focus", "timer"):
            text = (root / f"{name}.py").read_text(encoding="utf-8")
            self.assertNotIn("mqtt", text.lower(), name)

    def test_the_stamp_is_utc_to_the_second(self):
        self.assertEqual(stamp(START), "2023-11-14T22:13:20+00:00")
        self.assertEqual(stamp(START + 0.4), "2023-11-14T22:13:20+00:00")
        self.assertEqual(stamp(START + 0.6), "2023-11-14T22:13:21+00:00")

    def test_whole_numbers_as_home_assistant_sends_them(self):
        self.assertEqual([mqtt.whole(t, 1, 180) for t in ("1", "180", "12", "12.0", "007")], [1, 180, 12, 12, 7])
        for bad in ("0", "181", "", " 1", "1 ", "1\n", "-1", "+1", "1.5", "1e2", "١", "1234", "١"):
            self.assertIsNone(mqtt.whole(bad, 1, 180), bad)


if __name__ == "__main__":
    unittest.main()
