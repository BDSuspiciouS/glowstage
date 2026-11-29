"""A look per OBS scene: the scene list and events (obs.py), the setting, and the automatic rule
(automations.py) with its place before the on air look."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import obs, tray
from glowstage.api import Api
from glowstage.automations import Automations
from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.obs import ObsWatcher, clean_scenes
from tests.test_app_looks import FakeManager
from tests.test_obs import FakeConfig, obs_says, serve, wait_for

LIST = {"currentProgramSceneName": "Gameplay",
        "scenes": [{"sceneIndex": 0, "sceneName": "Ending"}, {"sceneIndex": 1, "sceneName": "Be right back"},
                   {"sceneIndex": 2, "sceneName": "Gameplay"}, {"sceneIndex": 3, "sceneName": "Starting soon"}]}


def scene_event(kind, **data):
    return {"op": 5, "d": {"eventType": kind, "eventIntent": 4, "eventData": data}}


class Scenes(unittest.TestCase):
    def setUp(self):
        self.pairs: list = []
        self.config = FakeConfig()
        self.config.data["settings"] = {"obs_scenes": {"Gameplay": "preset:Gaming", "Starting soon": ""}}
        self.w = ObsWatcher(self.config, connect=self.connect, retry=0.02)
        self.addCleanup(self.finish)

    def finish(self):
        self.w.stop()
        if self.w._thread:
            self.w._thread.join(3)

    def connect(self, host, port):
        if not self.pairs:
            raise ConnectionRefusedError(10061, "refused")
        return self.pairs.pop(0)

    def obs_runs(self, after=None, scene_list=LIST):
        near, server = serve(self.script, after, scene_list)
        self.pairs.append(near)
        self.addCleanup(server.finish.set)

    @staticmethod
    def script(server, after, scene_list):
        server.scene_list = scene_list
        obs_says(server, after=after)

    def test_scenes_and_events_are_both_subscribed(self):
        self.assertEqual(obs.EVENT_SCENES, 4)
        self.assertEqual(obs.EVENT_SCENES | obs.EVENT_OUTPUTS, 68)

    def test_the_scene_list_comes_in_the_order_obs_shows_it(self):
        self.obs_runs()
        self.w.start()
        self.assertTrue(wait_for(lambda: self.w.scene() == "Gameplay"))
        self.assertEqual(self.w.scenes(), ["Starting soon", "Gameplay", "Be right back", "Ending"])
        d = self.w.describe()
        self.assertEqual((d["scene"], d["scenes"]), ("Gameplay", self.w.scenes()))

    def test_the_look_of_the_scene_on_the_program(self):
        self.obs_runs()
        self.w.start()
        self.assertTrue(wait_for(lambda: self.w.scene() == "Gameplay"))
        self.assertEqual(self.w.scene_look(), "preset:Gaming")

    def test_nothing_known_while_off_or_not_connected(self):
        self.assertEqual((self.w.scene(), self.w.scenes(), self.w.scene_look()), ("", [], ""))

    def test_switching_scenes_is_heard(self):
        gate = threading.Event()

        def play(server):
            gate.wait(3)
            server.send(scene_event("CurrentProgramSceneChanged", sceneName="Starting soon", sceneUuid="x"))
            gate.wait(3)

        self.obs_runs(after=play)
        self.w.start()
        self.assertTrue(wait_for(lambda: self.w.scene() == "Gameplay"))
        gate.set()
        self.assertTrue(wait_for(lambda: self.w.scene() == "Starting soon"))
        self.assertEqual(self.w.scene_look(), "")          # chosen "Nothing"

    def test_a_scene_without_an_entry_has_no_look(self):
        self.obs_runs()
        self.w.start()
        self.assertTrue(wait_for(lambda: self.w.scene() == "Gameplay"))
        self.w._set(scene="Be right back")
        self.assertEqual(self.w.scene_look(), "")

    def test_the_list_changing_is_heard(self):
        gate = threading.Event()

        def play(server):
            gate.wait(3)
            server.send(scene_event("SceneListChanged", scenes=[{"sceneIndex": 0, "sceneName": "B"},
                                                                 {"sceneIndex": 1, "sceneName": "A"}]))
            gate.wait(3)

        self.obs_runs(after=play)
        self.w.start()
        self.assertTrue(wait_for(lambda: len(self.w.scenes()) == 4))
        gate.set()
        self.assertTrue(wait_for(lambda: self.w.scenes() == ["A", "B"]))

    def test_a_renamed_scene_keeps_its_look(self):
        gate = threading.Event()

        def play(server):
            gate.wait(3)
            server.send(scene_event("SceneNameChanged", sceneUuid="x", oldSceneName="Gameplay", sceneName="Playing"))
            gate.wait(3)

        self.obs_runs(after=play)
        self.w.start()
        self.assertTrue(wait_for(lambda: self.w.scene() == "Gameplay"))
        gate.set()
        self.assertTrue(wait_for(lambda: self.w.scene() == "Playing"))
        self.assertIn("Playing", self.w.scenes())
        self.assertEqual(self.config.data["settings"]["obs_scenes"]["Playing"], "preset:Gaming")
        self.assertNotIn("Gameplay", self.config.data["settings"]["obs_scenes"])
        self.assertTrue(self.config.saved)

    def test_obs_closing_forgets_the_scene(self):
        def quit_soon(server):
            server.close(1001)

        self.obs_runs(after=quit_soon)
        self.w.start()
        self.assertTrue(wait_for(lambda: self.w.describe()["status"] == "waiting"))
        self.assertEqual((self.w.scene(), self.w.scene_look(), self.w.scenes()), ("", "", []))

    def test_garbage_is_ignored(self):
        self.w._handle(json.dumps({"op": 5, "d": {"eventType": "SceneListChanged", "eventData": {"scenes": "x"}}}))
        self.w._handle(json.dumps({"op": 5, "d": {"eventType": "CurrentProgramSceneChanged", "eventData": {"sceneName": 5}}}))
        self.w._handle(json.dumps({"op": 5, "d": {"eventType": "SceneNameChanged", "eventData": {}}}))
        self.assertEqual(self.w._scenes, [])


class Cleaning(unittest.TestCase):
    PRESETS = ["Chill", "Gaming"]

    def test_only_presets_that_exist(self):
        out = clean_scenes({"A": "preset:Chill", "B": "preset:Gone", "C": "screen", "D": 5}, self.PRESETS)
        self.assertEqual(out, {"A": "preset:Chill", "B": "", "C": "", "D": ""})

    def test_names_are_trimmed_and_empty_ones_dropped(self):
        out = clean_scenes({"  A  ": "preset:Chill", "   ": "preset:Chill", "": ""}, self.PRESETS)
        self.assertEqual(out, {"A": "preset:Chill"})

    def test_at_most_fifty(self):
        out = clean_scenes({f"s{i}": "preset:Chill" for i in range(80)}, self.PRESETS)
        self.assertEqual(len(out), 50)

    def test_not_a_dict(self):
        for bad in (None, [], "x", 5):
            self.assertEqual(clean_scenes(bad, self.PRESETS), {})

    def test_non_text_names_are_skipped(self):
        self.assertEqual(clean_scenes({1: "preset:Chill"}, self.PRESETS), {})


class TheSetting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.json"
        self.addCleanup(self.tmp.cleanup)

    def test_the_default_is_nothing(self):
        self.assertEqual(Config(self.path)["settings"]["obs_scenes"], {})

    def test_cleaned_on_load(self):
        self.path.write_text(json.dumps({"settings": {"obs_scenes": {" Gameplay ": "preset:Gaming", "X": "preset:Nope"}}}),
                             encoding="utf-8")
        self.assertEqual(Config(self.path)["settings"]["obs_scenes"], {"Gameplay": "preset:Gaming", "X": ""})

    def test_junk_on_load(self):
        self.path.write_text(json.dumps({"settings": {"obs_scenes": "junk"}}), encoding="utf-8")
        self.assertEqual(Config(self.path)["settings"]["obs_scenes"], {})


class WithManager(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.m = DeviceManager(Config(Path(self.tmp.name) / "config.json"))
        self.api = Api(SimpleNamespace(config=self.m.config, manager=self.m))

    def tearDown(self):
        self.m._stop.set()
        self.tmp.cleanup()

    def test_saving_cleans(self):
        name = self.m.preset_names()[0]
        r = self.api.obs_set_scenes({" Gameplay ": f"preset:{name}", "Other": "preset:Nope"})
        self.assertTrue(r["ok"])
        self.assertEqual(self.m.config["settings"]["obs_scenes"], {"Gameplay": f"preset:{name}", "Other": ""})

    def test_not_a_dict_is_refused(self):
        self.assertFalse(self.api.obs_set_scenes("x")["ok"])

    def test_the_general_setting_call_does_not_take_it(self):
        self.assertFalse(self.api.set_setting("obs_scenes", {"A": "preset:Chill"})["ok"])
        self.assertEqual(self.m.config["settings"]["obs_scenes"], {})

    def test_renaming_a_preset_follows(self):
        old = self.m.preset_names()[0]
        self.api.obs_set_scenes({"Gameplay": f"preset:{old}"})
        self.m.rename_preset(old, "Renamed look")
        self.assertEqual(self.m.config["settings"]["obs_scenes"], {"Gameplay": "preset:Renamed look"})

    def test_the_window_gets_the_scenes_and_settings(self):
        d = self.m.live_status()
        self.assertEqual((d["obs"]["scene"], d["obs"]["scenes"]), ("", []))

    def test_the_loop_asks_for_the_scene_only_with_a_look_chosen(self):
        from glowstage import calls
        from tests.test_calls import FakeStop
        seen = []

        def run():
            a = Automations(self.m)
            a._stop = FakeStop(2)
            with mock.patch.object(calls, "in_use", return_value={}), \
                    mock.patch.object(Automations, "step", lambda s, *args, **kw: seen.append(kw)):
                a._run()

        with mock.patch.object(self.m.obs, "scene_look", return_value="preset:Chill") as asked:
            run()
            self.assertFalse(asked.called)                  # no scene has a look yet
            self.m.config["settings"]["obs_scenes"] = {"Gameplay": "preset:Chill"}
            run()
            self.assertTrue(asked.called)
        self.assertEqual({k["scene"] for k in seen[:2]}, {""})
        self.assertEqual({k["scene"] for k in seen[2:]}, {"preset:Chill"})


class TheRule(unittest.TestCase):
    def setUp(self):
        self.m = FakeManager()
        self.s = self.m.config.data["settings"]
        self.s["obs_scenes"] = {"Gameplay": "preset:Gaming", "Starting soon": "preset:Focus", "Chat": ""}
        self.a = Automations(self.m)
        self.t = 0

    def run_for(self, seconds, scene="", live=False):
        for _ in range(seconds):
            self.a.step(self.t, self.a.rules(), None, 0.0, False, frozenset(), False, live=live, scene=scene)
            self.t += 1

    def color(self):
        return self.m.look["lamp"].get("color")

    def test_the_rule_is_there_first_and_only_with_a_look(self):
        self.assertEqual(next(iter(self.a.rules())), "scene")
        self.assertTrue(self.a.rules()["scene"])
        self.s["obs_scenes"] = {"Chat": ""}
        self.assertFalse(self.a.rules()["scene"])
        self.assertEqual(automations_rules()[0], "scene")

    def test_the_scene_look_comes_after_a_moment_and_goes_back_afterwards(self):
        self.run_for(1, "preset:Gaming")
        self.assertEqual(self.color(), "#ffffff")
        self.run_for(2, "preset:Gaming")
        self.assertEqual(self.color(), "#3a00ff")
        self.assertEqual(self.a.active, "scene")
        self.run_for(2, "")
        self.assertEqual(self.color(), "#3a00ff")           # a moment of nothing isn't the end
        self.run_for(3, "")
        self.assertEqual(self.color(), "#ffffff")
        self.assertIsNone(self.a.active)
        self.assertEqual(self.s["active_preset"], "Mine")

    def test_the_next_scene_has_its_own_look_and_the_first_look_is_remembered(self):
        self.run_for(4, "preset:Gaming")
        self.assertEqual(self.color(), "#3a00ff")
        self.run_for(4, "preset:Focus")
        self.assertEqual(self.color(), "#eaf1ff")
        self.assertEqual(self.a.active, "scene")
        self.run_for(5, "")
        self.assertEqual(self.color(), "#ffffff")           # back to how it was before any scene
        self.assertEqual(self.s["active_preset"], "Mine")

    def test_a_scene_look_wins_over_the_on_air_look(self):
        self.s["auto_live"] = "preset:Focus"
        self.run_for(4, "preset:Gaming", live=True)
        self.assertEqual(self.color(), "#3a00ff")
        self.assertEqual(self.a.active, "scene")

    def test_a_scene_with_nothing_leaves_the_on_air_look(self):
        self.s["auto_live"] = "preset:Focus"
        self.run_for(4, "preset:Gaming", live=True)
        self.run_for(4, "", live=True)                       # switched to "Chat", still streaming
        self.assertEqual(self.a.active, "live")
        self.assertEqual(self.color(), "#eaf1ff")
        self.run_for(5, "", live=False)
        self.assertEqual(self.color(), "#ffffff")
        self.assertIsNone(self.a.active)

    def test_the_scene_look_works_without_streaming(self):
        self.run_for(4, "preset:Gaming", live=False)
        self.assertEqual(self.a.active, "scene")

    def test_a_scene_look_that_was_deleted_does_nothing(self):
        self.run_for(5, "preset:Gone")
        self.assertIsNone(self.a.active)
        self.assertEqual(self.color(), "#ffffff")

    def test_a_change_by_hand_is_left_alone_until_the_scene_look_is_over(self):
        self.run_for(4, "preset:Gaming")
        self.m.look = {"lamp": {"on": True, "mode": "color", "color": "#123456"}}
        self.run_for(10, "preset:Gaming")
        self.run_for(4, "preset:Focus")                      # another scene: still your hands
        self.assertEqual(self.color(), "#123456")
        self.assertIsNone(self.a.active)
        self.run_for(5, "")
        self.run_for(4, "preset:Focus")                      # the next time is a new chance
        self.assertEqual(self.color(), "#eaf1ff")

    def test_a_pause_puts_the_lights_back_and_resuming_brings_the_look_again(self):
        self.run_for(4, "preset:Gaming")
        self.s["auto_paused_until"] = 4e12
        self.run_for(2, "preset:Gaming")
        self.assertEqual(self.color(), "#ffffff")
        self.assertIsNone(self.a.active)
        self.s["auto_paused_until"] = 0
        self.run_for(2, "preset:Gaming")
        self.assertEqual(self.color(), "#3a00ff")

    def test_lights_that_are_off_stay_off(self):
        self.m.look = {"lamp": {"on": False, "mode": "color", "color": "#ffffff"}}
        self.run_for(5, "preset:Gaming")
        self.assertIsNone(self.a.active)

    def test_release_puts_the_lights_back(self):
        self.run_for(4, "preset:Gaming")
        self.a.release()
        self.assertEqual(self.color(), "#ffffff")
        self.assertIsNone(self.a.active)

    def test_everything_off_forgets_it(self):
        self.run_for(4, "preset:Gaming")
        self.s["obs_scenes"] = {}
        self.run_for(1, "")
        self.assertIsNone(self.a.active)
        self.assertEqual(self.a._scene, "")

    def test_the_settle_times_are_short_but_not_nothing(self):
        from glowstage import automations
        self.assertEqual((automations.SCENE_ON, automations.SCENE_OFF), (1.0, 3.0))


def automations_rules():
    from glowstage import automations
    return automations.RULES


class Lines(unittest.TestCase):
    def manager(self, active, name):
        return SimpleNamespace(
            automations=SimpleNamespace(active=active, paused_until=lambda: 0.0),
            focus=SimpleNamespace(active=False), breathe=SimpleNamespace(active=False),
            sleep=SimpleNamespace(active=False), night=SimpleNamespace(applied=None),
            devices={}, visible_ids=lambda: [], openrgb=SimpleNamespace(status=""),
            obs=SimpleNamespace(scene=lambda: name))

    def test_the_tooltip_names_the_scene(self):
        self.assertEqual(tray.tray_lines(self.manager("scene", "Gameplay")), ["Your look for the OBS scene Gameplay"])

    def test_without_a_name(self):
        self.assertEqual(tray.tray_lines(self.manager("scene", "")), ["Your OBS scene look"])


if __name__ == "__main__":
    unittest.main()
