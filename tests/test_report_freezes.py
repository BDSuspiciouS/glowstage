"""The report's "Freezes and crashes" part: hang.log, crash.log, the restarts, service.log, the shutdown trace."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage import diagnostics
from tests.test_diagnostics import FakeApp


def hang(stamp, reason, extra=()):
    return [f"--- {stamp}: {reason}, 12 threads", "Thread 0x0001 (most recent call first):", *extra]


class FreezePart(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.app_dir = self.dir / "app"
        self.svc_dir = self.dir / "svc"
        self.app_dir.mkdir()
        self.svc_dir.mkdir()
        self.app = FakeApp(self.dir)
        for patch in (mock.patch.object(diagnostics, "APP_DIR", self.app_dir),
                      mock.patch.object(diagnostics, "SERVICE_DIR", self.svc_dir),
                      mock.patch.object(diagnostics, "LOG", self.dir / "none.log"),
                      mock.patch.object(diagnostics.servicelink, "describe", lambda: self.state)):
            patch.start()
            self.addCleanup(patch.stop)
        self.state = {"installed": False, "running": False}

    def tearDown(self):
        self.app.manager._stop.set()
        self.tmp.cleanup()

    def put(self, name, text, folder=None):
        (folder or self.app_dir).joinpath(name).write_text(text, encoding="utf-8")

    def text(self):
        return diagnostics.report(self.app)

    def test_nothing_written_yet(self):
        t = self.text()
        self.assertIn("Freezes and crashes:", t)
        self.assertIn("hang.log: none", t)
        self.assertIn("No crash recorded.", t)
        self.assertIn("Started again after a frozen window: never.", t)
        self.assertNotIn("service.log", t)
        self.assertNotIn("shutdown-trace", t)
        self.assertLess(t.index("Freezes and crashes:"), t.index("No warnings in the log."))

    def test_only_the_last_hang_dump(self):
        self.put("hang.log", "\n".join(["", *hang("2026-12-01 10:00:00", "old freeze", ["  File old.py"]),
                                         "", *hang("2026-12-01 12:30:00", "window did not answer", ["  File \"ui.py\", line 5"])]))
        t = self.text()
        self.assertIn("window did not answer, 12 threads", t)
        self.assertIn('File "ui.py"', t)
        self.assertNotIn("old freeze", t)
        self.assertNotIn("old.py", t)

    def test_hang_dump_is_capped(self):
        self.put("hang.log", "\n".join(hang("2026-12-01 12:30:00", "stuck", [f"  File f{i}.py" for i in range(1000)])))
        t = self.text()
        self.assertIn("File f100.py", t)
        self.assertNotIn("File f600.py", t)
        self.assertIn("more lines left out", t)
        self.assertLess(len(t.splitlines()), 600)

    def test_a_huge_hang_log_is_read_from_its_end(self):
        old = "\n".join(hang("2026-11-01 00:00:00", "ancient", ["x" * 100] * 10)) + "\n"
        filler = ("  File filler.py\n" * 40000)
        self.put("hang.log", old + filler + "\n".join(hang("2026-12-01 09:00:00", "newest")))
        t = self.text()
        self.assertIn("newest, 12 threads", t)
        self.assertNotIn("ancient", t)
        self.assertLess(len(t), 80000)

    def test_crash_log_with_only_started_lines_is_no_crash(self):
        self.put("crash.log", "\n--- started 2026-12-01 10:00:00\n\n--- started 2026-12-01 11:00:00\n")
        t = self.text()
        self.assertIn("No crash recorded.", t)
        self.assertNotIn("started 2026", t)

    def test_crash_log_shows_the_last_real_block(self):
        self.put("crash.log", "\n--- started 2026-12-01 09:00:00\nFatal Python error: old crash\n"
                              "\n--- started 2026-12-01 10:00:00\nFatal Python error: Access violation\n  File drv.py\n"
                              "\n--- started 2026-12-01 11:00:00\n")
        t = self.text()
        self.assertIn("Fatal Python error: Access violation", t)
        self.assertIn("2026-12-01 10:00:00", t)
        self.assertNotIn("old crash", t)
        self.assertNotIn("No crash recorded.", t)

    def test_crash_block_is_capped(self):
        self.put("crash.log", "--- started 2026-12-01 10:00:00\n" + "\n".join(f"  File c{i}.py" for i in range(500)))
        t = self.text()
        self.assertIn("File c10.py", t)
        self.assertNotIn("File c300.py", t)
        self.assertIn("more lines left out", t)

    def test_restart_times_are_readable(self):
        first = time.mktime((2026, 12, 1, 14, 5, 6, 0, 0, -1))
        self.put("frozen-restarts.json", json.dumps([first, first + 600]))
        t = self.text()
        self.assertIn("2026-12-01 14:05:06", t)
        self.assertIn("2026-12-01 14:15:06", t)
        self.assertNotIn(str(int(first)), t)

    def test_a_broken_restart_file_is_one_line(self):
        self.put("frozen-restarts.json", "{not json")
        t = self.text()
        self.assertIn("Started again after a frozen window: can't be read", t)
        self.put("frozen-restarts.json", json.dumps({"a": 1}))
        self.assertIn("never", self.text())

    def test_service_log_only_when_installed(self):
        self.put("service.log", "\n".join(f"2026-12-01 10:00:{i % 60:02d} INFO line {i}" for i in range(100)), self.svc_dir)
        self.assertNotIn("service.log", self.text())
        self.state = {"installed": True, "running": True}
        t = self.text()
        self.assertIn("service.log, the last lines:", t)
        self.assertIn("line 99", t)
        self.assertIn("line 60", t)
        self.assertNotIn("line 59", t)
        self.assertIn("Service: running", t)
        self.state = {"installed": True, "running": False}
        self.assertIn("Service: not running", self.text())

    def test_installed_service_without_a_log(self):
        self.state = {"installed": True, "running": False}
        self.assertIn("service.log: none", self.text())

    def test_shutdown_trace_only_when_not_empty(self):
        self.put("shutdown-trace.txt", "")
        self.assertNotIn("shutdown-trace", self.text())
        self.put("shutdown-trace.txt", "\n".join(f"step {i}" for i in range(200)))
        t = self.text()
        self.assertIn("shutdown-trace.txt, the last lines:", t)
        self.assertIn("step 199", t)
        self.assertNotIn("step 100\n", t)

    def test_an_unreadable_file_is_one_line_and_the_report_goes_on(self):
        self.put("hang.log", "\n".join(hang("2026-12-01 12:30:00", "stuck")))
        self.put("crash.log", "x")
        self.put("shutdown-trace.txt", "x")
        self.state = {"installed": True, "running": True}
        self.put("service.log", "x", self.svc_dir)
        real = open

        def locked(path, *a, **k):
            if Path(path).suffix in (".log", ".txt") and Path(path).parent in (self.app_dir, self.svc_dir):
                raise PermissionError(13, "locked")
            return real(path, *a, **k)

        with mock.patch("builtins.open", locked):
            t = self.text()
        self.assertIn("hang.log: can't be read (PermissionError)", t)
        self.assertIn("crash.log: can't be read (PermissionError)", t)
        self.assertIn("service.log: can't be read (PermissionError)", t)
        self.assertIn("shutdown-trace.txt: can't be read (PermissionError)", t)
        self.assertIn("Lights: 2", t)

    def test_a_folder_instead_of_a_file_does_not_break_it(self):
        (self.app_dir / "hang.log").mkdir()
        self.assertIn("hang.log: can't be read", self.text())

    def test_the_user_name_is_shortened_in_the_new_parts(self):
        home = str(Path.home())
        self.put("hang.log", "\n".join(hang("2026-12-01 12:30:00", "stuck", [f'  File "{home}\\proj\\ui.py", line 3',
                                                                         '  File "C:\\Users\\Someone Else\\x.py", line 4'])))
        self.put("crash.log", f"--- started 2026-12-01 10:00:00\nFatal {home}\\drv.dll\n")
        self.put("shutdown-trace.txt", f"closing {home}\\data")
        self.state = {"installed": True, "running": True}
        self.put("service.log", f"2026-12-01 10:00:00 INFO opened {home}\\x", self.svc_dir)
        t = self.text()
        self.assertIn("%USERPROFILE%", t)
        self.assertIn("C:\\Users\\<user>\\x.py", t)
        for name in {Path.home().name, "Someone Else"}:
            self.assertNotIn(name, t)

    def test_the_issue_link_keeps_the_warnings_and_shortens_the_dump(self):
        self.put("hang.log", "\n".join(hang("2026-12-01 12:30:00", "stuck", [f"  File f{i}.py" for i in range(1000)])))
        log = self.dir / "w.log"
        log.write_text("2026-12-01 12:00:00,000 ERROR glowstage.api: broke\n", encoding="utf-8")
        with mock.patch.object(diagnostics, "LOG", log):
            url = diagnostics.issue_url(self.text())
        self.assertLess(len(url), 8000)
        self.assertIn("broke", __import__("urllib.parse").parse.unquote_plus(url))


if __name__ == "__main__":
    unittest.main()
