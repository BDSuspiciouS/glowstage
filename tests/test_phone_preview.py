"""The phone page's preview (phone-mock.js): it answers the page's requests from sample data when phone.html is opened
from a plain static server with ?mock, and it can never be on in the real phone page: Glowstage's remote doesn't serve
it, and the page only loads it without a key. Plus the countdown polish on Home and the phone."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.paths import UI_DIR
from glowstage.remote import Remote
from tests.test_build_spec import bundled
from tests.test_remote import FakeLight

RUNNER = Path(__file__).parent / "phone_mock_runner.js"
PHONE = (UI_DIR / "phone.html").read_text(encoding="utf-8")


class RemoteNeverServesThePreview(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = Config(Path(self.tmp.name) / "config.json")
        self.m = DeviceManager(self.config)
        self.m._register(FakeLight("desk"))
        self.r = Remote(self.m, self.config, host="127.0.0.1")
        self.r.set_on(True)
        self.base = self.r.url().split("/?")[0]
        self.key = self.r.settings["token"]

    def tearDown(self):
        self.r.stop()
        self.m._stop.set()
        self.tmp.cleanup()

    def get(self, path: str):
        try:
            with urllib.request.urlopen(f"{self.base}{path}", timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_the_files_of_the_ui_folder_are_not_served(self):
        for name in ("phone-mock.js", "mock.js", "phone.html", "app.js", "index.html"):
            for path in (f"/{name}", f"/glowstage/ui/{name}", f"/ui/{name}", f"/../ui/{name}", f"/%2e%2e/ui/{name}", f"/static/{name}"):
                for query in (f"?k={self.key}", "", "?k=wrong", f"?mock&k={self.key}"):
                    with self.subTest(path=path, query=query):
                        code, body = self.get(path + query)
                        self.assertIn(code, (403, 404))
                        self.assertNotIn(b"Sample backend", body)
                        self.assertNotIn(b"window.fetch", body)

    def test_with_the_key_it_is_a_plain_404(self):
        self.assertEqual(self.get(f"/phone-mock.js?k={self.key}")[0], 404)
        self.assertEqual(self.get(f"/mock.js?k={self.key}")[0], 404)

    def test_the_real_page_is_one_page_that_loads_no_sample_backend_without_the_key(self):
        code, page = self.get(f"/?k={self.key}&mock")
        self.assertEqual(code, 200)
        self.assertEqual(page, (UI_DIR / "phone.html").read_bytes())
        self.assertIn(b"const MOCK = !key &&", page)
        self.assertNotIn(b"Sample backend", page)
        self.assertEqual(self.get("/?mock")[0], 403)             # (without the key there is no page at all)

    def test_the_code_that_serves_files_names_only_the_page(self):
        src = (Path(__file__).resolve().parents[1] / "glowstage" / "remote.py").read_text(encoding="utf-8")
        self.assertNotIn("phone-mock", src)
        self.assertNotIn("mock.js", src)
        self.assertNotIn("iterdir", src)
        self.assertNotIn("SimpleHTTPRequestHandler", src)


class PreviewSwitch(unittest.TestCase):
    def test_it_loads_only_without_a_key_and_with_the_flag(self):
        self.assertRegex(PHONE, r'const MOCK = !key && /\[\?&\]mock\(&\|=\|\$\)/\.test\(location\.search\);')
        # the one place the file is named is inside `if (MOCK)`
        self.assertEqual(PHONE.count("phone-mock.js"), 3)        # (the comment, the load, the message when it can't load)
        block = PHONE[PHONE.index("if (MOCK) {"):]
        self.assertIn('s.src = "phone-mock.js"', block)
        self.assertEqual(block.count("} else begin();"), 1)     # (begin() polls, and runs a home screen shortcut once)

    def test_the_page_polls_only_after_the_sample_backend_is_in(self):
        self.assertIn("s.onload = begin;", PHONE)
        self.assertRegex(PHONE, r"function begin\(\) \{\s+const q = takeQuick\(\);\s+poll\(\);")

    def test_the_file_is_in_the_ui_folder_and_bundled_like_mock_js(self):
        self.assertTrue((UI_DIR / "phone-mock.js").is_file())
        self.assertTrue(bundled(Path("glowstage/ui/phone-mock.js")))
        self.assertTrue(bundled(Path("glowstage/ui/mock.js")))          # (the whole ui folder goes in the build: both or neither)

    def test_it_says_what_it_is_and_lists_its_flags(self):
        text = (UI_DIR / "phone-mock.js").read_text(encoding="utf-8")
        for flag in ("countdown", "countdownring", "colorblind", "offline"):
            self.assertIn(flag, text)

    def test_the_script_is_valid(self):
        if not shutil.which("node"):
            self.skipTest("needs Node on the PATH")
        out = subprocess.run(["node", "--check", str(UI_DIR / "phone-mock.js")], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stderr)


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class SampleBackend(unittest.TestCase):
    def run_it(self, search: str) -> dict:
        out = subprocess.run(["node", str(RUNNER), str(UI_DIR / "phone-mock.js"), search], capture_output=True, text=True, encoding="utf-8", timeout=60)
        return json.loads(out.stdout)

    def test_a_realistic_state(self):
        first = self.run_it("?mock")["first"]
        self.assertGreaterEqual(first["count"], 10)
        self.assertGreaterEqual(len(first["lights"]), 12)
        self.assertTrue(len(first["groups"]) >= 3)
        for key in ("presets", "looks", "focus", "breathe", "countdown", "sound", "sleep", "canUndo", "canRedo", "lastChange", "notes", "colorblind"):
            self.assertIn(key, first)
        self.assertEqual(first["countdown"]["items"], [])
        self.assertFalse(first["colorblind"])

    def test_the_flags(self):
        with ThreadPoolExecutor(max_workers=4) as pool:     # (four runs of node, side by side: each one starts slowly)
            countdown, ring, colorblind, offline = pool.map(
                self.run_it, ("?mock&countdown", "?mock&countdownring", "?mock&colorblind", "?mock&offline"))
        self.assertEqual([i["state"] for i in countdown["first"]["countdown"]["items"]], ["running", "running"])
        self.assertEqual([i["state"] for i in ring["first"]["countdown"]["items"]], ["ringing", "running"])
        self.assertTrue(colorblind["first"]["colorblind"])
        self.assertIn("failed", offline["first"])

    def test_tapping_around_changes_the_state(self):
        out = self.run_it("?mock&countdownring")
        self.assertEqual(out["start"], ["Tea:ringing", "Pizza:running", "5 min:running"])
        self.assertEqual(out["done"], ["Pizza:running", "5 min:running"])
        self.assertNotIn("Tea:ringing", out["done"])                  # (Done ends the one that rings)
        self.assertFalse(out["full"]["ok"])                           # (3 at most, like Glowstage)
        self.assertEqual(len(out["stop"]), 2)
        self.assertEqual(out["preset"], {"active": "Movie night", "canUndo": True, "last": "Preset Movie night"})
        self.assertEqual(out["undo"]["active"], "Warm evening")
        self.assertTrue(out["undo"]["canRedo"])
        self.assertFalse(out["light"])
        self.assertFalse(out["bad"]["ok"])
        self.assertGreaterEqual(out["changes"], 4)


class CountdownPolish(unittest.TestCase):
    def setUp(self):
        self.app = (UI_DIR / "app.js").read_text(encoding="utf-8")
        self.css = (UI_DIR / "style.css").read_text(encoding="utf-8")
        self.index = (UI_DIR / "index.html").read_text(encoding="utf-8")

    def test_home_a_ringing_countdown_has_its_class_and_a_named_done(self):
        body = self.app[self.app.index("function countdownNotes"):self.app.index("const rangSeen")]
        self.assertIn('class: "note card note-ringing"', body)
        self.assertIn('text: "Done", "aria-label": `Done, ${c.name}`', body)
        self.assertIn("btn btn-primary btn-lg", body)

    def test_home_the_running_ones_are_rows_of_one_card(self):
        body = self.app[self.app.index("function countdownNotes"):self.app.index("const rangSeen")]
        self.assertEqual(body.count('class: "note card note-countdowns"'), 1)       # (one card, whatever the number)
        self.assertIn("running.map(c => h(\"li\", { class: \"countdown-item\" }", body)
        self.assertIn('"aria-label": `Stop ${c.name}`', body)
        self.assertIn('"data-countdown": c.id', body)              # (the clock the page ticks)

    def test_home_the_clock_is_not_in_a_live_region(self):
        body = self.app[self.app.index("function countdownNotes"):self.app.index("const rangSeen")]
        self.assertNotIn("role:", body)
        self.assertIn("function announceRinging", self.app)
        self.assertIn('id="countdown-live" class="sr-only" role="status"', self.index)
        self.assertIn("announceRinging(countdowns);", self.app)

    def test_the_accent_uses_the_apps_colors_and_the_color_blind_look(self):
        self.assertRegex(self.css, r"\.note-ringing \{[^}]*border-color: var\(--warn\)")
        self.assertIn("body.cb .note-ringing", self.css)
        self.assertRegex(self.css, r"\.countdown-clock \{ font-variant-numeric: tabular-nums; \}")
        self.assertIn(".countdown-item .btn { height: 40px;", self.css)

    def test_the_dialog_spaces_its_label_and_names_its_fields(self):
        body = self.app[self.app.index("function openCountdown"):self.app.index("async function stopCountdown")]
        self.assertEqual(body.count("field-label dialog-label"), 1)      # (the name; "Other…" brings its own field)
        self.assertRegex(self.css, r"\.field-label\.dialog-label \{[^}]*width: auto; margin: 16px 0 6px")      # (two classes: not the narrow .field-label)
        self.assertIn('for: "countdown-label", text: "Name"', body)      # (the labels name the fields)
        self.assertIn('id: "countdown-minutes"', body)
        self.assertIn('for: other.id', self.app)
        self.assertNotIn('"aria-label": "Minutes"', body)

    def test_escape_and_focus_come_from_the_shared_window(self):
        # Escape closes any open window, and closeModal gives the focus back to what opened it (the Countdown button)
        self.assertIn('if (!$("#modal").hidden) closeModal();', self.app)
        self.assertIn("giveFocusBack(modalFrom, modalBack)", self.app)
        self.assertIn('$("#countdown").addEventListener("click", openCountdown)', self.app)

    def test_phone_a_ringing_one_stands_out_with_a_big_done(self):
        self.assertIn('id="countdown-ring"', PHONE)
        self.assertIn('b.className = "done-big"', PHONE)
        self.assertIn('b.setAttribute("aria-label", `Done, ${c.name}`)', PHONE)
        self.assertIn('b.setAttribute("aria-label", `Stop ${c.name}`)', PHONE)
        self.assertRegex(PHONE, r"\.done-big \{[^}]*min-height: 64px")
        self.assertRegex(PHONE, r"\.ring-card \{[^}]*border: 1px solid var\(--warn\)")
        self.assertIn("body.cb .ring-card", PHONE)

    def test_phone_the_ticking_clock_is_not_announced(self):
        self.assertNotRegex(PHONE, r'id="countdown-list"[^>]*aria-live')
        self.assertRegex(PHONE, r'id="countdown-say" role="status"')
        self.assertIn("$(\"countdown-say\").textContent = fresh.map(c => `${c.name} is done`)", PHONE)
        script = re.search(r"<script>(.*)</script>", PHONE, re.S).group(1)
        ticker = script[script.index("setInterval(() => {"):]
        self.assertIn("el.textContent = clockText(", ticker[:600])

    def test_the_window_preview_still_fakes_it(self):
        mock_js = (UI_DIR / "mock.js").read_text(encoding="utf-8")
        self.assertIn("countdownring", mock_js)


if __name__ == "__main__":
    unittest.main()
