"""A small menu (Timers, More) goes when something else takes over without a click beside it: another page, Ctrl+K, a window.
It used to stay on top of the next page. Runs the real code in Node (menu_closes_runner.js)."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

HERE = Path(__file__).parent


def after(then):
    out = subprocess.run(["node", str(HERE / "menu_closes_runner.js")], input=json.dumps({"then": then}), capture_output=True,
                         text=True, encoding="utf-8", timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class MenuCloses(unittest.TestCase):
    def closed(self, got):
        self.assertTrue(got["was"])
        self.assertEqual((got["open"], got["shown"], got["expanded"], got["listening"]), (False, False, "false", 0))

    def test_another_page(self):
        self.closed(after("page"))

    def test_search_and_the_focus_comes_back_to_the_menus_button(self):
        got = after("search")
        self.closed(got)
        self.assertEqual((got["focus"], got["back"]), ("search", "the menu's button"))

    def test_a_window_that_takes_the_focus_keeps_it(self):
        got = after("window")
        self.closed(got)
        self.assertEqual(got["focus"], "the window")

    def test_moving_inside_the_menu_keeps_it_open(self):
        got = after("inside")
        self.assertEqual((got["open"], got["shown"], got["expanded"]), (True, True, "true"))


if __name__ == "__main__":
    unittest.main()
