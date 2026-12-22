"""Quick actions from the phone's home screen icon: the manifest lists up to four shortcuts (All off, All on, your first
presets, the light show, a 10 minute countdown), each opening the page with the key and an action; the page runs the
action once and takes it out of the address."""

import base64
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from glowstage.config import Config
from glowstage.manager import DeviceManager
from glowstage.paths import UI_DIR
from glowstage.remote import SHORTCUTS_MAX, Remote, page_policy
from tests.test_remote import FakeLight

RUNNER = Path(__file__).parent / "phone_quick_runner.js"
PHONE = (UI_DIR / "phone.html").read_text(encoding="utf-8")
PHONE_SCRIPT = re.search(r"<script>(.*?)</script>", PHONE, re.S).group(1)


class Base(unittest.TestCase):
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

    def presets(self, *names):
        self.config.data["presets"] = [{"name": n, "states": {}} for n in names]

    def get(self, path):
        try:
            with urllib.request.urlopen(f"{self.base}{path}", timeout=5) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    def shortcuts(self):
        status, _, body = self.get(f"/manifest.webmanifest?k={self.key}")
        self.assertEqual(status, 200)
        return json.loads(body)["shortcuts"]


class Manifest(Base):
    def test_without_presets_the_four_quick_actions(self):
        self.presets()
        found = self.shortcuts()
        self.assertEqual([s["name"] for s in found], ["All off", "All on", "Light show", "Countdown 10 minutes"])
        self.assertEqual([parse_qs(urlparse(s["url"]).query)["do"][0] for s in found], ["alloff", "allon", "show", "countdown10"])

    def test_every_url_carries_the_key_and_stays_on_the_page(self):
        self.presets("Movie night", "Party")
        for s in self.shortcuts():
            with self.subTest(s=s["name"]):
                url = urlparse(s["url"])
                self.assertEqual(url.path, "/")
                self.assertFalse(url.netloc)                                  # (a path on this PC, never another address)
                self.assertEqual(parse_qs(url.query)["k"], [self.key])
                self.assertIn("do", parse_qs(url.query))
                self.assertNotIn("icons", s)                                  # (no icon of their own)

    def test_the_first_presets_in_the_phones_order_and_never_more_than_four_in_all(self):
        self.presets("Movie night", "Party", "Reading", "Sleep")
        found = self.shortcuts()
        self.assertEqual(len(found), SHORTCUTS_MAX)
        self.assertEqual([s["name"] for s in found], ["All off", "All on", "Movie night", "Party"])
        state = json.loads(self.get(f"/api/state?k={self.key}")[2])
        self.assertEqual([p["name"] for p in state["presets"]][:2], ["Movie night", "Party"])     # (the same order the phone shows)
        for s, name in zip(found[2:], ("Movie night", "Party")):
            query = parse_qs(urlparse(s["url"]).query)
            self.assertEqual((query["do"], query["name"]), (["preset"], [name]))

    def test_one_preset_leaves_room_for_the_light_show(self):
        self.presets("Movie night")
        self.assertEqual([s["name"] for s in self.shortcuts()], ["All off", "All on", "Movie night", "Light show"])

    def test_it_follows_your_presets_at_every_request(self):
        self.presets("Movie night")
        self.assertIn("Movie night", [s["name"] for s in self.shortcuts()])
        self.presets("Cinema")                                       # (renamed: the next manifest has the new name)
        names = [s["name"] for s in self.shortcuts()]
        self.assertIn("Cinema", names)
        self.assertNotIn("Movie night", names)

    def test_names_with_quotes_and_symbols_are_escaped_in_the_json_and_in_the_address(self):
        nasty = 'Dad\'s "mood" </script> & more=1&do=alloff #1'
        self.presets(nasty)
        status, _, raw = self.get(f"/manifest.webmanifest?k={self.key}")
        self.assertEqual(status, 200)
        self.assertIn(b'\\"mood\\"', raw)                              # (quotes are escaped by the JSON writer; it is served as JSON, never as a page)
        found = next(s for s in json.loads(raw)["shortcuts"] if s["name"] == nasty)
        self.assertEqual(found["url"], f"/?k={self.key}&do=preset&name=" + quote(nasty, safe=""))
        query = parse_qs(urlparse(found["url"]).query)
        self.assertEqual((query["do"], query["name"]), (["preset"], [nasty]))   # (the extra "&do=alloff" in the name stays inside the name)
        self.assertLessEqual(len(found["short_name"]), 12)

    def test_start_url_and_the_icons_are_as_they_were(self):
        manifest = json.loads(self.get(f"/manifest.webmanifest?k={self.key}")[2])
        self.assertEqual(manifest["start_url"], f"/?k={self.key}")
        self.assertEqual({i["sizes"] for i in manifest["icons"]}, {"192x192", "512x512"})

    def test_without_the_key_or_with_a_wrong_one_nothing_leaks(self):
        self.presets("Secret scene")
        for path in ("/manifest.webmanifest", "/manifest.webmanifest?k=", "/manifest.webmanifest?k=wrong",
                     f"/manifest.webmanifest?k={self.key}x", "/manifest.webmanifest?do=alloff"):
            with self.subTest(path=path):
                status, _, body = self.get(path)
                self.assertEqual(status, 403)
                self.assertNotIn(b"Secret scene", body)
                self.assertNotIn(b"shortcuts", body)
                self.assertNotIn(self.key.encode(), body)

    def test_the_page_answers_a_do_address_only_with_the_key(self):
        status, _, body = self.get("/?do=alloff")
        self.assertEqual(status, 403)
        self.assertNotIn(b"<script>", body)                           # (no page, so no script that could run an action)
        self.assertEqual(self.get(f"/?k={self.key}&do=alloff")[0], 200)

    def test_opening_the_address_changes_nothing_on_the_pc(self):
        """Only the page's own script, with the key, asks Glowstage to do something: a plain GET with do= does not."""
        self.m.update(None, {"on": True})
        before = [(i, st.on) for i, st in self.m.states.items()]
        self.get(f"/?k={self.key}&do=alloff")
        self.get(f"/manifest.webmanifest?k={self.key}&do=alloff")
        self.assertEqual([(i, st.on) for i, st in self.m.states.items()], before)


class PageKeepsItsPolicy(Base):
    def test_the_script_hash_in_the_policy_matches_the_edited_page(self):
        status, headers, body = self.get(f"/?k={self.key}")
        self.assertEqual((status, body), (200, (UI_DIR / "phone.html").read_bytes()))
        script = re.search(rb"<script>(.*?)</script>", body.replace(b"\r\n", b"\n"), re.S).group(1)
        digest = "sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode()
        csp = headers["Content-Security-Policy"]
        self.assertIn(f"script-src '{digest}'", csp)
        self.assertEqual(csp, page_policy(body))
        self.assertNotRegex(csp, r"script-src[^;]*unsafe")
        self.assertIn("manifest-src 'self'", csp)

    def test_still_one_script_and_no_inline_handlers(self):
        self.assertEqual(PHONE.count("<script"), 1)
        markup = PHONE.replace(PHONE_SCRIPT, "")
        self.assertNotRegex(markup, r"<[a-z][^>]*\son[a-z]+\s*=")
        self.assertNotRegex(markup, r"<[a-z][^>]*\sstyle\s*=")
        self.assertNotIn("eval(", PHONE_SCRIPT)
        self.assertNotIn("innerHTML", PHONE_SCRIPT[PHONE_SCRIPT.index("const QUICK"):])    # (a preset name from the address is only ever text)


class PageSource(unittest.TestCase):
    def test_the_address_is_cleaned_before_the_action_runs(self):
        body = PHONE_SCRIPT[PHONE_SCRIPT.index("function takeQuick"):PHONE_SCRIPT.index("async function runQuick")]
        self.assertIn("history.replaceState(", body)
        self.assertLess(body.index("history.replaceState("), body.index("return { what"))     # (taken out first: a reload can't run it twice)
        self.assertIn("(do|name)", body)
        begin = PHONE_SCRIPT[PHONE_SCRIPT.index("function begin"):]
        self.assertEqual(begin.count("takeQuick()"), 1)
        self.assertEqual(begin.count("runQuick(q)"), 1)
        self.assertIn("s.onload = begin;", begin)                     # (the mock's backend is in before the action runs)

    def test_every_shortcut_action_is_an_existing_api_call(self):
        """What the page sends is what its buttons send, and what remote.py's one action route accepts."""
        sent = re.findall(r'\{ do: "([a-z]+)"', PHONE_SCRIPT[PHONE_SCRIPT.index("async function runQuick"):PHONE_SCRIPT.index("function begin")])
        self.assertEqual(sorted(set(sent)), ["countdown", "power", "preset", "show"])
        for call in ('act({ do: "show", on: true })', 'act({ do: "preset", name: q.name })', '{ do: "countdown", action: "start", minutes: 10 }', '{ do: "power", on: q.what === "allon" }'):
            self.assertIn(call, PHONE_SCRIPT)
        src = (Path(__file__).resolve().parents[1] / "glowstage" / "remote.py").read_text(encoding="utf-8")
        for name in sent:
            self.assertIn(f'"{name}"', src)
        self.assertNotIn("/do/", PHONE_SCRIPT[PHONE_SCRIPT.index("function takeQuick"):PHONE_SCRIPT.index("function begin")])   # (no new way in)

    def test_the_manifest_and_the_page_know_the_same_actions(self):
        manifest = (Path(__file__).resolve().parents[1] / "glowstage" / "remote.py").read_text(encoding="utf-8")
        for do in ("alloff", "allon", "show", "countdown10", "preset"):
            self.assertIn(f'"{do}"', manifest)
            self.assertRegex(PHONE_SCRIPT, rf"\b{do}: ")

    def test_iphones_ignore_the_shortcuts_and_the_code_says_so(self):
        src = (Path(__file__).resolve().parents[1] / "glowstage" / "remote.py").read_text(encoding="utf-8")
        self.assertIn("iPhones ignore", src)
        self.assertIn("iPhones ignore", PHONE_SCRIPT)


@unittest.skipUnless(shutil.which("node"), "needs Node on the PATH")
class PageRuns(unittest.TestCase):
    def run_page(self, address: str, **env) -> dict:
        import os
        out = subprocess.run(["node", str(RUNNER), str(UI_DIR / "phone.html"), address], capture_output=True, text=True,
                             encoding="utf-8", timeout=60, env={**os.environ, **env})
        return json.loads(out.stdout)

    def actions(self, out):
        return [r["body"] for r in out["requests"] if r["method"] == "POST"]

    def test_all_off_runs_once_with_the_key_and_leaves_a_plain_address(self):
        out = self.run_page("/?k=abc&do=alloff")
        self.assertNotIn("crash", out)
        self.assertEqual(self.actions(out), [{"do": "power", "on": False}])
        self.assertEqual({r["key"] for r in out["requests"]}, {"abc"})
        self.assertEqual(out["replaced"], ["/?k=abc"])
        self.assertEqual(out["search"], "?k=abc")
        self.assertEqual(out["toast"], "All off")

    def test_all_on_and_the_countdown(self):
        self.assertEqual(self.actions(self.run_page("/?k=abc&do=allon")), [{"do": "power", "on": True}])
        out = self.run_page("/?k=abc&do=countdown10")
        self.assertEqual(self.actions(out), [{"do": "countdown", "action": "start", "minutes": 10}])
        self.assertEqual(out["toast"], "Countdown started: 10 minutes")

    def test_the_light_show_starts_and_is_never_stopped_by_a_shortcut(self):
        self.assertEqual(self.actions(self.run_page("/?k=abc&do=show")), [{"do": "show", "on": True}])
        out = self.run_page("/?k=abc&do=show", SHOW_RUNNING="1")
        self.assertEqual(self.actions(out), [])
        self.assertEqual(out["toast"], "The light show is already on")

    def test_a_preset_by_name_and_the_name_is_removed_too(self):
        out = self.run_page("/?k=abc&do=preset&name=" + quote("Dad's party & more", safe=""))
        self.assertEqual(self.actions(out), [{"do": "preset", "name": "Dad's party & more"}])
        self.assertEqual(out["search"], "?k=abc")
        self.assertEqual(out["toast"], "Preset Dad's party & more")

    def test_a_stale_preset_shows_the_pcs_plain_words_and_no_confirmation(self):
        out = self.run_page("/?k=abc&do=preset&name=Old%20name", PC_REFUSES="1")
        self.assertEqual(out["banner"], "There's no such preset")
        self.assertEqual(out["toast"], "")
        self.assertEqual(out["search"], "?k=abc")

    def test_unknown_values_do_nothing_but_say_so(self):
        for address in ("/?k=abc&do=explode", "/?k=abc&do=", "/?k=abc&do=__proto__", "/?k=abc&do=preset", "/?k=abc&do=%E0%A4%A"):
            with self.subTest(address=address):
                out = self.run_page(address)
                self.assertEqual(self.actions(out), [])
                self.assertIn("isn't known any more", out["toast"])
                self.assertEqual(out["search"], "?k=abc")

    def test_without_the_key_nothing_is_sent_and_without_do_nothing_runs(self):
        out = self.run_page("/?do=alloff")
        self.assertEqual(self.actions(out), [])
        self.assertIn("doesn't work any more", out["toast"])
        out = self.run_page("/?k=abc")
        self.assertEqual((self.actions(out), out["replaced"], out["toast"]), ([], [], ""))

    def test_the_mock_preview_runs_it_once_against_the_sample_backend(self):
        """phone.html?mock&do=alloff: no key, the sample backend (phone-mock.js) answers, and do= is stripped."""
        out = self.run_page("/?mock&do=alloff")
        self.assertNotIn("crash", out)
        self.assertEqual((out["toast"], out["banner"], out["search"]), ("All off", "", "?mock"))
        out = self.run_page("/?mock&do=preset&name=Movie%20night")
        self.assertEqual((out["toast"], out["search"]), ("Preset Movie night", "?mock"))
        out = self.run_page("/?mock&do=preset&name=Gone")                  # (a name the sample has no preset for)
        self.assertEqual((out["toast"], out["banner"]), ("", "There's no such preset"))
        self.assertEqual(self.run_page("/?mock&do=show")["toast"], "Light show started")

    def test_other_parts_of_the_address_stay(self):
        out = self.run_page("/?mock&k=abc&do=alloff&x=1")
        self.assertEqual(out["search"], "?mock&k=abc&x=1")


if __name__ == "__main__":
    unittest.main()
