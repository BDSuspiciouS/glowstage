import socket
import subprocess
import sys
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

    TASK = "--server --server-port $(Arg0) --localconfig"

    def setUp(self):
        self.calls = []
        self.p = OpenRGBProvider({"port": 6742}, lambda: self.calls.append(("told", self.p.status)))
        self.current = False      # is the registered task the up-to-date one (the copy in Program Files, port filled in)
        self.run_ok = True
        self.made = True          # what registering the task gives: True, False (didn't work) or None (a No)
        self.prompt_rc = 42       # what the plain administrator prompt gives (32 or less: a No)
        self.created_with = []
        self.patches = [
            mock.patch.object(openrgb_dev, "bundled_exe", lambda: EXE),
            mock.patch.object(winutil, "openrgb_task_current", lambda exe: self.current),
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

    def fake_create(self, exe, args, timeout=120):
        self.created_with.append((exe, list(args)))
        self.calls.append(("create", winutil.task_arguments(args)))
        if self.made:
            self.current = True
        return self.made

    def launch(self, port):
        self.p._launch_elevated(EXE, self.p._args(EXE, port), port)
        self.calls = [c for c in self.calls if c[0] != "told"]

    def test_a_current_task_runs_with_the_port_and_no_prompt(self):
        self.current = True
        self.launch(6750)
        self.assertEqual(self.calls, [("run", 6750)])           # (a new port: no prompt)

    def test_no_task_yet(self):
        self.launch(6742)
        self.assertEqual(self.calls, [("create", self.TASK), ("run", 6742)])
        self.assertEqual(self.created_with, [(EXE, OpenRGBProvider.TASK_ARGS)])   # (the placeholder, not a port)

    def test_a_task_from_before_is_registered_again(self):
        """A task with the port written in, or running OpenRGB where any program may change it, isn't current."""
        self.current = False
        self.launch(6742)
        self.assertEqual(self.calls, [("create", self.TASK), ("run", 6742)])

    def test_the_task_arguments_leave_the_port_to_each_start(self):
        self.assertEqual(OpenRGBProvider.TASK_ARGS, ["--server", "--server-port", winutil.PORT_ARG, "--localconfig"])

    def test_when_the_task_wont_start(self):
        self.current = True
        self.run_ok = False
        self.launch(6743)
        self.assertEqual(self.calls, [("run", 6743), ("prompt", "--server --server-port 6743 --localconfig")])   # (not registered again)

    def test_a_new_task_that_wont_start_falls_back_to_the_prompt(self):
        self.run_ok = False
        self.launch(6743)
        self.assertEqual([c[0] for c in self.calls], ["create", "run", "prompt"])

    def test_it_says_a_prompt_waits_before_it_opens(self):
        """The prompt may wait for hours behind the taskbar: the window and the tray say so meanwhile."""
        self.p._launch_elevated(EXE, self.p._args(EXE, 6742), 6742)
        self.assertEqual(self.calls[:2], [("told", "asking"), ("create", self.TASK)])
        self.assertIn("blinking shield", self.p.message)

    def test_no_prompt_when_the_task_is_current(self):
        self.current = True
        self.p._launch_elevated(EXE, self.p._args(EXE, 6750), 6750)
        self.assertNotIn(("told", "asking"), self.calls)
        self.assertEqual([c[0] for c in self.calls], ["run"])

    def test_one_no_is_enough(self):
        self.made = None
        with self.assertRaises(PermissionError) as e:
            self.launch(6742)
        self.assertEqual([c for c in self.calls if c[0] != "told"], [("create", self.TASK)])   # (no second prompt)
        self.assertIn("Restart as administrator", str(e.exception))

    def test_a_task_that_didnt_work_falls_back_to_the_prompt(self):
        self.made = False
        self.launch(6742)
        self.assertEqual([c[0] for c in self.calls], ["create", "prompt"])
        self.assertEqual(self.calls[1], ("prompt", "--server --server-port 6742 --localconfig"))

    def test_a_no_on_the_plain_prompt(self):
        self.made, self.prompt_rc = False, 5
        with self.assertRaises(PermissionError) as e:
            self.launch(6742)
        self.assertEqual(str(e.exception), openrgb_dev.DECLINED)


def _files(folder: Path, files: dict[str, bytes]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return folder


OPENRGB_FILES = {"OpenRGB.exe": b"MZ openrgb", "Qt5Core.dll": b"qt core", "plugins/readme.txt": b"plugins"}
USER = r"PC\tester"
TASK_NAME = r"Glowstage\OpenRGB"


class Task(unittest.TestCase):
    XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task><Actions Context="Author"><Exec>
<Command>C:\\Tools\\Open &amp; RGB\\OpenRGB.exe</Command>
<Arguments>--server --server-port $(Arg0) --localconfig</Arguments>
</Exec></Actions></Task>"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_reads_the_action(self):
        with mock.patch.object(winutil, "_task_xml", lambda name: self.XML):
            self.assertEqual(winutil.openrgb_task_action(),
                             (r"C:\Tools\Open & RGB\OpenRGB.exe", "--server --server-port $(Arg0) --localconfig"))
            self.assertEqual(winutil.openrgb_task_command(), r"C:\Tools\Open & RGB\OpenRGB.exe")
        with mock.patch.object(winutil, "_task_xml", lambda name: None):
            self.assertIsNone(winutil.openrgb_task_action())
            self.assertIsNone(winutil.openrgb_task_command())

    def test_reads_a_quoted_command(self):
        quoted = self.XML.replace("<Command>C:", '<Command>"C:').replace("OpenRGB.exe</Command>", 'OpenRGB.exe"</Command>')
        self.assertIn('"C:', quoted)
        with mock.patch.object(winutil, "_task_xml", lambda name: quoted):
            self.assertEqual(winutil.openrgb_task_action()[0], r"C:\Tools\Open & RGB\OpenRGB.exe")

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

    def test_a_failed_start(self):
        with mock.patch.object(winutil, "openrgb_task", lambda: r"RGB Control\OpenRGB"), \
             mock.patch.object(winutil.subprocess, "run", lambda cmd, **k: subprocess.CompletedProcess(cmd, 1)):
            self.assertFalse(winutil.run_openrgb_task(6743))

        def slow(cmd, **k):
            raise subprocess.TimeoutExpired(cmd, 30)

        with mock.patch.object(winutil, "openrgb_task", lambda: r"Glowstage\OpenRGB"), \
             mock.patch.object(winutil.subprocess, "run", slow):
            self.assertFalse(winutil.run_openrgb_task(6743))


class CreateTask(unittest.TestCase):
    """Registering the task: the elevated step is a fake here, so nothing is copied, asked or registered."""

    ARGS = ["--server", "--server-port", winutil.PORT_ARG, "--localconfig"]
    ARGUMENTS = "--server --server-port $(Arg0) --localconfig"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = _files(self.root / "Downloads" / "OpenRGB", OPENRGB_FILES)
        self.exe = self.source / "OpenRGB.exe"
        self.secure = self.root / "Program Files" / "Glowstage OpenRGB"
        self.secure_exe = self.secure / "OpenRGB.exe"
        self.code = 0
        self.action = None
        self.elevated = []
        env = {"USERDOMAIN": "PC", "USERNAME": "tester"}
        for p in (mock.patch.object(winutil, "SECURE_OPENRGB_DIR", self.secure),
                  mock.patch.object(winutil, "_run_elevated", self.fake_elevated),
                  mock.patch.object(winutil, "openrgb_task", lambda: TASK_NAME),
                  mock.patch.object(winutil, "openrgb_task_action", lambda: self.action),
                  mock.patch.dict(winutil.os.environ, env)):
            p.start()
            self.addCleanup(p.stop)

    def fake_elevated(self, program, params, timeout):
        self.elevated.append((program, params, timeout))
        return self.code

    def script(self):
        params = self.elevated[0][1]
        start = params.index('-Command "') + len('-Command "')
        self.assertTrue(params.endswith('"'))
        return params[start:-1]

    def test_it_worked_and_the_task_runs_the_copy(self):
        self.action = (str(self.secure_exe), self.ARGUMENTS)
        self.assertIs(winutil.create_openrgb_task(self.exe, self.ARGS), True)
        self.assertEqual(self.elevated[0][0], "powershell.exe")

    def test_it_worked_but_the_task_reads_back_something_else(self):
        for action in ((str(self.exe), self.ARGUMENTS), (str(self.secure_exe), "--server --server-port 6742"), None):
            self.action = action
            self.assertIs(winutil.create_openrgb_task(self.exe, self.ARGS), False)

    def test_a_no_is_not_a_failure(self):
        self.code = None
        self.assertIsNone(winutil.create_openrgb_task(self.exe, self.ARGS))

    def test_an_exit_code_means_it_didnt_work(self):
        self.code = 3
        self.action = (str(self.secure_exe), self.ARGUMENTS)    # (even when an old task happens to look right)
        self.assertIs(winutil.create_openrgb_task(self.exe, self.ARGS), False)
        self.code = -1
        self.assertIs(winutil.create_openrgb_task(self.exe, self.ARGS), False)

    def test_a_folder_far_too_big_is_never_copied(self):
        with mock.patch.object(winutil, "MAX_COPY_FILES", 1):
            self.assertIs(winutil.create_openrgb_task(self.exe, self.ARGS), False)
        self.assertEqual(self.elevated, [])                     # (no prompt for it either)

    def test_a_path_too_long_for_the_command_is_never_run(self):
        with mock.patch.object(winutil, "MAX_ELEVATED_COMMAND", 100):
            self.assertIs(winutil.create_openrgb_task(self.exe, self.ARGS), False)
        self.assertEqual(self.elevated, [])

    def test_the_command_carries_everything_it_needs(self):
        winutil.create_openrgb_task(self.exe, self.ARGS)
        _, params, timeout = self.elevated[0]
        script = self.script()
        self.assertTrue(params.startswith("-NoProfile -NonInteractive"))
        self.assertIn('-Command "', params)
        self.assertIn(winutil.tree_hash(self.source), script)
        self.assertIn(str(self.source), script)
        self.assertIn(str(self.secure), script)
        self.assertIn(USER, script)
        self.assertIn(self.ARGUMENTS, script)
        self.assertIn("robocopy", script)
        self.assertNotIn('"', script)                           # (it sits inside one pair of quotes)
        self.assertGreater(timeout, 0)

    def test_an_openrgb_already_in_the_secure_folder_is_not_copied_onto_itself(self):
        _files(self.secure, OPENRGB_FILES)
        winutil.create_openrgb_task(self.secure_exe, self.ARGS)
        script = self.script()
        self.assertNotIn("robocopy", script)
        self.assertNotIn("Remove-Item", script)                 # (a copy that doesn't match is left for the admin to see, not deleted)
        self.assertIn(winutil.tree_hash(self.secure), script)


class TaskCurrent(unittest.TestCase):
    ARGUMENTS = "--server --server-port $(Arg0) --localconfig"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = _files(self.root / "OpenRGB", OPENRGB_FILES)
        self.exe = self.source / "OpenRGB.exe"
        self.secure = self.root / "Secure"
        self.secure_exe = self.secure / "OpenRGB.exe"
        self.action = None
        for p in (mock.patch.object(winutil, "SECURE_OPENRGB_DIR", self.secure),
                  mock.patch.object(winutil, "openrgb_task_action", lambda: self.action)):
            p.start()
            self.addCleanup(p.stop)

    def test_where_the_copy_lives(self):
        self.assertEqual(winutil.secure_openrgb_exe(self.exe), self.secure_exe)

    def test_no_task(self):
        self.assertFalse(winutil.openrgb_task_current(self.exe))

    def test_a_task_for_the_source_exe(self):
        self.action = (str(self.exe), self.ARGUMENTS)
        _files(self.secure, OPENRGB_FILES)
        self.assertFalse(winutil.openrgb_task_current(self.exe))

    def test_a_task_without_the_port_placeholder(self):
        _files(self.secure, OPENRGB_FILES)
        self.action = (str(self.secure_exe), "--server --server-port 6742 --localconfig")
        self.assertFalse(winutil.openrgb_task_current(self.exe))

    def test_a_copy_that_differs_from_this_openrgb(self):
        _files(self.secure, {"OpenRGB.exe": b"MZ older openrgb"})
        self.action = (str(self.secure_exe), self.ARGUMENTS)
        self.assertFalse(winutil.openrgb_task_current(self.exe))

    def test_a_copy_that_is_gone(self):
        self.action = (str(self.secure_exe), self.ARGUMENTS)
        self.assertFalse(winutil.openrgb_task_current(self.exe))

    def test_the_same_file(self):
        _files(self.secure, OPENRGB_FILES)
        self.action = (str(self.secure_exe), self.ARGUMENTS)
        self.assertTrue(winutil.openrgb_task_current(self.exe))


class TreeHash(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_same_content_same_hash(self):
        a = _files(self.root / "a", OPENRGB_FILES)
        b = _files(self.root / "elsewhere" / "b", OPENRGB_FILES)
        h = winutil.tree_hash(a)
        self.assertRegex(h, r"^[0-9a-f]{64}$")
        self.assertEqual(h, winutil.tree_hash(b))

    def test_a_changed_byte(self):
        a = _files(self.root / "a", OPENRGB_FILES)
        b = _files(self.root / "b", {**OPENRGB_FILES, "Qt5Core.dll": b"qt cora"})
        self.assertNotEqual(winutil.tree_hash(a), winutil.tree_hash(b))

    def test_a_renamed_file(self):
        a = _files(self.root / "a", OPENRGB_FILES)
        b = _files(self.root / "b", {("Qt5Core2.dll" if k == "Qt5Core.dll" else k): v for k, v in OPENRGB_FILES.items()})
        self.assertNotEqual(winutil.tree_hash(a), winutil.tree_hash(b))

    def test_a_file_moved_into_a_folder(self):
        a = _files(self.root / "a", {"x/y.bin": b"1"})
        b = _files(self.root / "b", {"x_y.bin": b"1"})
        self.assertNotEqual(winutil.tree_hash(a), winutil.tree_hash(b))

    def test_an_extra_file(self):
        a = _files(self.root / "a", OPENRGB_FILES)
        b = _files(self.root / "b", {**OPENRGB_FILES, "evil.dll": b"x"})
        self.assertNotEqual(winutil.tree_hash(a), winutil.tree_hash(b))

    def test_names_that_start_the_same(self):
        a = _files(self.root / "a", {"abc": b"1", "abc.dll": b"2"})
        b = _files(self.root / "b", {"abc": b"2", "abc.dll": b"1"})
        self.assertRegex(winutil.tree_hash(a), r"^[0-9a-f]{64}$")
        self.assertNotEqual(winutil.tree_hash(a), winutil.tree_hash(b))

    def test_too_many_files(self):
        a = _files(self.root / "a", OPENRGB_FILES)
        with mock.patch.object(winutil, "MAX_COPY_FILES", 2):
            self.assertIsNone(winutil.tree_hash(a))
        with mock.patch.object(winutil, "MAX_COPY_FILES", 3):
            self.assertIsNotNone(winutil.tree_hash(a))

    def test_too_many_bytes(self):
        a = _files(self.root / "a", OPENRGB_FILES)
        with mock.patch.object(winutil, "MAX_COPY_BYTES", 10):
            self.assertIsNone(winutil.tree_hash(a))

    def test_a_file_that_cant_be_read(self):
        a = _files(self.root / "a", OPENRGB_FILES)
        with mock.patch.object(winutil, "_sha256", side_effect=PermissionError("locked")):
            self.assertIsNone(winutil.tree_hash(a))


@unittest.skipUnless(sys.platform == "win32", "PowerShell on Windows")
class RealPowerShell(unittest.TestCase):
    """The elevated script, run for real in a temp folder, minus the elevation and the registration."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = _files(self.root / "source", {**OPENRGB_FILES, "B.txt": b"upper", "a.txt": b"lower",
                                                    "sub/deeper/c.bin": bytes(range(200))})
        self.secure = self.root / "Program Files" / "Glowstage OpenRGB"
        p = mock.patch.object(winutil, "SECURE_OPENRGB_DIR", self.secure)
        p.start()
        self.addCleanup(p.stop)

    def run_script(self, expect):
        script = winutil.openrgb_task_script(self.source, "OpenRGB.exe", "--server --server-port $(Arg0) --localconfig",
                                             USER, TASK_NAME, expect, register=False)
        return subprocess.run("powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command \"" + script + "\"",
                              capture_output=True, text=True, timeout=120)

    def test_the_copy_matches_and_the_task_is_described(self):
        r = self.run_script(winutil.tree_hash(self.source))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(winutil.tree_hash(self.secure), winutil.tree_hash(self.source))
        self.assertTrue((self.secure / "sub" / "deeper" / "c.bin").is_file())
        xml = r.stdout
        self.assertIn("<RunLevel>HighestAvailable</RunLevel>", xml)
        self.assertIn("<LogonType>InteractiveToken</LogonType>", xml)
        self.assertIn("<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>", xml)
        self.assertIn(str(self.secure / "OpenRGB.exe").lower(), xml.lower())
        self.assertIn("$(Arg0)", xml)

    def test_a_copy_that_doesnt_match_is_removed(self):
        r = self.run_script("0" * 64)
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertFalse(self.secure.exists())

    def test_an_older_copy_is_replaced(self):
        _files(self.secure, {"stale.dll": b"old"})
        r = self.run_script(winutil.tree_hash(self.source))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.secure / "stale.dll").exists())

    def test_a_folder_and_a_user_with_curly_apostrophes(self):
        # (PowerShell takes the typographic single quotes for quotes too: they are doubled like the plain one)
        source = _files(self.root / "O’Neil‘s OpenRGB", OPENRGB_FILES)
        script = winutil.openrgb_task_script(source, "OpenRGB.exe", "--server --server-port $(Arg0) --localconfig",
                                             "PC\\René’s", TASK_NAME, winutil.tree_hash(source), register=False)
        r = subprocess.run("powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command \"" + script + "\"",
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(winutil.tree_hash(self.secure), winutil.tree_hash(source))


if __name__ == "__main__":
    unittest.main()
