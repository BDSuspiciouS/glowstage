"""Review of the slow change into a preset (glide.py): a preset that only says "off" must not leave the
light at the 1 % the glide dimmed it to, a wake-up's "then" preset follows a rename while the sunrise
runs, and Undo in the first seconds ends the glide for the lights it had not moved yet.

Fakes and a clock the test moves, like tests/test_schedule_glide.py (whose base it uses)."""
import unittest
from types import SimpleNamespace
from unittest import mock

from glowstage import glide, wake
from tests.test_schedule_glide import Base, T0


class AnOffPresetWithoutABrightness(Base):
    def setUp(self):
        super().setUp()
        self.config.data["presets"].append({"name": "Lights out", "all": {"on": False}})

    def test_the_light_goes_off_but_keeps_its_brightness_for_the_next_time_it_is_switched_on(self):
        self.begin("Lights out")
        self.at(15 * 60)
        self.assertTrue(self.st("lamp").on)
        self.at(30 * 60)
        self.assertFalse(self.st("lamp").on)
        self.assertEqual(self.st("lamp").brightness, 80)
        self.assertEqual(self.config["states"]["lamp"]["brightness"], 80)
        self.m.update(["lamp"], {"on": True})
        self.assertEqual(self.st("lamp").brightness, 80)

    def test_a_preset_that_names_a_brightness_still_gets_it(self):
        self.config.data["presets"].append({"name": "Out low", "all": {"on": False, "brightness": 30}})
        self.begin("Out low")
        self.at(30 * 60)
        self.assertEqual((self.st("lamp").on, self.st("lamp").brightness), (False, 30))


class AWakeUpsPresetIsRenamed(Base):
    def test_the_preset_it_ends_on_follows_the_rename(self):
        clock = mock.patch.object(wake, "time", SimpleNamespace(time=lambda: T0))
        clock.start()
        self.addCleanup(clock.stop)
        self.m.update(None, {"on": False})
        self.m.wake.start(15, then="Focus")
        self.m.rename_preset("Focus", "Reading")
        self.m.wake.tick(self.m.wake.until)
        self.assertTrue(self.g.active)
        self.assertEqual(self.g.preset, "Reading")


class UndoBeforeTheFirstStep(Base):
    def test_a_light_that_has_not_moved_yet_does_not_start_gliding_after_undo(self):
        # (a glide that only fades the color and brightness: nothing has moved in the first seconds)
        before = self.m.looks()
        self.begin()
        self.at(2)
        self.assertTrue(self.m.undo())
        self.assertFalse(self.g.active)
        self.at(15 * 60)
        self.assertEqual(self.m.looks(), before)


if __name__ == "__main__":
    unittest.main()
