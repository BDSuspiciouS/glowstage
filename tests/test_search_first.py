"""The search box (Ctrl+K) gives the right answer first: half a word offers what it starts, extra words come after
names, the empty box is short groups with headings, and each row says what it is. The box itself (cut out of
glowstage/ui/app.js, with the real commands.js) runs with Node against a small stand-in for the page."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "search_first_runner.js"
CSS = (UI / "style.css").read_text(encoding="utf-8")

PRESETS = ["Cozy", "Movie", "Late night", "Gaming", "Focus", "Warm white", "Reading"]
EFFECTS = [("rainbow", "Rainbow wave", "animation"), ("fire", "Fire", "animation"), ("ocean", "Ocean", "animation"),
           ("music_party", "Party", "music"), ("colorwave", "Color wave", "animation")]


def data(**extra):
    d = {"presets": [{"name": n} for n in PRESETS], "groups": [{"name": "Desk", "ids": ["a"]}],
         "effects": [{"id": i, "name": n, "group": g} for i, n, g in EFFECTS],
         "settings": {"recent_presets": ["Movie", "Gone", "Focus", "Cozy", "Reading", "Gaming"]}}
    d.update(extra)
    return d


def lights(on=True):
    return [{"id": "a", "name": "Keyboard", "group": "pc", "online": True, "state": {"on": on, "brightness": 80}}]


def run(steps=(), d=None, on=True, page="home", lamps=None):
    given = {"data": d or data(), "lights": lamps or lights(on), "page": page, "steps": list(steps)}
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(given), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def typed(text, **kw):
    return run([{"type": text}], **kw)[1]["rows"]


def levels(rows):
    return [int(r["name"].split()[1].rstrip("%")) for r in rows if r["name"].startswith("Brightness ")]


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class HalfAWord(unittest.TestCase):
    def test_bright_offers_the_brightness_first_high_first(self):
        for text in ("bri", "brig", "bright", "brightness", "my brightness"):
            with self.subTest(text=text):
                rows = typed(text)
                self.assertEqual(rows[0]["name"], "Brightness 100% for every light that's on")
                self.assertEqual(levels(rows), [100, 50, 25])
                self.assertNotEqual(rows[0]["name"], "Change keys")

    def test_brighter_keeps_what_it_already_meant_first(self):
        rows = typed("brighter")
        self.assertEqual(rows[0]["name"], "Make every light that's on brighter")
        self.assertEqual(levels(rows), [100, 50, 25])

    def test_dim_offers_low_values_first(self):
        for text, first in (("dim", "Dim every light that's on"), ("dimmer", "Dim every light that's on"),
                            ("dimm", "Brightness 10% for every light that's on")):
            with self.subTest(text=text):
                rows = typed(text)
                self.assertEqual(rows[0]["name"], first)
                self.assertEqual(levels(rows), [10, 25, 50])

    def test_a_ready_row_does_what_the_typed_number_does(self):
        ready = run([{"type": "bright"}, {"key": "ArrowDown"}, {"key": "Enter"}])[-1]["calls"]
        said = run([{"type": "brightness 50"}, {"key": "Enter"}])[-1]["calls"]
        self.assertEqual(ready, said)
        self.assertEqual(ready[0], ["update", ["a"], {"brightness": 50}, False])

    def test_other_everyday_words(self):
        first = {"color": "Set every light to warm white", "colour": "Set every light to warm white",
                 "colors": "Set every light to warm white", "effect": "Rainbow wave on every light",
                 "effects": "Rainbow wave on every light", "warm": "Set every light to warm white",
                 "cool": "Set every light to cool white", "music": "Start the light show", "lights": "All lights off",
                 "preset": "Movie", "presets": "Movie"}
        for text, name in first.items():
            with self.subTest(text=text):
                self.assertEqual(typed(text)[0]["name"], name)
        self.assertEqual(typed("lights", on=False)[0]["name"], "All lights on")
        self.assertEqual([r["name"] for r in typed("preset")[:3]], ["Movie", "Focus", "Cozy"])

    def test_a_brand_finds_its_lights_and_where_to_add_one(self):
        d = data(drivers=[{"kind": "hue", "title": "Philips Hue"}, {"kind": "wled", "title": "WLED"}])
        lamp = {**lights()[0], "name": "Floor lamp", "kind": "hue"}
        rows = typed("hue", d=d, lamps=[lamp])
        self.assertEqual([(r["name"], r["kind"]) for r in rows[:2]], [("Floor lamp", "Light"), ("Setup: Add a light", "Page")])
        self.assertEqual(typed("wled", d=d, lamps=[lamp])[0]["name"], "Setup: Add a light")
        for word in ("openrgb", "razer", "steelseries"):
            with self.subTest(word=word):
                self.assertEqual(typed(word, d=d)[0]["name"], "Setup: PC lighting")

    def test_a_light_comes_before_what_you_can_do_with_its_look(self):
        lamps = [{**lights()[0], "id": i, "name": n} for i, n in (("a", "Floor lamp"), ("b", "Bedside lamp"))]
        names = [r["name"] for r in typed("lamp", lamps=lamps)]
        self.assertEqual(names[:2], ["Floor lamp", "Bedside lamp"])
        self.assertIn("Copy the look of Floor lamp to other lights", names)

    def test_commands_still_read_the_same(self):
        for text, name in (("dim 20", "Brightness 20% for every light that's on"), ("desk dim", "Dim Desk"),
                           ("50%", "Brightness 50% for every light that's on"), ("red", "Set every light to red"),
                           ("off", "All lights off")):
            with self.subTest(text=text):
                rows = typed(text)
                self.assertEqual(rows[0]["name"], name)
                self.assertEqual(len(levels(rows)), 1 if name.startswith("Brightness") else 0)
        later = typed("at 22:00 dim")
        self.assertEqual(levels(later), [])

    def test_a_preset_with_that_very_name_still_comes_first(self):
        rows = typed("bright", d=data(presets=[{"name": "Bright"}]))
        self.assertEqual((rows[0]["name"], rows[0]["kind"]), ("Bright", "Preset"))


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class ExtraWords(unittest.TestCase):
    def test_lights_before_keys_and_the_command_line(self):
        names = [r["name"] for r in typed("brightness")]
        for light in ("Night limit: keep my lights dim at night", "When you're idle: dim the lights"):
            for other in ("Change keys", "Command line options"):
                self.assertLess(names.index(light), names.index(other))

    def test_a_row_found_by_a_hidden_word_says_which(self):
        rows = {r["name"]: r for r in typed("bright")}
        self.assertEqual(rows["Change keys"]["why"], "for “brightness”")
        self.assertEqual(rows["Brightness 100% for every light that's on"]["why"], "")
        self.assertEqual({r["why"] for r in typed("night limit")}, {""})

    def test_names_come_before_extra_words(self):
        rows = typed("shortcut")
        hidden = [bool(r["why"]) for r in rows]
        self.assertEqual(hidden, sorted(hidden))


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class EmptyBox(unittest.TestCase):
    def groups(self, **kw):
        return {g["title"]: [r["name"] for r in g["rows"]] for g in run(**kw)[0]["groups"]}

    def test_three_short_groups(self):
        groups = self.groups()
        self.assertEqual(list(groups), ["Recent presets", "Do", "Go to"])
        self.assertEqual(groups["Recent presets"], ["Movie", "Focus", "Cozy", "Reading"])      # ("Gone" no longer exists)
        self.assertEqual(groups["Do"], ["All lights off", "Start the light show", "Sleep timer", "Start a focus timer"])
        self.assertEqual(groups["Go to"], ["Presets", "Light show", "Setup", "Setup: Add a light", "Setup: Schedule"])

    def test_it_follows_what_is_going_on(self):
        groups = self.groups(d=data(canUndo=True, autoPaused=True), on=False, page="setup")
        self.assertEqual(groups["Do"], ["All lights on", "Start the light show", "Sleep timer", "Undo", "Resume automatic looks"])
        self.assertEqual(groups["Go to"][:3], ["Home", "Presets", "Light show"])
        self.assertLessEqual(len(groups["Go to"]), 5)

    def test_without_presets_used_the_first_four(self):
        for recent in ([], ["Gone"]):
            with self.subTest(recent=recent):
                groups = self.groups(d=data(settings={"recent_presets": recent}))
                self.assertEqual(groups["Presets"], PRESETS[:4])
        self.assertEqual(list(self.groups(d=data(presets=[]))), ["Do", "Go to"])

    def test_headings_are_not_options_and_the_arrows_pass_them_by(self):
        start = run()[0]
        for g in start["groups"]:
            self.assertEqual(g["headRole"], "presentation")
        rows = start["rows"]
        self.assertEqual({r["role"] for r in rows}, {"option"})
        self.assertEqual(start["active"], rows[0]["id"])
        down = run([{"key": "ArrowDown"}] * len(rows))
        self.assertEqual([s["active"] for s in down[:len(rows)]], [r["id"] for r in rows])
        self.assertEqual(down[len(rows)]["active"], rows[0]["id"])       # (and round again)
        self.assertEqual(run([{"key": "ArrowUp"}])[1]["active"], rows[-1]["id"])

    def test_enter_and_escape(self):
        done = run([{"key": "Enter"}])[1]
        self.assertEqual(done["calls"], [["applyPreset", "Movie"]])
        self.assertFalse(done["open"])
        self.assertTrue(done["focusBack"])
        gone = run([{"key": "Escape"}])[1]
        self.assertEqual((gone["open"], gone["focusBack"], gone["calls"]), (False, True, []))

    def test_typing_gives_one_list_without_headings(self):
        s = run([{"type": "setup"}, {"type": ""}])
        self.assertEqual(s[1]["groups"], [])
        self.assertTrue(s[1]["rows"])
        self.assertEqual(len(s[2]["groups"]), 3)


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class Labels(unittest.TestCase):
    def test_each_row_says_what_it_is(self):
        for text, name, kind in (("red", "Set every light to red", "Action"), ("sleep timer", "Sleep timer", "Action"),
                                 ("movie", "Movie", "Preset"), ("keyboard", "Keyboard", "Light"), ("ocean", "Ocean", "Effect"),
                                 ("setup", "Setup", "Page"), ("change keys", "Change keys", "Setup · Keyboard"),
                                 ("at 22:00 cozy", None, "Schedule"), ("at 99:00 cozy", None, "Not possible")):
            with self.subTest(text=text):
                rows = typed(text)
                row = next(r for r in rows if r["name"] == name) if name else rows[0]
                self.assertEqual(row["kind"], kind)

    def test_headings_and_reasons_are_styled(self):
        for rule in (".qs-head {", ".qs-why {"):
            self.assertIn(rule, CSS)


if __name__ == "__main__":
    unittest.main()
