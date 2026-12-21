"""A light's tile on Home shows the padlock only while the light is left alone (so the status line keeps its room),
and "Leave alone" is a button in the light's own panel. The status line wraps instead of ending in an ellipsis."""
import json
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "glowstage" / "ui"
APP = (UI / "app.js").read_text(encoding="utf-8")
CSS = (UI / "style.css").read_text(encoding="utf-8")
HTML = (UI / "index.html").read_text(encoding="utf-8")
NODE = r"C:\Program Files\nodejs\node.exe"
LIGHT = {"id": "corsair:core", "name": "Commander Core"}


def run(locked):
    out = subprocess.run([NODE, str(ROOT / "tests" / "tile_lock_runner.js")], input=json.dumps({"locked": locked, "light": LIGHT}),
                         capture_output=True, text=True, timeout=60, check=True)
    return json.loads(out.stdout)


@unittest.skipUnless(Path(NODE).exists(), "Node is not installed here")
class TileLock(unittest.TestCase):
    def test_no_lock_button_on_a_light_that_is_not_left_alone(self):
        r = run([])["tile"]
        self.assertTrue(r["hidden"])

    def test_a_lock_button_on_a_light_that_is_left_alone(self):
        r = run([LIGHT["id"]])["tile"]
        self.assertFalse(r["hidden"])
        self.assertEqual(r["pressed"], "true")
        self.assertEqual(r["label"], "Commander Core is left alone: click to let Glowstage change it")
        self.assertIn("click to let Glowstage change it", r["title"])

    def test_the_panel_has_a_leave_alone_control_with_its_state(self):
        off, on = run([])["sheet"], run([LIGHT["id"]])["sheet"]
        self.assertFalse(off["hidden"])
        self.assertEqual((off["pressed"], off["on"], off["icon"]), ("false", False, "#i-unlock"))
        self.assertEqual(off["label"], "Leave Commander Core alone")
        self.assertEqual((on["pressed"], on["on"], on["icon"]), ("true", True, "#i-lock"))
        self.assertEqual(on["label"], "Let Glowstage change Commander Core again")


class Wiring(unittest.TestCase):
    def test_the_tile_starts_without_a_visible_lock_and_the_old_badge_is_gone(self):
        tile = APP[APP.index("function makeTile("):APP.index("/** Leave a light alone")]
        self.assertRegex(tile, r'class: "tile-lock", type: "button", hidden: true')
        self.assertNotIn("tile-badge", APP + CSS)
        self.assertNotIn("tile-line", APP + CSS)

    def test_the_tile_paints_the_lock_and_the_panel_button_uses_the_same_call(self):
        self.assertIn('paintLock($(".tile-lock", node), d);', APP)
        self.assertIn('$("#sheet-lock").addEventListener("click", () => { if (S.selected && S.selected.length === 1) toggleLock(S.selected[0]); });', APP)
        self.assertIn('callRaw("set_locked", id, want)', APP[APP.index("async function toggleLock("):])

    def test_the_panel_button_sits_in_the_header_area_with_icon_and_text(self):
        head = HTML[HTML.index('<aside id="sheet"'):HTML.index('<div class="tabs"')]
        self.assertRegex(head, r'<button id="sheet-lock"[^>]*aria-pressed="false"[^>]*><svg[^>]*><use href="#i-unlock"/></svg><span>Leave alone</span></button>')

    def test_the_status_line_wraps_instead_of_an_ellipsis(self):
        rule = re.search(r"^\.tile-meta \{([^}]*)\}", CSS, re.M).group(1)
        self.assertNotIn("nowrap", rule)
        self.assertNotIn("ellipsis", rule)
        self.assertIn("overflow-wrap: break-word", rule)

    def test_the_lock_is_still_drawn_in_the_contrast_themes(self):
        forced = CSS[CSS.index("@media (forced-colors"):]
        self.assertIn(".tile-lock, .sheet-lock.is-on", forced)
        self.assertIn(".tile-lock:hover", forced)


if __name__ == "__main__":
    unittest.main()
