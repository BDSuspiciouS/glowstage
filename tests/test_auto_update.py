"""Install updates by themselves (Setup > App): off unless chosen; quiet download and check; installs
only when Glowstage is quit or the PC is idle and nothing is running; a bad download never installs.
The network, the clock, the idle time and Windows are all fakes: nothing is downloaded or installed."""

import hashlib
import io
import json
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import online, signing, updater, whatsnew
from glowstage.api import Api
from glowstage.app import App
from glowstage.config import DEFAULTS, Config
from glowstage.updater import IDLE_AFTER, RETRY_AFTER, AutoUpdate, Updater
from tests.nosleep import no_sleep_in

REAL_CAN_INSTALL = updater.can_install      # (the tests below swap in a fake one)
UI = Path(__file__).parent.parent / "glowstage" / "ui"
NEW = "9.9.1"      # (far above the real version, so it stays "newer" as the app moves on)
NEWER = "9.9.2"
RELEASE = f"https://github.com/{online.REPO}/releases/tag/v{NEW}"
TEST_SEED = bytes(range(32))             # (a key made for the tests: the real private key is never here)
OTHER_SEED = bytes(range(1, 33))


def make_zip(version=NEW) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Glowstage/Glowstage.exe", b"MZ fake " + version.encode())
        z.writestr("Glowstage/_internal/lib.pyd", b"lib")
    return buf.getvalue()


class Net:
    """A fake GitHub: the release listing, the zip and its signature file. `digest` is what the listing
    claims for the zip; the signature is made with the test key for the zip as it is."""

    def __init__(self, digest=None, version=NEW):
        self.zip = make_zip(version)
        self.name = f"Glowstage-{version}-windows.zip"
        name = self.name
        self.digest = digest if digest is not None else "sha256:" + hashlib.sha256(self.zip).hexdigest()
        self.sig = self.sign(version)
        self.release = {"tag_name": f"v{version}", "assets": [{
            "name": name, "size": len(self.zip), "digest": self.digest,
            "browser_download_url": updater.DOWNLOADS + f"v{version}/{name}"}, {
            "name": name + ".sig", "size": len(self.sig),
            "browser_download_url": updater.DOWNLOADS + f"v{version}/{name}.sig"}]}
        self.calls: list[str] = []

    def sign(self, version=NEW, name=None, data=None, seed=TEST_SEED) -> str:
        """A signature file for a zip (this one's, unless `data` is given)."""
        data = self.zip if data is None else data
        return signing.signature_file(seed, version, name or self.name, len(data), hashlib.sha256(data).hexdigest())

    def urlopen(self, req, timeout=None):
        url = req.full_url
        self.calls.append(url)
        if url == updater.LATEST_URL:
            data = json.dumps(self.release).encode()
        elif url.endswith(".sig"):
            data = self.sig if isinstance(self.sig, bytes) else self.sig.encode()
        else:
            data = self.zip
        resp = io.BytesIO(data)
        resp.__enter__ = lambda: resp
        resp.__exit__ = lambda *a: None
        return resp


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config = Config(self.root / "config.json")
        self.config["settings"]["restore_on_launch"] = True
        self.online = online.Online(self.config, lambda: None)
        self.online.cache["latest"] = {"version": NEW, "url": RELEASE}
        self.changes = 0
        self.quit_calls = 0
        self.updater = Updater(self.changed, self.quit_app)
        self.net = Net()
        self.clock = [1_000_000.0]
        self.idle_for: float | None = IDLE_AFTER + 60
        self.busy_now = False
        self.away_now = False
        self.writable = True
        self.auto = AutoUpdate(self.config, self.online, self.updater, lambda: self.busy_now,
                               away=lambda: self.away_now, idle=lambda: self.idle_for, now=lambda: self.clock[0])
        for p in (mock.patch.object(updater, "UPDATE_DIR", self.root / "update"),
                  mock.patch.object(updater, "INSTALL_DIR", self.root / "app"),
                  mock.patch.object(updater, "VERSION", "0.9.9"),
                  mock.patch.object(updater, "can_install", lambda folder=None: self.writable),
                  mock.patch.object(updater.urllib.request, "urlopen", self.net.urlopen),
                  no_sleep_in(updater),
                  mock.patch.object(signing, "UPDATE_KEYS", (signing.public_key(TEST_SEED),))):
            p.start()
            self.addCleanup(p.stop)
        patcher = mock.patch.object(updater.subprocess, "Popen")
        self.popen = patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.config.closed = True
        self.tmp.cleanup()

    def changed(self):
        self.changes += 1

    def quit_app(self):
        self.quit_calls += 1

    def settle(self):
        t = self.updater._thread
        if t:
            t.join(10)
            self.assertFalse(t.is_alive())

    def switch_on(self):
        self.config["settings"]["auto_update"] = True

    def download(self):
        self.switch_on()
        self.assertEqual(self.auto.tick(), "download")
        self.settle()


class Off(Base):
    def test_off_by_default_so_nobodys_app_changes(self):
        self.assertIs(DEFAULTS["settings"]["auto_update"], False)
        self.assertEqual(self.auto.tick(), "")
        self.assertEqual(self.net.calls, [])
        self.assertIsNone(updater.ready_update())

    def test_off_means_nothing_even_when_a_download_waits(self):
        self.download()
        self.config["settings"]["auto_update"] = False
        self.assertEqual(self.auto.tick(), "")
        self.assertFalse(self.auto.install_on_quit())
        self.assertFalse(self.auto.install_at_start(show_window=False))
        self.popen.assert_not_called()

    def test_not_writable_the_setting_does_nothing(self):
        self.switch_on()
        self.writable = False
        self.assertEqual(self.auto.tick(), "")
        self.assertEqual(self.net.calls, [])
        self.assertFalse(self.auto.install_on_quit())

    def test_can_install_says_no_for_a_folder_it_cannot_write(self):
        # (without Glowstage Service: the PC that runs the tests may have it installed)
        with mock.patch.object(updater, "FROZEN", True), mock.patch.object(updater.servicelink, "available", return_value=False):
            self.assertFalse(REAL_CAN_INSTALL(self.root / "does" / "not" / "exist"))
            self.assertTrue(REAL_CAN_INSTALL(self.root))
        self.assertFalse(REAL_CAN_INSTALL(self.root))     # (a source checkout is never the built app)

    def test_can_install_into_a_folder_it_cannot_write_with_the_service(self):
        with mock.patch.object(updater, "FROZEN", True), mock.patch.object(updater.servicelink, "available", return_value=True):
            self.assertTrue(REAL_CAN_INSTALL(self.root / "does" / "not" / "exist"))

    def test_no_newer_version_nothing_happens(self):
        self.switch_on()
        self.online.cache["latest"] = {"version": "0.9.9", "url": RELEASE}
        self.assertEqual(self.auto.tick(), "")
        self.assertEqual(self.net.calls, [])


class QuietDownload(Base):
    def test_downloads_and_checks_in_the_background_without_a_word(self):
        self.switch_on()
        self.assertEqual(self.auto.tick(), "download")
        self.settle()
        self.assertEqual(self.updater.state, "idle")           # (the window never showed "Updating...")
        ready = updater.ready_update()
        self.assertEqual(ready["version"], NEW)
        self.assertTrue(ready["exe"].is_file())
        self.assertEqual(self.updater.describe()["ready"], NEW)
        self.assertFalse(list((self.root / "update").glob("*.zip")))
        self.popen.assert_not_called()                         # downloaded, not installed
        self.assertEqual(self.quit_calls, 0)

    def test_a_bad_digest_never_installs(self):
        self.net = Net(digest="sha256:" + "0" * 64)
        self.switch_on()
        with mock.patch.object(updater.urllib.request, "urlopen", self.net.urlopen):
            self.assertEqual(self.auto.tick(), "download")
            self.settle()
        self.assertIsNone(updater.ready_update())
        self.assertEqual(self.updater.describe()["ready"], "")
        self.assertEqual(self.updater.state, "idle")           # (no scary card for a quiet try)
        self.assertFalse(list((self.root / "update").glob("*.zip")))
        self.assertEqual(self.auto.tick(), "")                 # not an install...
        self.assertFalse(self.auto.install_on_quit())
        self.assertFalse(self.auto.install_at_start(show_window=False))
        self.popen.assert_not_called()

    def test_without_a_listed_checksum_the_signature_is_enough(self):
        """GitHub may list no checksum: the signature names the zip's SHA-256, and that is checked."""
        self.net.release["assets"][0].pop("digest")
        self.download()
        self.assertEqual(updater.ready_update()["version"], NEW)
        self.assertEqual(len(self.net.calls), 3)               # (the release, its signature and the zip)

    def test_a_download_bigger_than_listed_is_cut_off(self):
        self.net.release["assets"][0]["size"] -= 1000
        self.switch_on()
        self.auto.tick()
        self.settle()
        self.assertIsNone(updater.ready_update())
        self.assertFalse(list((self.root / "update").glob("*.zip")))

    def test_a_wrong_size_never_installs(self):
        self.net.release["assets"][0]["size"] += 5
        self.switch_on()
        self.auto.tick()
        self.settle()
        self.assertIsNone(updater.ready_update())

    def test_a_failed_download_is_tried_again_the_next_day(self):
        self.net.digest = self.net.release["assets"][0]["digest"] = "sha256:" + "f" * 64
        self.switch_on()
        self.assertEqual(self.auto.tick(), "download")
        self.settle()
        self.clock[0] += RETRY_AFTER - 60
        self.assertEqual(self.auto.tick(), "")                 # not yet
        self.assertEqual(len(self.net.calls), 2)               # (one try: the release and its signature)
        self.clock[0] += 120
        self.assertEqual(self.auto.tick(), "download")         # a day later
        self.settle()
        self.assertEqual(len(self.net.calls), 4)

    def test_once_downloaded_it_isnt_downloaded_again(self):
        self.download()
        n = len(self.net.calls)
        self.idle_for = 5
        self.assertEqual(self.auto.tick(), "")
        self.assertEqual(len(self.net.calls), n)

    def test_a_newer_release_than_the_waiting_one_is_downloaded(self):
        self.download()
        self.online.cache["latest"] = {"version": NEWER, "url": RELEASE.replace(NEW, NEWER)}
        self.net = Net(version=NEWER)
        with mock.patch.object(updater.urllib.request, "urlopen", self.net.urlopen):
            self.idle_for = 5
            self.assertEqual(self.auto.tick(), "download")
            self.settle()
        self.assertEqual(updater.ready_update()["version"], NEWER)

    def test_an_update_pressed_by_hand_while_it_downloads_installs_after(self):
        gate = []
        real = self.net.urlopen

        def slow(req, timeout=None):
            if req.full_url.endswith(".zip") and not gate:   # (hold the zip until the button is pressed)
                gate.append(1)
                self.updater.start(show_window=True)
            return real(req, timeout)
        self.switch_on()
        with mock.patch.object(updater.urllib.request, "urlopen", slow):
            self.auto.tick()
            self.settle()
        self.assertEqual(self.quit_calls, 1)
        args = self.popen.call_args[0][0]
        self.assertIn("--install-update", args)
        self.assertNotIn("--minimized", args)                  # (pressed by hand: the window comes back)


class Signed(Base):
    """Nothing is installed unless the release's signature file, made with the maker's key, says so."""

    def refused(self):
        self.switch_on()
        self.assertEqual(self.auto.tick(), "download")
        self.settle()
        self.assertIsNone(updater.ready_update())
        self.assertEqual(self.updater.describe()["ready"], "")
        folder = self.root / "update"
        self.assertEqual(sorted(p.name for p in folder.iterdir()) if folder.exists() else [], [])
        self.assertFalse(self.auto.install_on_quit())
        self.assertFalse(self.auto.install_at_start(show_window=False))
        self.popen.assert_not_called()

    def prepare_error(self):
        with self.assertRaises(ValueError) as e:
            self.updater.prepare(quiet=True)
        folder = self.root / "update"
        self.assertEqual(sorted(p.name for p in folder.iterdir()) if folder.exists() else [], [])
        self.assertIsNone(updater.ready_update())
        return str(e.exception)

    def test_a_signed_release_installs(self):
        self.download()
        self.assertEqual(updater.ready_update()["version"], NEW)
        self.assertIn(self.net.name + ".sig", self.net.calls[1])    # (the signature comes before the zip)

    def test_a_release_without_a_signature_is_refused(self):
        self.net.release["assets"].pop(1)
        self.refused()
        self.assertEqual(len(self.net.calls), 1)               # (the listing only: no zip was fetched)

    def test_the_error_says_it_isnt_signed(self):
        self.net.release["assets"].pop(1)
        self.assertIn("isn't signed", self.prepare_error())

    def test_a_signature_made_with_another_key_is_refused(self):
        self.net.sig = self.net.sign(seed=OTHER_SEED)
        self.assertIn("isn't signed by Glowstage's maker", self.prepare_error())
        self.assertEqual(self.net.calls[-1].rsplit("/", 1)[-1], self.net.name + ".sig")   # (no zip was fetched)

    def test_a_signature_made_with_another_key_never_installs(self):
        self.net.sig = self.net.sign(seed=OTHER_SEED)
        self.refused()

    def test_an_older_signed_release_under_a_newer_tag_is_refused(self):
        """A real signature, but for the version before: it can't vouch for what is listed as the new one."""
        self.net.sig = self.net.sign(version="9.9.0")
        self.assertIn("another download", self.prepare_error())
        self.refused()

    def test_a_signature_for_another_file_name_is_refused(self):
        self.net.sig = self.net.sign(name=f"Glowstage-{NEW}-other.zip")
        self.assertIn("another download", self.prepare_error())
        self.refused()

    def test_a_swapped_zip_with_an_updated_listing_is_refused(self):
        """The GitHub account is taken over: a new zip, and the size and checksum GitHub lists for it
        are changed to match. The signature, made for the real zip, can't be."""
        evil = make_zip("6.6.6")
        asset = self.net.release["assets"][0]
        self.net.zip = evil
        asset["size"], asset["digest"] = len(evil), "sha256:" + hashlib.sha256(evil).hexdigest()
        self.assertIn("doesn't match its signature", self.prepare_error())
        self.assertEqual(self.net.calls[-1].rsplit("/", 1)[-1], self.net.name + ".sig")
        self.refused()

    def test_a_zip_whose_bytes_changed_after_the_listing_is_refused(self):
        """Listing and signature agree, but the file that arrives is another one (the same size, even)."""
        real = self.net.zip
        self.net.zip = real[:-1] + bytes([real[-1] ^ 1])
        self.assertIn("doesn't match its signature", self.prepare_error())
        self.assertIn(self.net.name, self.net.calls[-1])       # (the zip was fetched, then thrown away)
        self.refused()

    def test_a_zip_of_another_size_than_signed_is_refused(self):
        self.net.zip += b"x"
        self.assertIn("isn't the size it should be", self.prepare_error())
        self.refused()

    def test_a_signature_that_isnt_on_githubs_download_page_is_refused(self):
        self.net.release["assets"][1]["browser_download_url"] = "https://evil.example/" + self.net.name + ".sig"
        self.assertIn("isn't on Glowstage's GitHub page", self.prepare_error())
        self.assertFalse(any("evil.example" in c for c in self.net.calls))
        self.refused()

    def test_a_listing_that_says_another_size_than_the_signature_is_refused(self):
        self.net.release["assets"][0]["size"] += 1
        self.assertIn("doesn't match its signature", self.prepare_error())

    def test_a_listed_checksum_that_differs_from_the_signed_one_is_refused(self):
        self.net.release["assets"][0]["digest"] = "sha256:" + "0" * 64
        self.assertIn("doesn't match its signature", self.prepare_error())

    def test_an_oversized_signature_file_is_refused(self):
        good = self.net.sig
        self.net.sig = good + "#" * (signing.MAX_SIG_FILE + 1 - len(good) + 1)
        self.assertGreater(len(self.net.sig), signing.MAX_SIG_FILE)
        self.assertIn("too big", self.prepare_error())
        self.refused()

    def test_a_signature_file_that_isnt_one_is_refused(self):
        self.net.sig = "<html>Not found</html>"
        self.assertIn("can't be read", self.prepare_error())
        self.refused()
        self.net.sig = self.net.sign().replace("size: ", "size: 1")     # (a line changed after it was signed)
        self.assertIn("isn't signed by Glowstage's maker", self.prepare_error())


class WhenItInstalls(Base):
    def setUp(self):
        super().setUp()
        self.download()
        self.popen.reset_mock()

    def test_the_idle_rule_is_twenty_minutes(self):
        self.idle_for = IDLE_AFTER - 1
        self.assertEqual(self.auto.tick(), "")
        self.popen.assert_not_called()
        self.idle_for = None                                    # (Windows won't say: act as if somebody's there)
        self.assertEqual(self.auto.tick(), "")
        self.idle_for = IDLE_AFTER
        self.assertEqual(self.auto.tick(), "install")
        self.settle()
        args = self.popen.call_args[0][0]
        self.assertEqual(Path(args[0]), updater.ready_update()["exe"])
        self.assertIn("--install-update", args)
        self.assertIn("--minimized", args)                      # (nobody's there: back in the tray)
        self.assertNotIn("--stay-closed", args)                 # (and it starts again, with the lights restored)
        self.assertEqual(self.quit_calls, 1)

    def test_an_install_that_didnt_take_isnt_tried_again_the_same_day(self):
        """A swap that failed (a file held by a virus scanner) brings the old version back with the
        download still waiting: it must not quit and swap again a minute later, all night long."""
        self.idle_for = IDLE_AFTER
        self.assertEqual(self.auto.tick(), "install")
        self.settle()
        self.updater.state = "idle"                             # (the swap failed: the old version started again)
        self.assertEqual(self.auto.tick(), "")                  # (still the old version: not again today)
        self.assertEqual(self.quit_calls, 1)
        self.clock[0] += RETRY_AFTER + 60
        self.assertEqual(self.auto.tick(), "install")           # (a day later it may try once more)

    def test_not_while_a_show_game_look_call_or_focus_timer_runs(self):
        self.busy_now = True
        self.assertEqual(self.auto.tick(), "")
        self.popen.assert_not_called()
        self.assertEqual(self.quit_calls, 0)
        self.busy_now = False
        self.assertEqual(self.auto.tick(), "install")

    def test_not_while_nobody_is_watching(self):               # (locked: the lights are off by themselves and wouldn't come back)
        self.away_now = True
        self.assertEqual(self.auto.tick(), "")

    def test_not_when_the_lights_wouldnt_come_back_by_themselves(self):
        self.config["settings"]["restore_on_launch"] = False
        self.assertEqual(self.auto.tick(), "")
        self.assertTrue(self.auto.install_on_quit())           # (on quit nothing needs to come back)

    def test_not_while_an_update_is_already_running(self):
        self.updater.state = "downloading"
        self.assertEqual(self.auto.tick(), "")

    def test_the_busy_check_in_the_app_covers_show_game_call_focus_and_sleep(self):
        def manager(show=False, auto=None, focus=False, sleep=0, breathe=False, newyear=False, countdown=False):
            return SimpleNamespace(show_running=lambda: show, automations=SimpleNamespace(active=auto),
                                   focus=SimpleNamespace(active=focus), breathe=SimpleNamespace(active=breathe), newyear=SimpleNamespace(active=newyear), countdown=SimpleNamespace(active=countdown),
                                   sleep=SimpleNamespace(until=sleep))
        busy = lambda **kw: App._busy_for_update(SimpleNamespace(manager=manager(**kw)))   # noqa: E731
        self.assertFalse(busy())
        self.assertTrue(busy(show=True))              # the light show
        self.assertTrue(busy(auto="game"))            # a game look
        self.assertTrue(busy(auto="app:photoshop.exe"))
        self.assertTrue(busy(auto="call"))            # a call
        self.assertTrue(busy(focus=True))             # a focus timer
        self.assertTrue(busy(breathe=True))           # a breathing exercise
        self.assertTrue(busy(newyear=True))           # the countdown to the new year
        self.assertTrue(busy(countdown=True))         # a kitchen countdown (countdown.py)
        self.assertTrue(busy(sleep=time.time() + 600))  # a sleep timer

    def test_on_quit_it_swaps_in_after_we_close_and_stays_closed(self):
        self.assertTrue(self.auto.install_on_quit())
        args = self.popen.call_args[0][0]
        self.assertIn("--install-update", args)
        self.assertIn("--stay-closed", args)

    def test_on_quit_only_when_ready(self):
        updater.ready_update()["exe"].unlink()
        self.assertFalse(self.auto.install_on_quit())
        self.popen.assert_not_called()

    def test_a_windows_shutdown_leaves_it_for_the_next_start(self):
        self.assertFalse(self.auto.install_on_quit(windows_shutdown=True))
        self.popen.assert_not_called()
        self.assertTrue(self.auto.install_at_start(show_window=False))
        self.assertIn("--minimized", self.popen.call_args[0][0])

    def test_the_start_tries_once_per_version(self):
        self.assertTrue(self.auto.install_at_start(show_window=True))
        self.assertNotIn("--minimized", self.popen.call_args[0][0])
        self.assertFalse(self.auto.install_at_start(show_window=True))      # (an update that failed doesn't loop)

    def test_not_at_the_start_that_follows_an_update(self):
        self.assertFalse(self.auto.install_at_start(show_window=True, after_update=True))

    def test_install_now_uses_the_waiting_files_without_the_network(self):
        self.net.calls.clear()
        self.updater.start(show_window=True)
        self.settle()
        self.assertEqual(self.net.calls, [])
        self.assertEqual(self.quit_calls, 1)
        self.assertNotIn("--minimized", self.popen.call_args[0][0])

    def test_the_api_install_now_works_on_a_waiting_download(self):
        app = SimpleNamespace(online=self.online, updater=self.updater, config=self.config)
        self.assertTrue(Api(app).install_update()["ok"])
        self.settle()
        self.assertEqual(self.quit_calls, 1)


class Files(Base):
    def test_a_waiting_download_survives_the_clean_up_and_junk_doesnt(self):
        self.download()
        junk = self.root / "update" / "0.9.1"
        junk.mkdir()
        (junk / "x.txt").write_text("old")
        (self.root / "update" / "left.zip").write_bytes(b"")
        with mock.patch.object(updater.sys, "executable", str(self.root / "app" / "Glowstage.exe")):
            updater.clean_up()
        self.assertEqual(updater.ready_update()["version"], NEW)
        self.assertFalse(junk.exists())
        self.assertFalse((self.root / "update" / "left.zip").exists())

    def test_nothing_waiting_the_whole_folder_goes(self):
        (self.root / "update").mkdir()
        (self.root / "update" / "left.zip").write_bytes(b"")
        with mock.patch.object(updater.sys, "executable", str(self.root / "app" / "Glowstage.exe")):
            updater.clean_up()
        self.assertFalse((self.root / "update").exists())

    def test_a_download_that_is_not_newer_is_not_ready(self):
        self.download()
        with mock.patch.object(updater, "VERSION", NEW):        # (this is the new version now)
            self.assertIsNone(updater.ready_update())

    def test_a_marker_pointing_outside_the_update_folder_is_ignored(self):
        self.download()
        outside = self.root / "evil.exe"
        outside.write_bytes(b"x")
        (self.root / "update" / updater.READY_FILE).write_text(json.dumps({"version": NEW, "exe": str(outside)}))
        self.assertIsNone(updater.ready_update())

    def test_the_swap_that_stays_closed_doesnt_start_the_app(self):
        argv = ["Glowstage.exe", "--install-update", str(self.root / "app"), "--after", "1", "--stay-closed"]
        with mock.patch.object(updater, "install", return_value=True) as swap, \
                mock.patch("glowstage.winutil.wait_for_exit"):
            updater.run_install(argv)
            swap.assert_called_once()
            self.popen.assert_not_called()
            updater.run_install(argv[:-1])
            self.popen.assert_called_once()
            self.assertIn("--updated", self.popen.call_args[0][0])

    def test_idle_seconds_is_a_small_number_or_none(self):
        v = updater.idle_seconds()
        self.assertTrue(v is None or 0 <= v < 10 * 365 * 86400)


class Words(Base):
    def test_home_says_it_is_ready_and_offers_install_now(self):
        app_js = (UI / "app.js").read_text(encoding="utf-8")
        self.assertIn("is ready", app_js)
        self.assertIn("It installs when you quit, or now.", app_js)
        self.assertIn('"Install now"', app_js)

    def test_the_setting_row_and_its_cannot_say(self):
        setup = (UI / "setup.js").read_text(encoding="utf-8")
        self.assertIn('["install", "Install by themselves"]', setup)
        self.assertIn("can't update itself", setup)
        self.assertIn('install: { check_updates: true, auto_update: true }', setup)

    def test_the_preview_knows_both(self):
        mock_js = (UI / "mock.js").read_text(encoding="utf-8")
        self.assertIn("update=ready", mock_js)
        self.assertIn("cantinstall", mock_js)

    def test_describe_carries_what_the_card_needs(self):
        self.download()
        d = self.updater.describe()
        self.assertEqual((d["ready"], d["canInstall"], d["state"]), (NEW, True, "idle"))

    def test_the_setting_is_saved_as_a_plain_yes_or_no(self):
        app = SimpleNamespace(config=self.config)
        self.assertTrue(Api(app).set_setting("auto_update", 1)["ok"])
        self.assertIs(self.config["settings"]["auto_update"], True)
        self.assertTrue(Api(app).set_setting("auto_update", False)["ok"])
        self.assertIs(self.config["settings"]["auto_update"], False)

    def test_after_an_automatic_update_the_whats_new_card_shows_as_usual(self):
        notes = {"0.9.10": [{"title": "Older", "go": "search", "text": "a"}],
                 "0.9.11": [{"title": "Newer", "go": "sleep", "text": "b"}]}
        with mock.patch.object(whatsnew, "NOTES", notes):
            card = whatsnew.card({"setup_done": True, "seen_version": "0.9.9"}, "0.9.11")
        self.assertEqual([it["title"] for it in card["items"]], ["Newer", "Older"])


if __name__ == "__main__":
    unittest.main()
