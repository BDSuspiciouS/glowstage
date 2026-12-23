"""One list of what changed with the way back in it: the log entry a remembered change made carries that Undo step's
id ("step"), as long as Undo can still go back to before it. Never on anybody else's change, never twice."""
import threading
import unittest
from types import SimpleNamespace

from glowstage.api import Api
from glowstage.commandline import Command, run
from glowstage.hotkeys import Hotkeys
from glowstage.manager import UNDO_STEPS
from glowstage.mqtt import HomeAssistant
from glowstage.remote import Remote
from tests.test_why_changed import Base


class Steps(Base):
    def setUp(self):
        super().setUp()
        self.api = Api(self.app)

    def ids(self):
        """The live steps, newest first."""
        return [s["id"] for s in self.m.undo_history()["steps"]]

    def linked(self):
        """The list, newest first: what, and the step of it (None: no way back)."""
        return [(c["what"], c.get("step")) for c in self.m.change_log()]

    def color(self, value):
        self.api.update(None, {"mode": "color", "color": value})

    def test_a_remembered_change_carries_its_step(self):
        self.api.apply_preset("Warm white")
        self.assertEqual(self.linked(), [("Preset Warm white", self.ids()[0])])

    def test_a_change_that_is_not_remembered_has_none(self):
        self.api.apply_preset("Warm white")
        step = self.ids()[0]
        self.api.update(None, {"brightness": 7})
        self.assertEqual(self.linked()[0][1], None)
        self.assertEqual(self.linked()[1], ("Preset Warm white", step))

    def test_a_drag_is_one_entry_and_one_step(self):
        self.api.apply_preset("Warm white")
        for value in ("#110000", "#220000", "#330000"):
            self.color(value)
        steps = self.ids()
        self.assertEqual(len(steps), 2)                     # (the drag, and the preset before it)
        self.assertEqual([step for _, step in self.linked()], steps)

    def test_a_refused_change_leaves_nothing_for_the_next_one(self):
        with self.m.cause("Phone"):
            with self.assertRaises(ValueError):
                with self.m.remembered("Focus timer"):
                    raise ValueError("no light on")
            self.m.update(None, {"brightness": 11})
        self.assertEqual(self.linked(), [("Brightness 11%", None)])
        self.assertEqual(self.ids(), [])

    def test_a_change_that_changed_nothing_does_not_hand_its_step_to_the_next_call(self):
        self.api.apply_preset("Warm white")
        self.api.apply_preset("Warm white")          # (remembered, and nothing to log)
        self.api.update(None, {"brightness": 7})
        self.assertIsNone(self.linked()[0][1])

    def test_another_thread_never_gets_it(self):
        def schedule():
            with self.m.cause("Schedule 19:00"):
                self.m.update(None, {"brightness": 12})

        with self.m.cause("You, in the window"):
            self.m.remember("Color")
            other = threading.Thread(target=schedule)       # (fires between the remember and the change)
            other.start()
            other.join(5)
            self.m.update(None, {"color": "#00ff00"})
        step = self.ids()[0]
        self.assertEqual([(c["by"], c.get("step")) for c in self.m.change_log()],
                         [("You, in the window", step), ("Schedule 19:00", None)])

    def test_many_threads_at_once_each_get_their_own(self):
        start = threading.Barrier(6)

        def one(n):
            start.wait(5)
            with self.m.cause(f"Source {n}"):
                self.m.remember(f"Step {n}")
                self.m.update(None, {"mode": "color", "color": f"#00{n:02x}00"})

        threads = [threading.Thread(target=one, args=(n,)) for n in range(1, 7)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(5)
        words = {s["id"]: s["what"] for s in self.m.undo_history()["steps"]}
        for c in self.m.change_log():
            if "step" in c:
                self.assertEqual(words[c["step"]], f"Step {c['by'].split()[1]}")

    def test_a_note_with_its_own_cause_is_not_the_change(self):
        with self.m.cause("You, in the window"):
            self.m.remember("Color")
            self.m.note_change("Night limit: 30%", "Night limit")
            self.m.update(None, {"color": "#00ff00"})
        self.assertEqual([(c["by"], "step" in c) for c in self.m.change_log()],
                         [("You, in the window", True), ("Night limit", False)])

    def test_a_pulse_in_between_is_no_step_and_does_not_take_it(self):
        with self.m.cause("You, in the window"):
            self.m.remember("Color")
            self.m.note("Discord wants your attention", "Program flash", ["desk"])
            self.m.update(None, {"color": "#00ff00"})
        self.assertEqual([(c.get("kind"), "step" in c) for c in self.m.change_log()], [(None, True), ("pulse", False)])

    def test_only_the_first_of_several_entries(self):
        with self.m.cause("Command line"):
            self.m.remember("All off and dim")
            self.m.update(None, {"brightness": 9})
            self.m.update(None, {"on": False})
        self.assertEqual([step for _, step in self.linked()], [None, self.ids()[0]])

    def test_a_cause_inside_the_cause_still_belongs_to_it(self):
        with self.m.cause("You, in the window"):
            self.m.remember("Focus timer")
            with self.m.cause("Focus timer"):
                self.m.update(None, {"color": "#00ff00"})
        self.assertEqual(self.linked()[0][1], self.ids()[0])

    def test_outside_a_cause_nothing_is_linked(self):
        self.m.remember("Color")
        self.m.update(None, {"color": "#00ff00"})
        self.assertIsNone(self.linked()[0][1])
        self.assertEqual(len(self.ids()), 1)        # (the step is there: the window gives it a row of its own)

    def test_undo_takes_the_button_away_and_redo_gives_it_back(self):
        self.color("#110000")
        self.api.apply_preset("Warm white")
        second, first = self.ids()
        self.api.undo()
        self.assertEqual([(w, s) for w, s in self.linked() if s], [("Color on all lights", first)])
        self.assertEqual(self.linked()[0], ("Undo", None))
        self.api.redo()
        self.assertEqual(self.linked()[0], ("Redo", None))
        self.assertEqual([s for _, s in self.linked() if s], [second, first])

    def test_a_step_that_is_no_longer_kept_has_no_button(self):
        for n in range(UNDO_STEPS + 2):
            with self.m.cause(f"Source {n}"):
                self.m.remember(f"Step {n}")
                self.m.update(None, {"mode": "color", "color": f"#0000{n + 2:02x}"})
        got = [c.get("step") for c in self.m.change_log()]
        self.assertEqual([s for s in got if s], self.ids())
        self.assertEqual(got[-2:], [None, None])

    def test_a_step_before_which_nothing_differs_has_no_button(self):
        self.color("#110000")
        self.color("#000001")           # (by hand back to how it was: Undo has nothing to do for the newest step)
        self.color("#000001")
        live = self.ids()
        self.assertTrue(all(s in live for _, s in self.linked() if s))

    def test_home_and_the_phone_hear_nothing_of_it(self):
        self.api.apply_preset("Warm white")
        self.assertIn("step", self.api.change_log()["result"][0])
        self.assertNotIn("step", self.m.last_change())
        phone = Remote(self.m, self.config, host="127.0.0.1").changes()["changes"]
        self.assertEqual([sorted(c) for c in phone], [["at", "by", "what"]])

    def test_a_hotkey_and_the_command_line(self):
        Hotkeys(self.m)._pressed("lights")
        self.assertEqual(self.linked()[0], ("All off", self.ids()[0]))
        run(self.m, Command(power="on", color="#123456"))
        self.assertEqual([s for _, s in self.linked() if s], self.ids())

    def test_home_assistant(self):
        HomeAssistant.command(SimpleNamespace(manager=self.m), None, {"state": "OFF"})
        self.assertEqual(self.linked()[0], ("All off", self.ids()[0]))


if __name__ == "__main__":
    unittest.main()
