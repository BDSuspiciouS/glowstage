import unittest
from types import SimpleNamespace

from glowstage.app import App
from glowstage.tray import TIP_MAX, tooltip
from tests.test_undo import Base


def units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


class Tooltip(unittest.TestCase):
    def test_emoji_count_double_for_windows(self):
        # 127 characters can be 150 units: pystray then raises "string too long" and the icon never updates
        text = tooltip("Glowstage — 3 of 3 lights on", ["\U0001F3AE" * 45, "a" * 20])
        self.assertLessEqual(units(text), TIP_MAX)
        self.assertIn("\U0001F3AE", text)

    def test_a_long_title_is_cut_without_splitting_an_emoji(self):
        text = tooltip("\U0001F3AE" * 100, [])
        self.assertLessEqual(units(text), TIP_MAX)
        text.encode("utf-16-le")           # (no half emoji: this would raise)

    def test_plain_text_still_fills_up_to_127(self):
        text = tooltip("t" * 100, ["a" * 26, "b"])
        self.assertEqual(len(text), 127)
        self.assertNotIn("b", text)


class MenuSignature(Base):
    """app.py rebuilds the tray menu when this changes: it must cover what the menu shows."""

    def setUp(self):
        super().setUp()
        self.refreshed = 0
        tray = SimpleNamespace(refresh_look=lambda: None, refresh=self._refresh)
        self.app = SimpleNamespace(hotkeys=SimpleNamespace(sync=lambda wait=False: None), tray=tray,
                                   manager=self.m, config=self.m.config, _preset_names=None)
        self.m.create_group("Desk", ["desk"])
        self.change()

    def _refresh(self):
        self.refreshed += 1

    def change(self) -> bool:
        before = self.refreshed
        App._on_change(self.app)
        return self.refreshed > before

    def test_a_group_that_loses_its_last_visible_light_rebuilds_the_menu(self):
        self.m.set_hidden("desk", True)
        self.assertTrue(self.change())

    def test_a_group_that_gets_a_light_back_rebuilds_the_menu(self):
        self.m.set_hidden("desk", True)
        self.change()
        self.m.set_hidden("desk", False)
        self.assertTrue(self.change())

    def test_nothing_changed_nothing_rebuilt(self):
        self.assertFalse(self.change())


if __name__ == "__main__":
    unittest.main()
