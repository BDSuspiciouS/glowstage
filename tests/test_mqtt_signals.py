"""Glowstage's signals in Home Assistant (mqtt.py): busy as a switch, internet, rain, battery, microphone and idle dim
as sensors, against the fake broker. Nothing here reads this PC's network, power, microphone or clock."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage import mqtt, signals
from glowstage.battery import Power
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.mqtt import HomeAssistant
from tests.test_mqtt import BASE, PC, Broker, wait_for
from tests.test_remote_lights import FakeLight

NODE = mqtt.short(PC)
RAIN_AT = 1_700_000_000             # 2023-11-14 22:13:20 UTC


def cfg_topic(domain, key, kind="signal"):
    return f"homeassistant/{domain}/glowstage_{NODE}_{kind}_{key}/config"


class FakeMic:
    def __init__(self):
        self.on = False

    def muted(self):
        return self.on


class Signals(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i, group in (("desk", "pc"), ("lamp", "room")):
            self.m._register(FakeLight(i, group))
        self.mic = FakeMic()
        self.m.micmute.mic = self.mic
        self.patches = [mock.patch("glowstage.mqtt.protect", lambda t: "enc:" + t),
                        mock.patch("glowstage.mqtt.unprotect", lambda b: b[4:] if b.startswith("enc:") else None)]
        # (no watcher thread may start: they would ask Windows, the weather service or the microphone)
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
        for p in self.patches:
            p.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    @property
    def settings(self):
        return self.config["settings"]

    def up(self):
        self.ha.set_options(True, "127.0.0.1", self.broker.port, "", False, "")
        self.assertTrue(wait_for(lambda: self.ha.describe()["status"] == "connected"))
        self.assertTrue(wait_for(lambda: self.cfg("switch", "busy", "control") is not None))

    def cfg(self, domain, key, kind="signal"):
        raw = self.broker.retained.get(cfg_topic(domain, key, kind))
        return json.loads(raw) if raw else None

    def state(self, key):
        raw = self.broker.retained.get(f"{BASE}/signal/{key}/state")
        return raw.decode() if raw else None

    def busy_state(self):
        raw = self.broker.retained.get(f"{BASE}/control/busy/state")
        return raw.decode() if raw else None

    def send(self, payload, retain=False):
        self.broker.inject(f"{BASE}/control/busy/set", payload, retain=retain)

    def quiet(self):
        time.sleep(0.3)

    def signal_configs(self):
        return sorted(t for t in self.broker.retained if "_signal_" in t and t.endswith("/config"))

    def refresh(self):
        """A setting changed: what the window's Setup does after it saves one."""
        self.m._changed()

    # ---- the busy switch ----------------------------------------------------------------------

    def test_busy_is_always_there_as_a_switch_on_the_glowstage_device(self):
        self.up()
        cfg = self.cfg("switch", "busy", "control")
        light = json.loads(self.broker.retained[f"homeassistant/light/glowstage_{NODE}_desk/config"])
        self.assertEqual(cfg["name"], "Glowstage busy")
        self.assertEqual(cfg["unique_id"], f"glowstage_{NODE}_control_busy")
        self.assertEqual((cfg["command_topic"], cfg["state_topic"]), (f"{BASE}/control/busy/set", f"{BASE}/control/busy/state"))
        self.assertEqual((cfg["payload_on"], cfg["payload_off"], cfg["state_on"], cfg["state_off"]), ("ON", "OFF", "ON", "OFF"))
        self.assertFalse(cfg["optimistic"])
        self.assertEqual(cfg["device"], light["device"])
        self.assertEqual(cfg["availability_topic"], BASE + "/status")
        self.assertTrue(wait_for(lambda: self.busy_state() == "OFF"))        # (also with nothing chosen for busy)

    def test_busy_follows_the_tray_the_phone_and_the_window_both_ways(self):
        self.settings["busy_light"] = "desk"
        self.up()
        self.assertTrue(wait_for(lambda: self.busy_state() == "OFF"))
        self.m.busy.busy(30)                    # (what the tray, Ctrl+K, the phone and the window all call)
        self.assertTrue(wait_for(lambda: self.busy_state() == "ON"))
        self.m.busy.free()
        self.assertTrue(wait_for(lambda: self.busy_state() == "OFF"))
        self.m.busy.toggle()
        self.assertTrue(wait_for(lambda: self.busy_state() == "ON"))
        self.m.busy.toggle()
        self.assertTrue(wait_for(lambda: self.busy_state() == "OFF"))

    def test_busy_because_of_a_call_shows_too(self):
        self.settings.update(busy_light="desk", busy_call=True)
        self.m.busy._in_call = lambda: True
        self.up()
        self.m.busy.poll(force=True)
        self.assertTrue(wait_for(lambda: self.busy_state() == "ON"))
        self.m.busy._in_call = lambda: False
        self.m.busy.poll(force=True)
        self.assertTrue(wait_for(lambda: self.busy_state() == "OFF"))

    def test_a_timed_busy_that_ends_by_itself_turns_the_switch_off(self):
        self.settings["busy_light"] = "desk"
        now = [1000.0]
        self.m.busy._clock = lambda: now[0]
        self.m.busy._wall = lambda: now[0]
        self.up()
        self.m.busy.busy(1)
        self.assertTrue(wait_for(lambda: self.busy_state() == "ON"))
        now[0] += 61
        self.m.busy.poll()
        self.assertTrue(wait_for(lambda: self.busy_state() == "OFF"))

    def test_the_switch_sets_busy_and_free(self):
        self.settings["busy_light"] = "desk"
        self.up()
        self.send("ON")
        self.assertTrue(wait_for(lambda: self.m.busy.signal()))
        self.assertTrue(wait_for(lambda: self.busy_state() == "ON"))
        self.send("OFF")
        self.assertTrue(wait_for(lambda: not self.m.busy.signal()))
        self.assertTrue(wait_for(lambda: self.busy_state() == "OFF"))

    def test_the_switch_on_does_not_cut_a_timed_busy_loose(self):
        self.settings["busy_light"] = "desk"
        self.up()
        self.m.busy.busy(30)
        self.assertTrue(wait_for(lambda: self.busy_state() == "ON"))
        until = self.m.busy._until
        self.send("ON")
        self.quiet()
        self.assertEqual(self.m.busy._until, until)

    def test_the_switch_off_when_nothing_was_said_says_nothing(self):
        self.settings.update(busy_light="desk", busy_free=True)
        self.up()
        self.send("OFF")
        self.quiet()
        self.assertEqual(self.m.busy.said, "")          # ("free" was not said: the light does not turn green)

    def test_without_a_light_or_key_the_switch_stays_off_and_the_log_says_why(self):
        self.up()
        self.assertTrue(wait_for(lambda: self.busy_state() == "OFF"))
        with self.assertLogs("glowstage.mqtt", "INFO") as logged:
            self.send("ON")
            self.assertTrue(wait_for(lambda: any("Choose a light for busy first" in line for line in logged.output)))
        self.quiet()
        self.assertFalse(self.m.busy.signal())
        self.assertEqual(self.busy_state(), "OFF")
        self.assertEqual(self.ha.describe()["status"], "connected")

    def test_bad_busy_commands_do_nothing(self):
        self.settings["busy_light"] = "desk"
        self.up()
        for bad in ("on", "off", " ON", "ON\n", "TOGGLE", "", "1", "true", "{}", "ON" * 400, b"\xff\xfe", "PRESS"):
            self.send(bad)
        self.quiet()
        self.assertFalse(self.m.busy.signal())
        self.assertEqual(self.m.busy.said, "")

    def test_a_kept_busy_command_is_not_run(self):
        self.settings["busy_light"] = "desk"
        self.up()
        self.send("ON", retain=True)
        self.quiet()
        self.assertFalse(self.m.busy.signal())

    def test_other_signals_have_no_command_topic(self):
        self.settings.update(net_watch=True, net_watch_light="desk")
        self.up()
        self.refresh()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "net_down") is not None))
        self.broker.inject(f"{BASE}/signal/net_down/set", "ON")
        self.broker.inject(f"{BASE}/control/net_down/set", "ON")
        self.quiet()
        self.assertEqual(self.state("net_down"), "None")
        self.assertNotIn("command_topic", self.cfg("binary_sensor", "net_down"))

    # ---- internet -----------------------------------------------------------------------------

    def test_internet_down_exists_only_while_the_setting_is_on(self):
        self.up()
        self.assertIsNone(self.cfg("binary_sensor", "net_down"))
        self.settings.update(net_watch=True, net_watch_light="desk")
        self.refresh()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "net_down") is not None))
        cfg = self.cfg("binary_sensor", "net_down")
        self.assertEqual((cfg["name"], cfg["device_class"]), ("Internet down", "problem"))
        self.assertEqual(cfg["unique_id"], f"glowstage_{NODE}_signal_net_down")
        self.assertEqual(cfg["state_topic"], f"{BASE}/signal/net_down/state")
        self.assertEqual((cfg["payload_on"], cfg["payload_off"]), ("ON", "OFF"))
        self.assertEqual(cfg["availability_topic"], BASE + "/status")
        self.assertEqual(cfg["device"], json.loads(self.broker.retained[f"homeassistant/light/glowstage_{NODE}_desk/config"])["device"])
        self.settings["net_watch"] = False
        self.refresh()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "net_down") is None))
        self.assertTrue(wait_for(lambda: self.state("net_down") is None))
        self.assertNotIn(cfg_topic("binary_sensor", "net_down"), self.ha.settings["known"])

    def test_internet_down_follows_netwatch_and_is_unknown_while_it_cant_tell(self):
        self.settings.update(net_watch=True, net_watch_light="desk")
        self.up()
        self.refresh()
        self.assertTrue(wait_for(lambda: self.state("net_down") == "None"))        # (not looked yet: unknown, not "fine")
        self.m.netwatch.state = "up"
        self.assertTrue(wait_for(lambda: self.state("net_down") == "OFF"))
        self.m.netwatch.state = "down"
        self.assertTrue(wait_for(lambda: self.state("net_down") == "ON"))
        self.m.netwatch.state = "unknown"
        self.assertTrue(wait_for(lambda: self.state("net_down") == "None"))
        self.m.netwatch.state = "up"
        self.assertTrue(wait_for(lambda: self.state("net_down") == "OFF"))

    def test_internet_with_nothing_to_show_it_on_is_unknown(self):
        self.settings.update(net_watch=True)            # (no light, no key: netwatch.py doesn't look at all)
        self.up()
        self.refresh()
        self.assertTrue(wait_for(lambda: self.state("net_down") == "None"))

    # ---- rain ---------------------------------------------------------------------------------

    def test_rain_entities_exist_only_while_the_setting_is_on(self):
        self.up()
        self.assertIsNone(self.cfg("binary_sensor", "rain"))
        self.assertIsNone(self.cfg("sensor", "rain_at"))
        self.settings.update(rain_watch=True, rain_watch_light="desk")
        self.refresh()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "rain") is not None and self.cfg("sensor", "rain_at") is not None))
        rain, at = self.cfg("binary_sensor", "rain"), self.cfg("sensor", "rain_at")
        self.assertEqual(rain["name"], "Rain on the way")
        self.assertNotIn("device_class", rain)
        self.assertEqual((at["name"], at["device_class"]), ("Rain expected at", "timestamp"))
        self.assertEqual(rain["unique_id"], f"glowstage_{NODE}_signal_rain")
        self.assertEqual(at["unique_id"], f"glowstage_{NODE}_signal_rain_at")
        self.assertEqual(rain["state_topic"], f"{BASE}/signal/rain/state")
        self.assertEqual(at["state_topic"], f"{BASE}/signal/rain_at/state")
        self.settings["rain_watch"] = False
        self.refresh()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "rain") is None and self.cfg("sensor", "rain_at") is None))
        self.assertTrue(wait_for(lambda: self.state("rain") is None and self.state("rain_at") is None))

    def test_rain_follows_rainwatch_and_tells_when(self):
        self.settings.update(rain_watch=True, rain_watch_light="desk")
        self.up()
        self.refresh()
        self.assertTrue(wait_for(lambda: self.state("rain") == "None"))
        self.m.rainwatch.state = "dry"
        self.assertTrue(wait_for(lambda: self.state("rain") == "OFF"))
        self.assertEqual(self.state("rain_at"), "None")
        self.m.rainwatch._when = float(RAIN_AT)
        self.m.rainwatch.state = "soon"
        self.assertTrue(wait_for(lambda: self.state("rain") == "ON"))
        self.assertTrue(wait_for(lambda: self.state("rain_at") == "2023-11-14T22:13:20+00:00"))
        self.m.rainwatch._when = None
        self.m.rainwatch.state = "now"
        self.assertTrue(wait_for(lambda: self.state("rain") == "ON"))
        self.assertTrue(wait_for(lambda: self.state("rain_at") == "None"))
        self.m.rainwatch.state = "dry"
        self.assertTrue(wait_for(lambda: self.state("rain") == "OFF"))
        self.m.rainwatch.state = "unknown"
        self.assertTrue(wait_for(lambda: self.state("rain") == "None"))

    def test_a_forecast_that_moves_the_time_is_sent_again(self):
        self.settings.update(rain_watch=True, rain_watch_light="desk")
        self.up()
        self.refresh()
        self.m.rainwatch._when = float(RAIN_AT)
        self.m.rainwatch.state = "soon"
        self.assertTrue(wait_for(lambda: self.state("rain_at") == "2023-11-14T22:13:20+00:00"))
        # (the forecast moved by a quarter hour while it stays "soon": rainwatch's own look announces it)
        data = {"current": 0.0, "steps": [(RAIN_AT + 900 + 900, 1.0)], "offset": 0, "at": float(RAIN_AT)}
        self.m.rainwatch._data, self.m.rainwatch._got, self.m.rainwatch._got_wall = data, 0.0, float(RAIN_AT)
        self.m.rainwatch._look(10.0, float(RAIN_AT))
        self.assertTrue(wait_for(lambda: self.state("rain_at") == "2023-11-14T22:28:20+00:00"))

    # ---- battery ------------------------------------------------------------------------------

    def test_nothing_for_a_desktop(self):
        self.m.battery.settle(Power(False, True, None))
        self.up()
        self.quiet()
        self.assertEqual(self.signal_configs(), [])
        self.assertEqual([t for t in self.broker.retained if "/signal/" in t], [])

    def test_nothing_before_windows_has_said(self):
        self.up()
        self.quiet()
        self.assertEqual(self.signal_configs(), [])

    def test_battery_entities_on_a_laptop(self):
        self.m.battery.settle(Power(True, True, 80))
        self.up()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "plugged") is not None and self.cfg("sensor", "battery_level") is not None))
        plug, level = self.cfg("binary_sensor", "plugged"), self.cfg("sensor", "battery_level")
        self.assertEqual((plug["name"], plug["device_class"]), ("Plugged in", "plug"))
        self.assertEqual((level["name"], level["device_class"], level["unit_of_measurement"], level["state_class"]),
                         ("Battery", "battery", "%", "measurement"))
        self.assertEqual(plug["unique_id"], f"glowstage_{NODE}_signal_plugged")
        self.assertEqual(level["unique_id"], f"glowstage_{NODE}_signal_battery_level")
        self.assertTrue(wait_for(lambda: self.state("plugged") == "ON" and self.state("battery_level") == "80"))
        self.assertIsNone(self.cfg("binary_sensor", "battery_low"))     # (no low level chosen)

    def test_battery_follows_the_charger_and_the_percent(self):
        self.m.battery.settle(Power(True, True, 80))
        self.up()
        self.assertTrue(wait_for(lambda: self.state("plugged") == "ON"))
        self.m.battery.settle(Power(True, False, 79))
        self.assertTrue(wait_for(lambda: self.state("plugged") == "OFF" and self.state("battery_level") == "79"))
        self.m.battery.settle(Power(True, False, None))
        self.assertTrue(wait_for(lambda: self.state("battery_level") == "None"))
        self.m.battery.settle(Power(True, False, 50))
        self.assertTrue(wait_for(lambda: self.state("battery_level") == "50"))

    def test_battery_low_exists_with_a_low_level_and_follows_it(self):
        self.settings["battery_low"] = 20
        self.m.battery.settle(Power(True, False, 50))
        self.up()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "battery_low") is not None))
        low = self.cfg("binary_sensor", "battery_low")
        self.assertEqual((low["name"], low["device_class"]), ("Battery low", "battery"))
        self.assertTrue(wait_for(lambda: self.state("battery_low") == "OFF"))
        self.m.battery.settle(Power(True, False, 15))
        self.assertTrue(wait_for(lambda: self.state("battery_low") == "ON"))
        self.m.battery.settle(Power(True, True, 15))            # (on the charger it isn't "low")
        self.assertTrue(wait_for(lambda: self.state("battery_low") == "OFF"))
        self.settings["battery_low"] = 0
        self.refresh()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "battery_low") is None))
        self.assertTrue(wait_for(lambda: self.state("battery_low") is None))

    def test_the_battery_entities_go_when_the_pc_says_it_has_none(self):
        self.m.battery.settle(Power(True, True, 80))
        self.up()
        self.assertTrue(wait_for(lambda: self.cfg("sensor", "battery_level") is not None))
        self.m.battery.settle(Power(False, True, None))
        self.assertTrue(wait_for(lambda: self.cfg("sensor", "battery_level") is None and self.cfg("binary_sensor", "plugged") is None))
        self.assertTrue(wait_for(lambda: self.state("battery_level") is None and self.state("plugged") is None))

    # ---- microphone and idle dim --------------------------------------------------------------

    def test_microphone_muted_follows_the_microphone_while_the_feature_is_on(self):
        self.up()
        self.assertIsNone(self.cfg("binary_sensor", "mic_muted"))
        self.settings["mic_mute_light"] = "desk"
        self.refresh()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "mic_muted") is not None))
        cfg = self.cfg("binary_sensor", "mic_muted")
        self.assertEqual(cfg["name"], "Microphone muted")
        self.assertNotIn("device_class", cfg)
        self.assertEqual(cfg["unique_id"], f"glowstage_{NODE}_signal_mic_muted")
        self.assertTrue(wait_for(lambda: self.state("mic_muted") == "OFF"))
        self.mic.on = True
        self.m.micmute.poll(force=True)
        self.assertTrue(wait_for(lambda: self.state("mic_muted") == "ON"))
        self.mic.on = False
        self.m.micmute.poll(force=True)
        self.assertTrue(wait_for(lambda: self.state("mic_muted") == "OFF"))
        self.settings["mic_mute_light"] = ""
        self.refresh()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "mic_muted") is None and self.state("mic_muted") is None))

    def test_idle_dimmed_follows_the_dim_while_the_setting_is_on(self):
        self.up()
        self.assertIsNone(self.cfg("binary_sensor", "idle_dimmed"))
        self.settings["idle_dim"] = 10
        self.refresh()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "idle_dimmed") is not None))
        self.assertEqual(self.cfg("binary_sensor", "idle_dimmed")["name"], "Idle dimmed")
        self.assertTrue(wait_for(lambda: self.state("idle_dimmed") == "OFF"))
        self.m.idledim._lights["desk"] = {"base": 60, "touch": 0}
        self.refresh()                      # (idledim.py ends its dims with the manager's listeners)
        self.assertTrue(wait_for(lambda: self.state("idle_dimmed") == "ON"))
        self.m.idledim._lights.clear()
        self.refresh()
        self.assertTrue(wait_for(lambda: self.state("idle_dimmed") == "OFF"))
        self.settings["idle_dim"] = 0
        self.refresh()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "idle_dimmed") is None and self.state("idle_dimmed") is None))

    # ---- all of them: names, topics, switching off --------------------------------------------

    def everything_on(self):
        self.settings.update(busy_light="desk", net_watch=True, net_watch_light="desk", rain_watch=True, rain_watch_light="desk",
                             mic_mute_light="desk", idle_dim=10, battery_low=20)
        self.m.battery.settle(Power(True, False, 50))

    def test_every_signal_is_announced_once_with_a_stable_unique_id_and_topics_that_stay_in_their_place(self):
        self.everything_on()
        self.up()
        self.assertTrue(wait_for(lambda: len(self.signal_configs()) == 8))
        configs = [json.loads(self.broker.retained[t]) for t in self.signal_configs()]
        self.assertEqual(sorted(c["name"] for c in configs),
                         sorted(["Internet down", "Rain on the way", "Rain expected at", "Plugged in", "Battery", "Battery low",
                                 "Microphone muted", "Idle dimmed"]))
        self.assertEqual(len({c["unique_id"] for c in configs}), 8)
        self.assertEqual(len({c["state_topic"] for c in configs}), 8)
        for c in configs:
            self.assertTrue(c["state_topic"].startswith(BASE + "/signal/"))
            self.assertRegex(c["state_topic"], r"^[a-z0-9_/-]+$")
            self.assertNotIn("command_topic", c)
        for key in mqtt.SIGNALS:                        # (the topic levels are the same after cleaning: they go through safe_id)
            self.assertEqual(mqtt.safe_id(key), key)
        self.assertEqual({c["unique_id"] for c in configs}, {f"glowstage_{NODE}_signal_{k}" for k in mqtt.SIGNALS})

    def test_a_restart_gives_the_same_unique_ids(self):
        self.everything_on()
        self.up()
        self.assertTrue(wait_for(lambda: len(self.signal_configs()) == 8))
        first = {t: json.loads(v)["unique_id"] for t, v in self.broker.retained.items() if "_signal_" in t and t.endswith("/config")}
        self.ha.stop()
        again = HomeAssistant(self.m, self.config, retry=0.05, gap=0.02, coalesce=0.02, pc=PC)
        again.start()
        try:
            self.assertTrue(wait_for(lambda: again.describe()["status"] == "connected"))
            self.assertTrue(wait_for(lambda: self.broker.retained.get(BASE + "/status") == b"online"))
            self.assertTrue(wait_for(lambda: {t: json.loads(v)["unique_id"] for t, v in self.broker.retained.items()
                                              if "_signal_" in t and t.endswith("/config")} == first))
        finally:
            again.stop()
            self.ha = HomeAssistant(self.m, self.config, pc=PC)         # (tearDown stops one)

    def test_switching_mqtt_off_removes_every_signal_and_its_state(self):
        self.everything_on()
        self.up()
        self.assertTrue(wait_for(lambda: len(self.signal_configs()) == 8))
        self.assertTrue(wait_for(lambda: self.state("battery_level") == "50" and self.busy_state() == "OFF"))
        self.ha.set_options(False, "127.0.0.1", self.broker.port, "", False, "")
        self.assertTrue(wait_for(lambda: self.signal_configs() == []))
        self.assertTrue(wait_for(lambda: not any("/signal/" in t or "/control/busy/" in t for t in self.broker.retained)))
        self.assertTrue(wait_for(lambda: self.broker.retained.get(BASE + "/status") == b"offline"))
        self.assertEqual(self.ha.settings["known"], [])

    def test_a_signal_whose_setting_went_off_while_the_app_was_closed_is_removed_on_the_next_start(self):
        self.settings.update(net_watch=True, net_watch_light="desk")
        self.up()
        self.refresh()
        self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "net_down") is not None))
        self.ha.stop()
        self.settings["net_watch"] = False             # (changed while Glowstage wasn't running)
        again = HomeAssistant(self.m, self.config, retry=0.05, gap=0.02, coalesce=0.02, pc=PC)
        again.start()
        try:
            self.assertTrue(wait_for(lambda: self.cfg("binary_sensor", "net_down") is None))
        finally:
            again.stop()
            self.ha = HomeAssistant(self.m, self.config, pc=PC)

    def test_states_are_sent_when_they_change_and_not_over_and_over(self):
        self.everything_on()
        self.up()
        self.assertTrue(wait_for(lambda: self.state("battery_level") == "50"))
        topic = f"{BASE}/signal/battery_level/state"
        before = len(self.broker.sent(topic))
        for _ in range(20):
            self.m.battery.settle(Power(True, False, 50))       # (the same again and again: nothing new)
            self.m.signal_changed()
        self.quiet()
        self.assertEqual(len(self.broker.sent(topic)), before)

    def test_home_assistant_starting_gets_the_signals_again(self):
        self.everything_on()
        self.up()
        self.assertTrue(wait_for(lambda: len(self.signal_configs()) == 8))
        topics = self.signal_configs()
        before = [len(self.broker.sent(t)) for t in topics]
        self.broker.inject(mqtt.BIRTH, "online")
        self.assertTrue(wait_for(lambda: all(len(self.broker.sent(t)) > n for t, n in zip(topics, before))))

    def test_a_signal_that_cannot_be_read_does_not_hold_the_others_back(self):
        self.everything_on()
        with mock.patch.object(self.m.netwatch, "signal", side_effect=RuntimeError("boom")):
            self.up()
            self.assertTrue(wait_for(lambda: len(self.signal_configs()) == 7))
        self.assertEqual(self.ha.describe()["status"], "connected")

    # ---- the modules know nothing of MQTT -----------------------------------------------------

    def test_the_signal_modules_only_use_the_manager_hook(self):
        root = Path(mqtt.__file__).parent
        for name in ("busy", "netwatch", "rainwatch", "battery", "micmute", "idledim", "signals"):
            text = (root / f"{name}.py").read_text(encoding="utf-8")
            self.assertNotIn("mqtt", text.lower(), name)

    def test_announce_never_raises(self):
        signals.announce(object())
        signals.announce(None)
        bad = mock.Mock()
        bad.signal_changed.side_effect = RuntimeError("boom")
        signals.announce(bad)


if __name__ == "__main__":
    unittest.main()
