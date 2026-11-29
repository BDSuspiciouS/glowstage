import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from glowstage import winutil
from glowstage.devices import openrgb_dev
from glowstage.devices.openrgb_dev import OpenRGBProvider, pick_port, port_state

EXE = Path(r"C:\Tools\OpenRGB\OpenRGB.exe")


class PortState(unittest.TestCase):
    """Can OpenRGB open its port? Asked for a moment, right before it starts."""

    def test_free_and_taken(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        port = s.getsockname()[1]
        try:
            self.assertEqual(port_state(port), "taken")
        finally:
            s.close()
        self.assertEqual(port_state(port), "free")

    def test_blocked_by_windows(self):
        class Reserved:                         # what a port in an excluded range answers
            def __init__(self, *a):
                pass

            def setsockopt(self, *a):
                pass

            def bind(self, addr):
                e = OSError(13, "An attempt was made to access a socket in a way forbidden by its access permissions")
                e.winerror = openrgb_dev.WSAEACCES
                raise e

            def close(self):
                pass

        with mock.patch.object(openrgb_dev.socket, "socket", Reserved):
            self.assertEqual(port_state(6742), "blocked")


class PickPort(unittest.TestCase):
    def test_its_own_when_it_can(self):
        self.assertEqual(pick_port(6742, lambda p: "free"), 6742)

    def test_the_first_free_one_next_to_it(self):
        blocked = set(range(6643, 6744))        # Windows keeps 6643-6743
        self.assertEqual(pick_port(6742, lambda p: "blocked" if p in blocked else "free"), 6744)

    def test_far_away_when_the_neighbours_are_gone(self):
        state = lambda p: "free" if p == 7742 else "blocked"      # noqa: E731
        self.assertEqual(pick_port(6742, state), 7742)

    def test_none_free(self):
        self.assertEqual(pick_port(6742, lambda p: "taken"), 6742)


class Provider(unittest.TestCase):
    def setUp(self):
        self.settings = {"auto_launch": True, "elevated": True, "path": "", "port": 6742}
        self.saved = []
        self.p = OpenRGBProvider(self.settings, lambda: None, lambda: self.saved.append(dict(self.settings)))

    def test_moves_and_comes_back(self):
        with mock.patch.object(openrgb_dev, "pick_port", lambda home: 6743), \
             mock.patch.object(openrgb_dev, "port_state", lambda p: "blocked"):
            self.p._choose_port()
        self.assertEqual((self.p.port, self.p.home_port), (6743, 6742))
        self.assertEqual(self.settings["moved_port"], {"from": 6742, "to": 6743})
        self.assertTrue(self.saved)
        self.assertIn("Windows keeps port 6742", self.p.port_note)
        with mock.patch.object(openrgb_dev, "pick_port", lambda home: home):
            self.p._choose_port()
        self.assertEqual(self.p.port, 6742)
        self.assertNotIn("moved_port", self.settings)
        self.assertEqual(self.p.port_note, "")

    def test_another_program(self):
        with mock.patch.object(openrgb_dev, "pick_port", lambda home: 6743), \
             mock.patch.object(openrgb_dev, "port_state", lambda p: "taken"):
            self.p._choose_port()
        self.assertIn("Another program uses port 6742", self.p.port_note)

    def test_a_move_for_another_home_doesnt_count(self):
        self.settings["moved_port"] = {"from": 6000, "to": 6001}
        self.assertEqual(self.p.port, 6742)
        self.settings["moved_port"] = "junk"
        self.assertEqual(self.p.port, 6742)
        self.settings["port"] = "junk"
        self.assertEqual(self.p.home_port, 6742)

    def test_connects_to_the_moved_port_then_its_own(self):
        self.settings["moved_port"] = {"from": 6742, "to": 6743}
        tried = []

        def client(host, port, *a, **k):
            tried.append(port)
            raise ConnectionRefusedError()

        with mock.patch.object(openrgb_dev, "OpenRGBClient", client):
            self.assertFalse(self.p._try_connect())
        self.assertEqual(tried, [6743, 6742])
        tried.clear()
        del self.settings["moved_port"]
        with mock.patch.object(openrgb_dev, "OpenRGBClient", client):
            self.p._try_connect()
        self.assertEqual(tried, [6742])

    def test_launch_uses_the_port_it_picked(self):
        self.settings["elevated"] = False
        started = []
        with mock.patch.object(OpenRGBProvider, "exe_path", lambda self: EXE), \
             mock.patch.object(openrgb_dev, "bundled_exe", lambda: EXE), \
             mock.patch.object(openrgb_dev, "openrgb_running", lambda: False), \
             mock.patch.object(OpenRGBProvider, "_detect_fan_leds", lambda self: None), \
             mock.patch.object(openrgb_dev, "pick_port", lambda home: 6743), \
             mock.patch.object(openrgb_dev, "port_state", lambda p: "blocked"), \
             mock.patch.object(openrgb_dev.subprocess, "Popen", lambda cmd, **k: started.append(cmd)):
            self.p.launch(False)
        self.assertEqual(started, [[str(EXE), "--server", "--server-port", "6743", "--localconfig"]])
        info = self.p.describe()
        self.assertEqual(info["port"], 6743)
        self.assertIn("6743", info["portNote"])

    def test_an_openrgb_that_runs_keeps_its_port(self):
        with mock.patch.object(OpenRGBProvider, "exe_path", lambda self: EXE), \
             mock.patch.object(openrgb_dev, "openrgb_running", lambda: True), \
             mock.patch.object(openrgb_dev, "pick_port", lambda home: self.fail("asked for a port")), \
             mock.patch.object(openrgb_dev.subprocess, "Popen", lambda cmd, **k: None):
            self.p.launch(False)
        self.assertEqual(self.p.port, 6742)

    def test_describe_after_a_restart(self):
        self.settings["moved_port"] = {"from": 6742, "to": 6750}
        self.assertIn("port 6750", self.p.describe()["portNote"])     # (no note from this run: still says why)
        del self.settings["moved_port"]
        self.assertEqual(self.p.describe()["portNote"], "")


class Elevated(unittest.TestCase):
    """The scheduled task that starts OpenRGB as administrator without a prompt each time."""

    def setUp(self):
        self.calls = []
        self.p = OpenRGBProvider({"port": 6742}, lambda: self.calls.append(("told", self.p.status)))
        self.action = None
        self.run_ok = True
        self.made = True          # what registering the task gives: True, False (not there in time) or None (a No)
        self.prompt_rc = 42       # what the plain administrator prompt gives (32 or less: a No)
        self.patches = [
            mock.patch.object(openrgb_dev, "bundled_exe", lambda: EXE),
            mock.patch.object(winutil, "openrgb_task_action", lambda: self.action),
            mock.patch.object(winutil, "run_openrgb_task", self.fake_run),
            mock.patch.object(winutil, "create_openrgb_task", self.fake_create),
            mock.patch.object(openrgb_dev, "ctypes", self.fake_ctypes()),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def fake_ctypes(self):
        test = self

        class Shell:
            @staticmethod
            def ShellExecuteW(hwnd, verb, exe, params, cwd, show):
                test.calls.append(("prompt", params))
                return test.prompt_rc

        return mock.Mock(windll=mock.Mock(shell32=Shell))

    def fake_run(self, port=None):
        self.calls.append(("run", port))
        return self.run_ok

    def fake_create(self, exe, args):
        self.calls.append(("create", winutil.task_arguments(args)))
        if self.made:
            self.action = (str(exe), winutil.task_arguments(args))
        return self.made

    def launch(self, port):
        self.p._launch_elevated(EXE, self.p._args(EXE, port), port)
        self.calls = [c for c in self.calls if c[0] != "told"]

    def test_a_task_from_before_whose_port_fits(self):
        self.action = (str(EXE), "--server --server-port 6742 --localconfig")
        self.launch(6742)
        self.assertEqual(self.calls, [("run", None)])           # (no new prompt for anyone whose port is fine)

    def test_a_task_from_before_and_a_new_port(self):
        self.action = (str(EXE), "--server --server-port 6742 --localconfig")
        self.launch(6743)
        self.assertEqual(self.calls, [("create", "--server --server-port $(Arg0) --localconfig"), ("run", 6743)])

    def test_a_task_with_the_port_filled_in(self):
        self.action = (str(EXE), "--server --server-port $(Arg0) --localconfig")
        self.launch(6750)
        self.assertEqual(self.calls, [("run", 6750)])           # (a new port: no prompt)

    def test_no_task_yet(self):
        self.launch(6742)
        self.assertEqual(self.calls, [("create", "--server --server-port $(Arg0) --localconfig"), ("run", 6742)])

    def test_a_task_for_another_openrgb(self):
        self.action = (r"C:\Elsewhere\OpenRGB.exe", "--server --server-port $(Arg0)")
        self.launch(6742)
        self.assertEqual(self.calls[0][0], "create")

    def test_when_the_task_wont_start(self):
        self.action = (str(EXE), "--server --server-port $(Arg0) --localconfig")
        self.run_ok = False
        self.launch(6743)
        self.assertEqual(self.calls, [("run", 6743), ("prompt", "--server --server-port 6743 --localconfig")])   # (not registered again)

    def test_it_says_a_prompt_waits_before_it_opens(self):
        """The prompt may wait for hours behind the taskbar: the window and the tray say so meanwhile."""
        self.p._launch_elevated(EXE, self.p._args(EXE, 6742), 6742)
        self.assertEqual(self.calls[:2], [("told", "asking"), ("create", "--server --server-port $(Arg0) --localconfig")])
        self.assertIn("blinking shield", self.p.message)

    def test_no_prompt_when_the_task_runs_as_it_is(self):
        self.action = (str(EXE), "--server --server-port $(Arg0) --localconfig")
        self.p._launch_elevated(EXE, self.p._args(EXE, 6750), 6750)
        self.assertNotIn(("told", "asking"), self.calls)

    def test_one_no_is_enough(self):
        self.made = None
        with self.assertRaises(PermissionError) as e:
            self.launch(6742)
        self.assertEqual([c for c in self.calls if c[0] != "told"],
                         [("create", "--server --server-port $(Arg0) --localconfig")])   # (no second prompt)
        self.assertIn("Restart as administrator", str(e.exception))

    def test_a_task_that_doesnt_turn_up_falls_back_to_the_prompt(self):
        self.made = False
        self.launch(6742)
        self.assertEqual([c[0] for c in self.calls], ["create", "prompt"])

    def test_a_no_on_the_plain_prompt(self):
        self.made, self.prompt_rc = False, 5
        with self.assertRaises(PermissionError) as e:
            self.launch(6742)
        self.assertEqual(str(e.exception), openrgb_dev.DECLINED)


class Task(unittest.TestCase):
    XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task><Actions Context="Author"><Exec>
<Command>C:\\Tools\\Open &amp; RGB\\OpenRGB.exe</Command>
<Arguments>--server --server-port $(Arg0) --localconfig</Arguments>
</Exec></Actions></Task>"""

    def setUp(self):
        # Never the real temp folder: a Windows prompt of the running Glowstage may be waiting to read
        # its own file there (that is how a test once ended up in the real task).
        self.tmp = tempfile.TemporaryDirectory()
        real = winutil.write_openrgb_task_xml
        self.written = []

        def write(exe, args, folder=None):
            path = real(exe, args, folder or Path(self.tmp.name))
            self.written.append(path)
            return path

        patch = mock.patch.object(winutil, "write_openrgb_task_xml", write)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_reads_the_action(self):
        with mock.patch.object(winutil, "_task_xml", lambda name: self.XML):
            self.assertEqual(winutil.openrgb_task_action(),
                             (r"C:\Tools\Open & RGB\OpenRGB.exe", "--server --server-port $(Arg0) --localconfig"))
            self.assertEqual(winutil.openrgb_task_command(), r"C:\Tools\Open & RGB\OpenRGB.exe")
        with mock.patch.object(winutil, "_task_xml", lambda name: None):
            self.assertIsNone(winutil.openrgb_task_action())
            self.assertIsNone(winutil.openrgb_task_command())

    def test_the_xml_has_the_placeholder(self):
        path = winutil.write_openrgb_task_xml(EXE, ["--server", "--server-port", winutil.PORT_ARG])
        self.assertIn("<Arguments>--server --server-port $(Arg0)</Arguments>", path.read_text(encoding="utf-16"))
        self.assertEqual(path.parent, Path(self.tmp.name))

    def test_each_registration_has_a_file_of_its_own(self):
        """A prompt reads its file only when it gets its Yes: a second registration can't write over it."""
        first = winutil.write_openrgb_task_xml(EXE, ["--server", "--server-port", "6742"])
        second = winutil.write_openrgb_task_xml(Path(r"C:\Else\OpenRGB.exe"), ["--server"])
        self.assertNotEqual(first, second)
        self.assertIn("--server-port 6742", first.read_text(encoding="utf-16"))

    def test_the_file_is_cleaned_up(self):
        for rc in (42, 5):     # (a Yes whose task never turns up, and a No)
            shell = mock.Mock(windll=mock.Mock(shell32=mock.Mock(ShellExecuteW=lambda *a, rc=rc: rc)))
            with mock.patch.object(winutil, "ctypes", shell), mock.patch.object(winutil, "openrgb_task", lambda: "Glowstage\\OpenRGB"), \
                 mock.patch.object(winutil, "openrgb_task_action", lambda: None):
                winutil.create_openrgb_task(EXE, ["--server"], timeout=0.01)
        self.assertEqual(len(self.written), 2)
        self.assertFalse(any(p.exists() for p in self.written))

    def test_runs_with_the_port(self):
        seen = []

        def run(cmd, **k):
            seen.append(cmd)
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch.object(winutil, "openrgb_task", lambda: r"Glowstage\OpenRGB"), \
             mock.patch.object(winutil.subprocess, "run", run):
            self.assertTrue(winutil.run_openrgb_task(6743))
            self.assertTrue(winutil.run_openrgb_task())
        script = seen[0][-1]
        self.assertEqual(seen[0][0], "powershell.exe")
        self.assertIn("GetFolder('\\Glowstage').GetTask('OpenRGB').Run('6743')", script)
        self.assertIn("$ErrorActionPreference='Stop'", script)
        self.assertEqual(seen[1], ["schtasks", "/Run", "/TN", r"Glowstage\OpenRGB"])

    def test_registering_waits_for_the_new_task(self):
        """After "Yes" the old task is still there for a moment: it waits until the new one replaced it."""
        new = (str(EXE), "--server --server-port $(Arg0)")
        answers = [(str(EXE), "--server --server-port 6742"), (str(EXE), "--server --server-port 6742"), new]
        seen = []

        def action():
            seen.append(1)
            return answers[min(len(seen) - 1, len(answers) - 1)]

        shell = mock.Mock(windll=mock.Mock(shell32=mock.Mock(ShellExecuteW=lambda *a: 42)))
        with mock.patch.object(winutil, "ctypes", shell), mock.patch.object(winutil, "openrgb_task", lambda: "Glowstage\\OpenRGB"), \
             mock.patch.object(winutil, "openrgb_task_action", action), mock.patch.object(winutil.time, "sleep", lambda s: None):
            self.assertTrue(winutil.create_openrgb_task(EXE, ["--server", "--server-port", winutil.PORT_ARG]))
            self.assertEqual(len(seen), 3)
            answers[:] = [(str(EXE), "--server --server-port 6742")]
            self.assertFalse(winutil.create_openrgb_task(EXE, ["--server", "--server-port", winutil.PORT_ARG], timeout=0.05))
        declined = mock.Mock(windll=mock.Mock(shell32=mock.Mock(ShellExecuteW=lambda *a: 5)))
        with mock.patch.object(winutil, "ctypes", declined), mock.patch.object(winutil, "openrgb_task", lambda: "Glowstage\\OpenRGB"):
            self.assertIsNone(winutil.create_openrgb_task(EXE, ["--server"]))     # (a No: not the same as "not there in time")

    def test_a_failed_start(self):
        with mock.patch.object(winutil, "openrgb_task", lambda: r"RGB Control\OpenRGB"), \
             mock.patch.object(winutil.subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 1)):
            self.assertFalse(winutil.run_openrgb_task(6743))

        def slow(cmd, **k):
            raise subprocess.TimeoutExpired(cmd, 30)

        with mock.patch.object(winutil, "openrgb_task", lambda: r"Glowstage\OpenRGB"), \
             mock.patch.object(winutil.subprocess, "run", slow):
            self.assertFalse(winutil.run_openrgb_task(6743))


if __name__ == "__main__":
    unittest.main()
