"""Signed updates: the Ed25519 code against the examples in its own standard (RFC 8032), signatures
that were tampered with, the statement about a release zip, and the tool that signs a release.
Nothing here touches the real update key."""

import hashlib
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from glowstage import signing

ROOT = Path(__file__).resolve().parents[1]

# RFC 8032, section 7.1: private key, public key, message, signature.
RFC = [
    ("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60",
     "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a", "",
     "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"),
    ("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb",
     "3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c", "72",
     "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"),
    ("c5aa8df43f9f837bedb7442f31dcb7b166d38535076f094b85ce3a2e0b4458f7",
     "fc51cd8e6218a1a38da47ed00230f0580816ed13ba3303ac5deb911548908025", "af82",
     "6291d657deec24024827e69c3abe01a30ce548a284743a445e3680d7db5ac3ac18ff9b538d16f290ae67f760984dc6594a7c15e9716ed28dc027beceea1ec40a"),
]
SEED = bytes(range(32))
OTHER = bytes(range(1, 33))
SHA = hashlib.sha256(b"zip").hexdigest()


def load_tool():
    spec = importlib.util.spec_from_file_location("sign_update", ROOT / "tools" / "sign_update.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Ed25519(unittest.TestCase):
    def test_the_standards_examples(self):
        for seed, pub, msg, sig in RFC:
            seed, pub, msg, sig = map(bytes.fromhex, (seed, pub, msg, sig))
            self.assertEqual(signing.public_key(seed), pub)
            self.assertEqual(signing.sign(seed, msg), sig)
            self.assertTrue(signing.verify(pub, msg, sig))

    def test_anything_changed_is_refused(self):
        _, pub, msg, sig = map(bytes.fromhex, RFC[2])
        self.assertFalse(signing.verify(pub, msg + b"\0", sig))
        self.assertFalse(signing.verify(pub, msg, bytes([sig[0] ^ 1]) + sig[1:]))
        self.assertFalse(signing.verify(pub, msg, sig[:63] + bytes([sig[63] ^ 1])))
        _, other, _, _ = map(bytes.fromhex, RFC[1])
        self.assertFalse(signing.verify(other, msg, sig))

    def test_odd_lengths_and_points_are_refused(self):
        _, pub, msg, sig = map(bytes.fromhex, RFC[1])
        self.assertFalse(signing.verify(pub[:31], msg, sig))
        self.assertFalse(signing.verify(pub, msg, sig[:63]))
        self.assertFalse(signing.verify(b"\xff" * 32, msg, sig))       # (not a point on the curve: y beyond the field)

    def test_a_second_signature_for_the_same_message_is_refused(self):
        """S + L checks out in the bare formula: the standard says to refuse it (S must be below L)."""
        _, pub, msg, sig = map(bytes.fromhex, RFC[1])
        s = int.from_bytes(sig[32:], "little") + signing._L
        self.assertFalse(signing.verify(pub, msg, sig[:32] + s.to_bytes(32, "little")))

    def test_a_private_key_has_32_bytes(self):
        with self.assertRaises(ValueError):
            signing.public_key(b"short")


class Statement(unittest.TestCase):
    KEYS = (signing.public_key(SEED),)

    def sig_file(self, seed=SEED, version="0.9.11", file="Glowstage-0.9.11-windows.zip", size=1234, sha=SHA):
        return signing.signature_file(seed, version, file, size, sha)

    def test_a_good_file_says_what_was_signed(self):
        self.assertEqual(signing.check(self.sig_file(), self.KEYS),
                         {"version": "0.9.11", "file": "Glowstage-0.9.11-windows.zip", "size": 1234, "sha256": SHA})
        self.assertEqual(signing.check(self.sig_file().encode(), self.KEYS)["size"], 1234)

    def test_windows_line_ends_still_check_out(self):
        """(git or an editor may turn the line ends into CR LF on the way)"""
        self.assertEqual(signing.check(self.sig_file().replace("\n", "\r\n"), self.KEYS)["version"], "0.9.11")

    def test_another_key_is_refused(self):
        with self.assertRaisesRegex(ValueError, "isn't signed by Glowstage's maker"):
            signing.check(self.sig_file(seed=OTHER), self.KEYS)

    def test_a_changed_line_is_refused(self):
        good = self.sig_file()
        for old, new in (("0.9.11\n", "0.9.12\n"), ("size: 1234", "size: 1235"), (SHA, "0" * 64),
                         ("windows.zip\n", "windows2.zip\n")):
            with self.subTest(old=old):
                with self.assertRaises(ValueError):
                    signing.check(good.replace(old, new, 1), self.KEYS)

    def test_what_isnt_a_signature_file_is_refused(self):
        good = self.sig_file()
        for bad in (b"", b"<html>Not found</html>", good.encode() + b"extra line\n", b"\xff\xfe" + good.encode(),
                    good.split("signature:")[0].encode(), good.encode() + b" " * signing.MAX_SIG_FILE):
            with self.subTest(bad=bad[:30]):
                with self.assertRaises(ValueError):
                    signing.check(bad, self.KEYS)

    def test_the_app_trusts_a_real_key(self):
        self.assertTrue(signing.UPDATE_KEYS)
        for key in signing.UPDATE_KEYS:
            self.assertEqual(len(key), 32)
            self.assertNotEqual(key, bytes(32))
            self.assertIsNotNone(signing._decode(key))


class Tool(unittest.TestCase):
    """tools/sign_update.py, with a key in a temp folder (never the real one)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.key = self.root / "keys" / "update-signing.key"
        env = mock.patch.dict(os.environ, {"GLOWSTAGE_SIGNING_KEY": str(self.key)})
        env.start()
        self.addCleanup(env.stop)
        self.tool = load_tool()
        quiet = mock.patch.object(self.tool, "print", create=True)      # (what it tells the person who runs it)
        quiet.start()
        self.addCleanup(quiet.stop)

    def test_a_new_key_never_replaces_one(self):
        self.tool.new_key(self.key)
        first = self.key.read_text()
        with self.assertRaises(SystemExit):
            self.tool.new_key(self.key)
        self.assertEqual(self.key.read_text(), first)
        self.assertEqual(len(self.tool.read_key(self.key)), 32)

    def test_signs_a_zip_the_app_takes(self):
        self.key.parent.mkdir()
        self.key.write_text(f"{self.tool.KEY_HEADER}\n{SEED.hex()}\n")
        zip_path = self.root / "Glowstage-0.9.11-windows.zip"
        zip_path.write_bytes(b"PK fake zip")
        with mock.patch.object(signing, "UPDATE_KEYS", (signing.public_key(SEED),)):
            out = self.tool.sign_zip(zip_path, "0.9.11", self.key)
            self.assertEqual(out.name, "Glowstage-0.9.11-windows.zip.sig")
            self.assertEqual(signing.check(out.read_bytes()),
                             {"version": "0.9.11", "file": zip_path.name, "size": len(b"PK fake zip"),
                              "sha256": hashlib.sha256(b"PK fake zip").hexdigest()})

    def test_a_key_the_app_doesnt_trust_signs_nothing(self):
        self.key.parent.mkdir()
        self.key.write_text(f"{self.tool.KEY_HEADER}\n{OTHER.hex()}\n")
        zip_path = self.root / "Glowstage-0.9.11-windows.zip"
        zip_path.write_bytes(b"PK")
        with mock.patch.object(signing, "UPDATE_KEYS", (signing.public_key(SEED),)):
            with self.assertRaises(SystemExit):
                self.tool.sign_zip(zip_path, "0.9.11", self.key)
        self.assertFalse(zip_path.with_name(zip_path.name + ".sig").exists())

    def test_the_build_signs_and_uploads_the_signature(self):
        build = (ROOT / "tools" / "build.ps1").read_text(encoding="utf-8")
        self.assertIn("tools\\sign_update.py sign $zip $version", build)
        self.assertIn('gh release create "v$version" $zip $sig', build)


if __name__ == "__main__":
    unittest.main()
