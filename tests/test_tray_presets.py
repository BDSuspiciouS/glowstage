"""The tray's Presets menu: the presets you used last on top, then the groups of the Presets page as submenus (small sets flat),
and the recent list the manager keeps (what you apply yourself counts, what runs by itself doesn't)."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pystray import Menu

from glowstage.config import DEFAULTS
from glowstage.tray import FLAT_PRESETS, Tray, preset_group
from tests.test_tray_menu import Groups

APP = (Path(__file__).resolve().parent.parent / "glowstage" / "ui" / "app.js").read_text(encoding="utf-8")


class Base(Groups):
    def setUp(self):
        super().setUp()
        # (the made-up presets here stand for the app's own, so they are grouped by what they do, not as yours)
        stand_ins = {f"P{i:02d}" for i in range(100)} | {"Rock & Roll"}
        patcher = mock.patch("glowstage.config.SHIPPED_NAMES", frozenset(stand_ins))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.m.config["presets"].clear()
        self.m.config["settings"]["recent_presets"] = []

    def add(self, count, music=()):
        for i in range(count):
            name = f"P{i:02d}"
            look = {"mode": "effect", "effect": "music_vu", "color": "#ff0000"} if name in music \
                else {"mode": "color", "color": "#ff0000"}
            self.m.config["presets"].append({"name": name, "all": look})

    def menu(self):
        tray = Tray.__new__(Tray)           # (never a real icon)
        tray.app = SimpleNamespace(manager=self.m, config=self.m.config, show_window=lambda: None, show_window_soon=lambda: None)
        item = next(i for i in tray._items() if getattr(i, "text", None) == "Presets")
        return list(item.submenu.items)

    @staticmethod
    def texts(items):
        return ["|" if i is Menu.SEPARATOR else str(i.text) for i in items]


class Grouping(Base):
    def test_the_rule_is_the_one_of_the_presets_page(self):
        self.assertIn('const isMusicPreset = p => (p.effects || []).some(e => e.startsWith("music_"));', APP)
        self.assertIn('return [["Yours", "spark", presets.filter(p => p.yours)],', APP)
        self.assertIn('["Lighting", "palette", presets.filter(p => !p.yours && !isMusicPreset(p))],', APP)
        self.assertIn('["Moves to the music", "music", presets.filter(p => !p.yours && isMusicPreset(p))]];', APP)
        self.assertEqual(preset_group({"effects": ["music_vu"], "yours": True}), "Yours")
        for effects in ([], ["rainbow"], ["music_vu"], ["rainbow", "music_spectrum"], ["musical_box"]):
            js = any(e.startswith("music_") for e in effects)        # (what app.js computes)
            self.assertEqual(preset_group({"effects": effects}), "Moves to the music" if js else "Lighting")

    def test_your_own_are_the_first_submenu_and_in_no_other(self):
        self.add(12, music={"P02"})
        self.m.config["presets"].append({"name": "Mine", "states": {}})
        items = self.menu()
        self.assertEqual(self.texts(items), ["Yours (1)", "Lighting (11)", "Moves to the music (1)"])
        self.assertEqual(self.texts(items[0].submenu.items), ["Mine"])
        self.assertNotIn("Mine", self.texts(items[1].submenu.items))

    def test_small_sets_are_one_flat_list(self):
        self.add(FLAT_PRESETS, music={"P01"})
        self.m.config["settings"]["recent_presets"] = ["P03"]
        items = self.menu()
        self.assertEqual(self.texts(items), [f"P{i:02d}" for i in range(FLAT_PRESETS)])
        self.assertTrue(all(i.submenu is None for i in items))

    def test_one_group_is_flat_too(self):
        self.add(12)
        self.assertEqual(self.texts(self.menu()), [f"P{i:02d}" for i in range(12)])

    def test_big_sets_show_recent_then_groups(self):
        self.add(12, music={"P02", "P05"})
        self.m.config["settings"]["recent_presets"] = ["P05", "P00"]
        items = self.menu()
        self.assertEqual(self.texts(items), ["P05", "P00", "|", "Lighting (10)", "Moves to the music (2)"])
        self.assertEqual(self.texts(items[4].submenu.items), ["P02", "P05"])
        self.assertEqual(self.texts(items[3].submenu.items), [f"P{i:02d}" for i in range(12) if i not in (2, 5)])

    def test_no_recent_means_no_separator(self):
        self.add(12, music={"P02"})
        self.assertEqual(self.texts(self.menu()), ["Lighting (11)", "Moves to the music (1)"])

    def test_recent_is_at_most_six_and_drops_names_that_are_gone(self):
        self.add(20, music={"P02"})
        self.m.config["settings"]["recent_presets"] = ["Gone", "P09", "P08", "P07", "P06", "P05", "P04", "P03", "P02"]
        texts = self.texts(self.menu())
        self.assertEqual(texts[:texts.index("|")], ["P09", "P08", "P07", "P06", "P05", "P04"])

    def test_the_active_one_is_checked_in_both_places(self):
        self.add(12, music={"P02"})
        self.m.config["settings"]["recent_presets"] = ["P02", "P01"]
        self.m.config["settings"]["active_preset"] = "P02"
        items = self.menu()
        self.assertTrue(items[0].checked and not items[1].checked)
        self.assertTrue(items[4].submenu.items[0].checked)
        self.assertFalse(any(i.checked for i in items[3].submenu.items))

    def test_an_ampersand_stays_escaped_in_both_places(self):
        self.add(12, music={"P02"})
        self.m.config["presets"][2]["name"] = "Rock & Roll"
        self.m.config["settings"]["recent_presets"] = ["Rock & Roll"]
        items = self.menu()
        self.assertEqual(str(items[0].text), "Rock && Roll")
        self.assertIn("Rock && Roll", self.texts(items[2].submenu.items) + self.texts(items[3].submenu.items))

    def test_every_item_applies_its_preset_as_the_tray(self):
        self.add(12, music={"P02"})
        self.m.config["settings"]["recent_presets"] = ["P05"]
        items = self.menu()
        for item, want in ((items[0], "P05"), (items[2].submenu.items[0], "P00"), (items[3].submenu.items[0], "P02")):
            item(None)
            self.assertEqual(self.m.config["settings"]["active_preset"], want)
            self.assertEqual(self.m.config["settings"]["recent_presets"][0], want)    # (noted, so it ran as "Tray")


class Recent(Base):
    def test_what_you_apply_is_noted_newest_first(self):
        self.add(10)
        for cause in ("Tray", "You, in the window", "Hotkey", "Phone", "Command line"):
            self.m.config["settings"]["recent_presets"] = []
            with self.m.cause(cause):
                self.m.apply_preset("P01")
                self.m.apply_preset("P02")
                self.m.apply_preset("P01")
            self.assertEqual(self.m.config["settings"]["recent_presets"], ["P01", "P02"], cause)

    def test_only_six_are_kept(self):
        self.add(10)
        with self.m.cause("Tray"):
            for i in range(9):
                self.m.apply_preset(f"P{i:02d}")
        self.assertEqual(self.m.config["settings"]["recent_presets"], ["P08", "P07", "P06", "P05", "P04", "P03"])

    def test_schedules_automatic_looks_and_turns_are_not_you(self):
        self.add(3)
        for cause in ("Schedule 23:00", "Presets in turn", "Focus timer", "Home Assistant", ""):
            with self.m.cause(cause):
                self.m.apply_preset("P01")
        self.assertEqual(self.m.config["settings"]["recent_presets"], [])

    def test_a_rename_is_followed_and_a_delete_drops_the_name(self):
        self.add(4)
        with self.m.cause("Tray"):
            for n in ("P00", "P01", "P02"):
                self.m.apply_preset(n)
        self.m.rename_preset("P01", "Cozy")
        self.assertEqual(self.m.config["settings"]["recent_presets"], ["P02", "Cozy", "P00"])
        self.m.delete_preset("P02")
        self.assertEqual(self.m.config["settings"]["recent_presets"], ["Cozy", "P00"])

    def test_the_list_is_a_saved_setting(self):
        self.assertEqual(DEFAULTS["settings"]["recent_presets"], [])


if __name__ == "__main__":
    unittest.main()
