"""The Preset, Light show, All off and All on entities in Home Assistant (mqtt.py), against the fake broker."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage import mqtt
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.mqtt import HomeAssistant
from tests.test_mqtt import BASE, PC, Broker, wait_for
from tests.test_remote_lights import FakeLight

NODE = mqtt.short(PC)


def cfg_topic(domain, key):
    return f"homeassistant/{domain}/glowstage_{NODE}_control_{key}/config"


class Controls(unittest.TestCase):
    gap = 0.05

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        for i, group in (("desk", "pc"), ("lamp", "room")):
            self.m._register(FakeLight(i, group))
        self.m.update(None, {"on": True, "brightness": 60})
        self.broker = Broker()
        self.patches = [mock.patch("glowstage.mqtt.protect", lambda t: "enc:" + t),
                        mock.patch("glowstage.mqtt.unprotect", lambda b: b[4:] if b.startswith("enc:") else None)]
        for p in self.patches:
            p.start()
        self.ha = HomeAssistant(self.m, self.config, retry=0.05, gap=self.gap, coalesce=0.02, pc=PC)
        self.ha.start()

    def tearDown(self):
        self.ha.stop()
        self.broker.close()
        for p in self.patches:
            p.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def up(self):
        self.ha.set_options(True, "127.0.0.1", self.broker.port, "", False, "")
        self.assertTrue(wait_for(lambda: self.ha.describe()["status"] == "connected"))
        self.assertTrue(wait_for(lambda: self.cfg("select", "preset") is not None and self.cfg("button", "all_on") is not None
                                 and self.state("show") is not None))

    def cfg(self, domain, key):
        raw = self.broker.retained.get(cfg_topic(domain, key))
        return json.loads(raw) if raw else None

    def state(self, key):
        raw = self.broker.retained.get(f"{BASE}/control/{key}/state")
        return raw.decode() if raw else None

    def send(self, key, payload):
        self.broker.inject(f"{BASE}/control/{key}/set", payload)

    def quiet(self):
        time.sleep(0.3)         # (a command that does nothing shows as nothing: give it time to be wrong)

    # ---- discovery ----------------------------------------------------------------------------

    def test_the_four_entities_are_announced_on_the_same_device(self):
        self.up()
        light = json.loads(self.broker.retained[f"homeassistant/light/glowstage_{NODE}_desk/config"])
        sel, sw = self.cfg("select", "preset"), self.cfg("switch", "show")
        off, on = self.cfg("button", "all_off"), self.cfg("button", "all_on")
        for cfg in (sel, sw, off, on):
            self.assertEqual(cfg["device"], light["device"])
            self.assertEqual(cfg["availability_topic"], BASE + "/status")
            self.assertEqual(cfg["payload_available"], "online")
        self.assertEqual([c["name"] for c in (sel, sw, off, on)], ["Preset", "Light show", "All off", "All on"])
        self.assertEqual(sel["unique_id"], f"glowstage_{NODE}_control_preset")
        self.assertEqual(sel["options"], self.m.preset_names())
        self.assertEqual((sel["command_topic"], sel["state_topic"]), (f"{BASE}/control/preset/set", f"{BASE}/control/preset/state"))
        self.assertFalse(sel["optimistic"])
        self.assertEqual((sw["command_topic"], sw["state_topic"]), (f"{BASE}/control/show/set", f"{BASE}/control/show/state"))
        self.assertEqual((sw["payload_on"], sw["payload_off"]), ("ON", "OFF"))
        self.assertEqual((off["command_topic"], off["payload_press"]), (f"{BASE}/control/all_off/set", "PRESS"))
        self.assertEqual(on["command_topic"], f"{BASE}/control/all_on/set")
        ids = {c["unique_id"] for c in (sel, sw, off, on, light)}
        self.assertEqual(len(ids), 5)
        self.assertTrue(all("/light/" not in c["command_topic"] for c in (sel, sw, off, on)))

    def test_a_light_cannot_take_an_id_of_the_new_entities(self):
        for key in mqtt.CONTROLS:
            self.assertNotEqual(mqtt.safe_id("control_" + key), "control_" + key)

    def test_subscribed_to_the_control_commands(self):
        self.up()
        self.assertTrue(any(f"{BASE}/control/+/set" in topics for topics in self.broker.subs))

    def test_options_follow_the_presets(self):
        self.up()
        self.m.save_preset("Zzz new")
        self.assertTrue(wait_for(lambda: "Zzz new" in self.cfg("select", "preset")["options"]))
        self.assertEqual(self.cfg("select", "preset")["options"], self.m.preset_names())
        self.m.rename_preset("Zzz new", "Aaa renamed")
        self.assertTrue(wait_for(lambda: "Aaa renamed" in self.cfg("select", "preset")["options"]
                                 and "Zzz new" not in self.cfg("select", "preset")["options"]))
        self.m.move_preset("Aaa renamed", -1)
        self.assertTrue(wait_for(lambda: self.cfg("select", "preset")["options"] == self.m.preset_names()))
        self.m.delete_preset("Aaa renamed")
        self.assertTrue(wait_for(lambda: "Aaa renamed" not in self.cfg("select", "preset")["options"]))

    def test_no_presets_removes_the_select_and_its_state(self):
        self.up()
        self.assertTrue(wait_for(lambda: self.state("preset") is not None))
        self.config.data["presets"] = []
        self.m._changed()
        self.assertTrue(wait_for(lambda: self.cfg("select", "preset") is None))
        self.assertTrue(wait_for(lambda: self.state("preset") is None))
        self.assertIsNotNone(self.cfg("switch", "show"))        # (the rest stays)
        self.assertIsNotNone(self.cfg("button", "all_off"))
        self.assertTrue(wait_for(lambda: cfg_topic("select", "preset") not in self.ha.settings["known"]))

    # ---- state --------------------------------------------------------------------------------

    def test_the_select_shows_the_preset_the_lights_show(self):
        self.up()
        self.assertTrue(wait_for(lambda: self.state("preset") is not None))
        self.m.apply_preset("Cozy")
        self.assertTrue(wait_for(lambda: self.state("preset") == "Cozy"))
        self.m.update(None, {"brightness": 30})          # (a change by hand ends the preset)
        self.assertTrue(wait_for(lambda: self.state("preset") == (self.m.config["settings"].get("active_preset") or "None")))

    def test_the_switch_follows_the_light_show(self):
        self.up()
        self.assertTrue(wait_for(lambda: self.state("show") == "OFF"))
        self.m.start_show()
        self.assertTrue(wait_for(lambda: self.state("show") == "ON"))
        self.m.stop_show()
        self.assertTrue(wait_for(lambda: self.state("show") == "OFF"))

    def test_states_are_coalesced(self):
        self.up()
        self.assertTrue(wait_for(lambda: self.state("show") == "OFF"))
        topic = f"{BASE}/control/show/state"
        before = len(self.broker.sent(topic))
        for _ in range(6):
            self.m.start_show()
            self.m.stop_show()
        self.quiet()
        self.assertLessEqual(len(self.broker.sent(topic)) - before, 2)

    # ---- commands -----------------------------------------------------------------------------

    def test_picking_a_preset_applies_it(self):
        self.up()
        self.send("preset", "Cozy")
        self.assertTrue(wait_for(lambda: self.config["settings"].get("active_preset") == "Cozy"))
        self.assertTrue(wait_for(lambda: self.state("preset") == "Cozy"))
        self.assertTrue(self.m.can_undo())

    def test_a_preset_that_isnt_one_of_yours_does_nothing(self):
        self.up()
        before = self.config["settings"].get("active_preset", ""), self.m.looks()
        for bad in ("Nope", "cozy", "Cozy ", "", "\xff\xfe", "x" * 1000, "Cozy\nCozy"):
            self.send("preset", bad.encode("latin-1") if bad == "\xff\xfe" else bad)
        self.quiet()
        self.assertEqual((self.config["settings"].get("active_preset", ""), self.m.looks()), before)

    def test_the_switch_starts_and_stops_the_show(self):
        self.up()
        self.send("show", "ON")
        self.assertTrue(wait_for(lambda: self.m.show_running()))
        self.assertTrue(wait_for(lambda: self.state("show") == "ON"))
        self.send("show", "OFF")
        self.assertTrue(wait_for(lambda: not self.m.show_running()))
        self.assertTrue(wait_for(lambda: self.state("show") == "OFF"))

    def test_the_show_leaves_the_lights_you_leave_alone(self):
        self.m.set_locked("lamp", True)
        self.up()
        self.send("show", "ON")
        self.assertTrue(wait_for(lambda: self.m.states["desk"].effect == "music_show"))
        self.assertNotEqual(self.m.states["lamp"].effect, "music_show")

    def test_a_bad_show_command_does_nothing(self):
        self.up()
        for bad in ("TOGGLE", "", "ON" * 400, "1", "{}"):
            self.send("show", bad)
        self.quiet()
        self.assertFalse(self.m.show_running())

    def test_all_off_and_all_on_buttons_skip_the_lights_you_leave_alone(self):
        self.m.set_locked("lamp", True)
        self.up()
        self.send("all_off", "PRESS")
        self.assertTrue(wait_for(lambda: not self.m.states["desk"].on))
        self.assertTrue(self.m.states["lamp"].on)           # (left alone: stays as it was)
        self.send("all_on", "PRESS")
        self.assertTrue(wait_for(lambda: self.m.states["desk"].on))
        self.m.set_locked("lamp", False)
        self.m.update(None, {"on": False})
        self.m.set_locked("lamp", True)
        self.send("all_on", "PRESS")
        self.assertTrue(wait_for(lambda: self.m.states["desk"].on))
        self.assertFalse(self.m.states["lamp"].on)

    def test_a_bad_button_command_does_nothing(self):
        self.up()
        for key in ("all_off", "all_on"):
            for bad in ("OFF", "ON", "", "PRESS" + "!" * 400, "press now"):
                self.send(key, bad)
        self.quiet()
        self.assertTrue(self.m.states["desk"].on and self.m.states["lamp"].on)

    def test_an_unknown_control_topic_does_nothing_and_never_raises(self):
        self.up()
        self.send("other", "PRESS")
        self.broker.inject(f"{BASE}/control//set", "PRESS")
        self.quiet()
        self.assertTrue(self.m.states["desk"].on)
        self.assertEqual(self.ha.describe()["status"], "connected")

    def test_a_failing_manager_never_ends_the_connection(self):
        self.up()
        with mock.patch.object(self.m, "apply_preset", side_effect=RuntimeError("boom")):
            self.send("preset", "Cozy")
            self.quiet()
        self.assertEqual(self.ha.describe()["status"], "connected")

    def test_a_kept_command_from_an_old_connection_is_not_run(self):
        self.up()
        self.broker.inject(f"{BASE}/control/all_off/set", "PRESS", retain=True)
        self.quiet()
        self.assertTrue(self.m.states["desk"].on)

    # ---- Home Assistant starting --------------------------------------------------------------

    def test_home_assistant_starting_gets_the_controls_again(self):
        self.up()
        topics = [cfg_topic(d, k) for d, k in (("select", "preset"), ("switch", "show"), ("button", "all_off"), ("button", "all_on"))]
        before = [len(self.broker.sent(t)) for t in topics]
        states = [f"{BASE}/control/preset/state", f"{BASE}/control/show/state"]
        before_states = [len(self.broker.sent(t)) for t in states]
        self.broker.inject(mqtt.BIRTH, "online")
        self.assertTrue(wait_for(lambda: all(len(self.broker.sent(t)) > n for t, n in zip(topics, before))))
        self.assertTrue(wait_for(lambda: all(len(self.broker.sent(t)) > n for t, n in zip(states, before_states))))


if __name__ == "__main__":
    unittest.main()
