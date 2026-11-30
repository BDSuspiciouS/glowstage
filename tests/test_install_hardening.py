"""What the downloading and unpacking code does when the download or the zip isn't what it should
be: an odd version name, a zip bomb, a cut-off download, a full disk, an OpenRGB that is still
running. Nothing half-written stays behind, and a working install is never traded for a broken one."""

import hashlib
import io
import tempfile
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

from glowstage import updater
from glowstage.devices import openrgb_install as ori
from tests.test_auto_update import NEW, Base, Net


class UpdateDownload(Base):
    def run_prepare(self):
        with mock.patch.object(updater.urllib.request, "urlopen", self.net.urlopen):
            return self.updater.prepare(quiet=True)

    def leftovers(self):
        folder = self.root / "update"
        return sorted(p.name for p in folder.iterdir()) if folder.exists() else []

    def test_a_version_name_with_path_bits_is_refused(self):
        tag = "v9.9.9\\..\\..\\pwned"
        name = f"Glowstage-{tag[1:]}-windows.zip"
        self.net.release["tag_name"] = tag
        self.net.release["assets"][0]["name"] = name
        with self.assertRaisesRegex(ValueError, "odd version"):
            self.run_prepare()
        self.assertEqual(len(self.net.calls), 1)                 # (the listing only: no zip was fetched)
        self.assertFalse((self.root / "pwned-windows.zip").exists())

    def test_a_zip_that_unpacks_to_far_too_much_is_refused(self):
        with mock.patch.object(updater, "MAX_UNPACKED", 10):
            with self.assertRaisesRegex(ValueError, "unpacks to far more"):
                self.run_prepare()
        self.assertEqual(self.leftovers(), [])

    def test_a_full_disk_while_unpacking_leaves_nothing_behind(self):
        def full_disk(zf, path=None, members=None, pwd=None):
            Path(path, "Glowstage").mkdir(parents=True)
            Path(path, "Glowstage", "Glowstage.exe").write_bytes(b"MZ half")
            raise OSError(28, "No space left on device")
        with mock.patch.object(zipfile.ZipFile, "extractall", full_disk):
            with self.assertRaises(OSError):
                self.run_prepare()
        self.assertEqual(self.leftovers(), [])                   # (no zip, no half-unpacked folder)
        self.assertIsNone(updater.ready_update())

    def test_a_dropped_network_leaves_no_half_zip(self):
        class Drops(io.BytesIO):
            def read(self, n=-1):
                if self.tell():
                    raise ConnectionResetError("the network went away")
                return super().read(10)
        real = self.net.urlopen

        def urlopen(req, timeout=None):
            resp = real(req, timeout)
            if req.full_url.endswith(".zip"):
                resp = Drops(self.net.zip)
                resp.__enter__ = lambda: resp
                resp.__exit__ = lambda *a: None
            return resp
        with mock.patch.object(updater.urllib.request, "urlopen", urlopen):
            with self.assertRaises(ConnectionResetError):
                self.updater.prepare(quiet=True)
        self.assertEqual(self.leftovers(), [])

    def test_a_good_download_still_unpacks(self):
        exe = self.run_prepare()
        self.assertTrue(exe.is_file())
        self.assertEqual(updater.ready_update()["version"], NEW)
        self.assertEqual(self.leftovers(), [NEW, updater.READY_FILE])


class FakeResponse(io.BytesIO):
    def __init__(self, data, length=None):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data) if length is None else length)}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return None


def openrgb_zip(extra=None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("OpenRGB Windows 64-bit/OpenRGB.exe", b"MZ new")
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


class OpenRgbInstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.target = self.root / "OpenRGB"
        self.data = openrgb_zip()
        self.length = None
        for p in (mock.patch.object(ori, "DATA_DIR", self.root), mock.patch.object(ori, "TARGET", self.target),
                  mock.patch.object(ori._opener, "open", self.open)):
            p.start()
            self.addCleanup(p.stop)
        self.pin()
        ori._status.update(state="idle", progress=0.0, message="")

    def pin(self):
        """The download this test serves is the one OpenRGB's makers "published" (call again when self.data changes)."""
        for name, value in (("OPENRGB_SIZE", len(self.data)), ("OPENRGB_SHA256", hashlib.sha256(self.data).hexdigest())):
            p = mock.patch.object(ori, name, value)
            p.start()
            self.addCleanup(p.stop)

    def open(self, req, timeout=None):
        return FakeResponse(self.data, self.length)

    def old_install(self):
        self.target.mkdir()
        (self.target / "OpenRGB.exe").write_bytes(b"MZ old")
        (self.target / "plugins.txt").write_text("old settings")

    def install(self):
        ori._run(None)
        return ori.describe()["state"]

    def test_a_good_zip_replaces_the_old_copy_and_leaves_nothing_else(self):
        self.old_install()
        self.assertEqual(self.install(), "done")
        self.assertEqual(next(self.target.glob("**/OpenRGB.exe")).read_bytes(), b"MZ new")
        self.assertFalse((self.target / "plugins.txt").exists())
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["OpenRGB"])

    def test_a_copy_that_cant_be_replaced_stays_whole(self):
        self.old_install()
        with mock.patch.object(Path, "rename", side_effect=PermissionError("in use")):
            self.assertEqual(self.install(), "failed")
        self.assertEqual((self.target / "OpenRGB.exe").read_bytes(), b"MZ old")
        self.assertEqual((self.target / "plugins.txt").read_text(), "old settings")
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["OpenRGB"])

    def test_an_install_cut_off_between_its_two_steps_keeps_the_old_copy_when_the_next_one_fails(self):
        """A power cut after the old copy moved aside and before the new one arrived: that copy is the only one."""
        self.old_install()
        self.target.rename(self.root / "OpenRGB-old")
        self.data = b"not a zip"
        self.pin()
        self.assertEqual(self.install(), "failed")
        self.assertEqual((self.target / "plugins.txt").read_text(), "old settings")
        self.assertFalse((self.root / "OpenRGB-old").exists())

    def test_a_running_openrgb_keeps_its_folder(self):
        """Windows won't move a folder an exe runs from: the old copy stays complete."""
        self.old_install()
        real = ori.os.replace

        def locked(src, dst):
            if Path(src) == self.target:
                raise PermissionError("OpenRGB.exe is running")
            return real(src, dst)
        with mock.patch.object(ori.os, "replace", locked):
            self.assertEqual(self.install(), "failed")
        self.assertIn("Stop OpenRGB", ori.describe()["message"])     # (what to do, not Windows' own words)
        self.assertEqual((self.target / "plugins.txt").read_text(), "old settings")
        self.assertFalse((self.root / "OpenRGB-new").exists())

    def test_a_download_sent_on_to_an_address_that_isnt_secure_is_refused(self):
        handler = ori._SecureRedirects()
        req = urllib.request.Request(ori.OPENRGB_URL)
        with self.assertRaises(ValueError):
            handler.redirect_request(req, None, 302, "Found", {}, "http://example.invalid/OpenRGB.zip")
        again = handler.redirect_request(req, None, 302, "Found", {}, "https://example.invalid/OpenRGB.zip")
        self.assertEqual(again.full_url, "https://example.invalid/OpenRGB.zip")
        self.assertTrue(any(isinstance(h, ori._SecureRedirects) for h in ori._opener.handlers))

    def test_a_full_disk_while_unpacking_leaves_no_half_folder(self):
        def full_disk(zf, path=None, members=None, pwd=None):
            Path(path, "half").mkdir(parents=True)
            raise OSError(28, "No space left on device")
        with mock.patch.object(zipfile.ZipFile, "extractall", full_disk):
            self.assertEqual(self.install(), "failed")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_download_bigger_than_openrgb_is_cut_off(self):
        with mock.patch.object(ori, "OPENRGB_SIZE", 20):
            self.assertEqual(self.install(), "failed")
        self.assertIn("bigger than OpenRGB", ori.describe()["message"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_zip_of_the_right_size_but_other_bytes_is_refused(self):
        """Pinned to the zip as published: one changed byte is another file, however it got here."""
        self.old_install()
        data = bytearray(self.data)
        data[-30] ^= 1
        self.data = bytes(data)
        self.assertEqual(len(self.data), ori.OPENRGB_SIZE)
        self.assertEqual(self.install(), "failed")
        self.assertIn("isn't the OpenRGB zip its makers published", ori.describe()["message"])
        self.assertEqual((self.target / "OpenRGB.exe").read_bytes(), b"MZ old")   # (the working copy stays)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["OpenRGB"])

    def test_a_zip_smaller_than_the_published_one_is_refused(self):
        self.data = self.data[:-1]
        self.assertEqual(self.install(), "failed")
        self.assertIn("isn't the OpenRGB zip its makers published", ori.describe()["message"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_an_error_page_is_refused(self):
        self.data = b"<html>404 Not Found</html>"
        self.assertEqual(self.install(), "failed")
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_download_that_stops_halfway_is_refused(self):
        self.length = len(self.data) + 1000
        self.assertEqual(self.install(), "failed")
        self.assertIn("halfway", ori.describe()["message"])
        self.assertFalse(self.target.exists())

    def test_a_zip_that_unpacks_to_far_too_much_is_refused(self):
        with mock.patch.object(ori, "MAX_UNPACKED", 5):
            self.assertEqual(self.install(), "failed")
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_zip_with_a_path_out_of_the_folder_is_refused(self):
        self.data = openrgb_zip({"../evil.txt": b"x"})
        self.pin()
        self.assertEqual(self.install(), "failed")
        self.assertFalse((self.root.parent / "evil.txt").exists())
        self.assertFalse(self.target.exists())


class PinnedDownload(unittest.TestCase):
    def test_the_pinned_download_is_really_pinned(self):
        """The constants in the module itself (the tests above patch them): nobody blanks them by accident."""
        self.assertEqual(ori.OPENRGB_SIZE, 22_019_605)
        self.assertRegex(ori.OPENRGB_SHA256, r"^[0-9a-f]{64}$")
        self.assertFalse(hasattr(ori, "MIN_SIZE") or hasattr(ori, "MAX_SIZE"))


if __name__ == "__main__":
    unittest.main()
