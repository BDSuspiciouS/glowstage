"""Presets header: the Find field, Save current as preset and one More button with a menu (Take turns, From a
picture, Import Hue scenes with a Hue bridge, Add from a code). The four old buttons stay as unseen buttons with their
ids, so Ctrl+K, the What's new card, the tour and the jumps still press the same handlers. The code is cut out of
glowstage/ui/app.js and run with Node (tests/presets_more_runner.js); the rest is read as text."""

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
UI = ROOT / "glowstage" / "ui"
RUNNER = Path(__file__).parent / "presets_more_runner.js"
HTML = (UI / "index.html").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
IDS = ["take-turns", "from-picture", "hue-scenes", "from-code"]


def run(hue, open_menu=False):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps({"hue": hue, "open": open_menu}),
                         capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def header():
    m = re.search(r'<div class="head-actions">(.*?)\n        </div>\n      </header>', HTML[HTML.index('id="page-presets"'):], re.S)
    return m.group(1)


class Header(unittest.TestCase):
    def test_find_more_and_save_show(self):
        seen = re.sub(r'<div id="preset-more-buttons" hidden>.*?</div>', "", header(), flags=re.S)
        self.assertEqual(re.findall(r'<(?:button|input) id="([\w-]+)"', seen), ["preset-find-input", "presets-more", "save-preset"])

    def test_the_old_buttons_are_still_there_with_their_ids_and_handlers(self):
        box = re.search(r'<div id="preset-more-buttons" hidden>(.*?)</div>', header(), re.S).group(1)
        self.assertEqual(re.findall(r'<button id="([\w-]+)"', box), IDS)
        self.assertRegex(box, r'<button id="hue-scenes"[^>]* hidden')
        for ident, handler in zip(IDS, ["openCycle", "fromPicture", "openHueScenes", "openFromCode"]):
            self.assertIn(f'$("#{ident}").addEventListener("click", {handler})', APP)

    def test_the_more_button_is_a_menu_button(self):
        tag = re.search(r'<button id="presets-more"[^>]*>', HTML).group(0)
        for part in ('aria-haspopup="menu"', 'aria-expanded="false"'):
            self.assertIn(part, tag)
        self.assertIn(">More</button>", HTML[HTML.index('id="presets-more"'):][:400])

    def test_it_is_the_menu_of_the_timers_button(self):
        self.assertIn('openActionMenu(btn, presetMoreItems(), "More ways to add a preset")', APP)
        self.assertIn('role: "menu"', SETUP)
        self.assertIn('role: "menuitem"', SETUP)
        self.assertIn('e.key === "Escape"', SETUP)
        self.assertIn('$("#presets-more").addEventListener("click", togglePresetsMenu)', APP)
        self.assertIn('e.key === "ArrowDown"', APP[APP.index('$("#presets-more").addEventListener("keydown"'):][:200])

    def test_the_jumps_to_a_hidden_button_land_on_the_more_button(self):
        self.assertIn('el.closest("#preset-more-buttons")) el = $("#presets-more")', APP)

    def test_show_me_opens_the_menu_at_the_item(self):
        block = APP[APP.index('where.startsWith("presets:")'):][:1200]
        self.assertIn('picture: "from-picture", turns: "take-turns"', block)
        self.assertIn("togglePresetsMenu()", block)
        self.assertIn("item.focus()", block)
        self.assertIn('"#save-preset"', block)              # (anything else lands on Save)

    def test_the_hue_button_still_hides_without_a_bridge(self):
        self.assertIn('$("#hue-scenes").hidden = !(S.data.hubs || []).some(x => x.kind === "hue")', APP)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Behaviour(unittest.TestCase):
    def test_the_menu_lists_four_with_a_bridge(self):
        r = run(True)
        self.assertEqual([i["text"] for i in r["items"]], ["Take turns", "From a picture", "Import Hue scenes", "Add from a code"])
        self.assertEqual([i["icon"] for i in r["items"]], ["presets", "palette", "bulb", "plus"])
        for i in r["items"]:
            self.assertEqual(i["label"], i["text"])
            self.assertTrue(i["hint"])
            self.assertFalse(i["hint"].endswith("!"))

    def test_the_menu_has_no_hue_item_without_a_bridge(self):
        r = run(False)
        self.assertEqual([i["text"] for i in r["items"]], ["Take turns", "From a picture", "Add from a code"])

    def test_each_item_presses_the_old_button(self):
        self.assertEqual(run(True)["clicks"], IDS)
        self.assertEqual(run(False)["clicks"], ["take-turns", "from-picture", "from-code"])

    def test_the_button_opens_the_menu_and_a_second_press_closes_it(self):
        self.assertEqual(run(True)["toggle"], [["open", "presets-more", "More ways to add a preset", 4]])
        self.assertEqual(run(True, open_menu=True)["toggle"], [["close", True]])


if __name__ == "__main__":
    unittest.main()
