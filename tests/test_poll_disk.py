"""The window asks for its state every second. Nothing in that answer may wait for the disk or the network: a disk that was
asleep or busy once kept the window waiting for seconds. What is asked there is looked up on a thread of its own (looked.py)."""
import itertools
import logging
import sys
import threading
import time
import types
import unittest
from unittest import mock

from glowstage import genre_install, remote, updater
from glowstage.api import Api
from glowstage.looked import Looked
from tests import test_api_inputs        # (the module, not its class: the tests in it would run here a second time)

WAITS = 1.5        # seconds: far more than looked.WAIT, far less than the "disk" of these tests takes


def wait_for(check, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


class WhatThePollAsks(unittest.TestCase):
    # (the registry is in memory, and the PC's name needs no network)
    FINE = {"winreg.OpenKey", "winreg.QueryValueEx", "winreg.CloseKey", "winreg.__exit__", "_socket.gethostname"}
    DISK = {"nt", "_io", "io", "winreg", "_winapi", "_ssl"}
    NO_WAIT = {"fspath", "getpid", "getppid", "urandom", "cpu_count", "write", "flush", "read", "getvalue", "StringIO", "BytesIO",
               "_path_splitroot", "_path_normpath", "_path_isdevdrive"}

    def test_nothing_waits_for_the_disk_or_the_network(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        helper = test_api_inputs.ApiInputs("test_every_method_with_arguments_is_in_the_table")
        self.addCleanup(helper.doCleanups)
        for p in helper.stubs():
            p.start()
            self.addCleanup(p.stop)
        app, _ = helper.build()
        app.updater = updater.Updater(lambda: None, lambda: None)
        app.config["remote"].update(on=True, token="t" * 22)
        app.remote = remote.Remote(app.manager, app.config)
        app.remote._server = types.SimpleNamespace(server_address=("0.0.0.0", 50000))
        self.addCleanup(setattr, app.remote, "_server", None)
        api, seen = Api(app), set()
        self.assertTrue(api.get_state()["ok"])

        def watch(frame, event, arg):
            if event != "c_call":
                return
            of = getattr(arg, "__self__", None)
            module = getattr(arg, "__module__", None) or type(of).__module__
            network = module in ("_socket", "socket") or type(of).__module__ in ("_socket", "socket")
            if (module in self.DISK or network) and arg.__name__ not in self.NO_WAIT:
                name = f"{module}.{arg.__name__}"
                if name not in self.FINE:
                    seen.add(f"{name} ({frame.f_code.co_filename}:{frame.f_lineno})")

        real, later = time.monotonic, itertools.count(1)
        shift = [0.0]
        with mock.patch.object(time, "monotonic", lambda: real() + shift[0]), \
                mock.patch.object(remote, "lan_ip", return_value="192.168.1.5"):
            for ask in (lambda: api.get_state(app.manager.revision), api.get_state) * 3:
                shift[0] = next(later) * 120.0           # (every answer that is kept for a while is old by now)
                sys.setprofile(watch)                    # (this thread only: a look on a thread of its own may take its time)
                try:
                    answer = ask()
                finally:
                    sys.setprofile(None)
                self.assertTrue(answer["ok"], answer)
        self.assertEqual(sorted(seen), [], "asked on the window's own call: keep the answer with looked.Looked")


class SlowLook(unittest.TestCase):
    def setUp(self):
        self.gate = threading.Event()
        self.gate.set()
        self.addCleanup(self.gate.set)
        self.says, self.looks = "one", 0

    def look(self):
        self.looks += 1
        found = self.says
        self.gate.wait(10)
        if isinstance(found, Exception):
            raise found
        return found

    def quick(self, ask):
        started = time.monotonic()
        answer = ask()
        self.assertLess(time.monotonic() - started, WAITS)
        return answer

    def test_kept_then_asked_again(self):
        kept = Looked(self.look, "none", every=60, name="t")
        self.assertTrue(wait_for(lambda: kept.get() == "one"))
        self.assertTrue(kept.known)
        self.says = "two"
        self.assertEqual([kept.get() for _ in range(5)], ["one"] * 5)
        self.assertEqual(self.looks, 1)
        kept._at -= 61
        self.assertTrue(wait_for(lambda: kept.get() == "two"))
        self.assertEqual(self.looks, 2)

    def test_a_slow_look_gives_the_answer_from_before_and_runs_once(self):
        kept = Looked(self.look, "none", every=60, name="t")
        self.gate.clear()
        self.assertEqual([self.quick(kept.get) for _ in range(5)], ["none"] * 5)
        self.assertFalse(kept.known)
        self.assertEqual(self.looks, 1)
        self.gate.set()
        self.assertTrue(wait_for(lambda: kept.get() == "one"))

    def test_a_look_from_before_a_change_has_no_say(self):
        kept = Looked(self.look, "none", every=60, name="t")
        self.gate.clear()
        self.quick(kept.get)
        kept.again()
        self.says = "two"
        self.quick(kept.get)
        self.gate.set()
        self.assertTrue(wait_for(lambda: kept.get() == "two"))
        time.sleep(0.05)
        self.assertEqual(kept.get(), "two")

    def test_a_look_that_fails_keeps_the_answer_and_waits_for_its_turn(self):
        kept = Looked(self.look, "none", every=60, name="t")
        self.assertTrue(wait_for(lambda: kept.get() == "one"))
        self.says = OSError("odd")
        kept._at -= 61
        self.assertEqual(kept.get(), "one")
        self.assertTrue(wait_for(lambda: kept._looking is None))
        self.assertEqual((kept.get(), self.looks), ("one", 2))

    def test_the_genre_ai_and_the_phone_remotes_address(self):
        self.gate.clear()
        with mock.patch.object(genre_install, "_installed", Looked(lambda: genre_install.installed(), False, every=60, name="t")), \
                mock.patch.object(genre_install, "installed", self.look):
            self.says = True
            self.assertFalse(self.quick(genre_install.describe)["installed"])
            self.gate.set()
            self.assertTrue(wait_for(lambda: genre_install.describe()["installed"]))
        config = types.SimpleNamespace(data={"remote": {"on": True, "port": 0, "token": "tok"}}, save_soon=lambda: None)
        r = remote.Remote(None, config)
        r._server = types.SimpleNamespace(server_address=("0.0.0.0", 8123))
        self.gate.clear()
        with mock.patch.object(remote, "lan_ip", self.look):
            self.says = ""
            self.assertEqual((self.quick(r.describe)["url"], r.describe()["error"]), ("", ""))     # (not looked up yet: "Starting…", no complaint)
            self.gate.set()
            self.assertTrue(wait_for(lambda: r.describe()["error"] == "This PC isn't on a network"))
            self.says = "192.168.1.5"
            r._ip.again()
            self.assertTrue(wait_for(lambda: r.describe()["url"] == "http://192.168.1.5:8123/?k=tok"))

    def test_the_genre_ai_looks_again_after_it_is_removed(self):
        with mock.patch.object(genre_install, "FILES", ()), mock.patch.object(genre_install._installed, "again") as again:
            genre_install.remove()
        again.assert_called_once()


if __name__ == "__main__":
    unittest.main()
