"""Setup → App is calmer (one row per setting, a short line inside the row, the rare rows folded) and says whether
Glowstage Service can be reached, with a "Restart Glowstage Service" button when it can't.

The page is drawn from the real glowstage/ui/setup.js with Node (tests/setup_app_calm_runner.js). The restart is
tested with the Windows call faked: no prompt is ever shown, no service is touched, and nothing runs elevated."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import api as api_module
from glowstage import paths, servicelink, winutil
from glowstage.servicelink import ServiceState

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_app_calm_runner.js"
SETUP = (ROOT / "glowstage" / "ui" / "setup.js").read_text(encoding="utf-8")
MOCK = (ROOT / "glowstage" / "ui" / "mock.js").read_text(encoding="utf-8")

RUNNING = {"setup": True, "installed": True, "running": True, "reachable": True}
STUCK = {"setup": True, "installed": True, "running": True, "reachable": False}
STOPPED = {"setup": True, "installed": True, "running": False, "reachable": True}
MISSING = {"setup": True, "installed": False, "running": False, "reachable": True}
ZIP = {"setup": False, "installed": False, "running": False}


def draw(service=None, **more):
    case = {"service": service, **more}
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def visible(r):
    return [row for row in r["rows"] if not row["folded"]]


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Rows(unittest.TestCase):
    KEYS = ["theme", "ui_zoom", "show_strobe", "soft_flashes", "close_to_tray", "autostart", "", "check_updates", "auto-update",
            "hotkeys"]                                                              # ("" is the row with the version)

    def test_every_setting_is_one_row_in_view_in_its_order(self):
        r = draw(ZIP)
        self.assertEqual([row["key"] for row in visible(r)][:len(self.KEYS)], self.KEYS)

    def test_a_row_has_its_title_and_at_most_a_short_line_in_the_same_row(self):
        for row in visible(draw(ZIP)):
            if "open source" in row["title"] or "no ads" in row["title"]:
                continue                                                  # (the version and support rows are not settings)
            with self.subTest(row=row["key"]):
                self.assertTrue(row["title"])
                self.assertLessEqual(len(row["sub"].split()), 20)
                self.assertLessEqual(len(row["title"].split()), 12)

    def test_no_loose_paragraph_sits_between_the_rows_of_a_plain_setup(self):
        self.assertEqual(draw(ZIP)["paragraphs"], [])
        self.assertEqual(draw(ZIP, settings={"soft_flashes": True, "hotkeys": True})["paragraphs"], [])

    def test_the_rare_rows_are_folded_and_nothing_was_removed(self):
        r = draw(ZIP)
        self.assertEqual(r["folds"], ["More: color-blind friendly signals",
                                      "More: start hidden, restore my lights, lights when Windows starts and shuts down",
                                      "Keyboard keys: change hotkeys, Caps Lock, microphone mute, signals, volume, timers, game keys",
                                      "Advanced: check my setup, report a problem, restart, command line"])
        folded = [row["key"] for row in r["rows"] if row["folded"]]
        self.assertEqual(folded, ["colorblind_signals", "start_minimized", "restore_on_launch", "lights_on_at_startup",
                                  "pc_lights_off_at_shutdown", "room_lights_off_at_shutdown", "change-keys"])

    def test_the_switches_and_choices_are_the_rows_own_controls(self):
        by = {row["key"]: row for row in draw(ZIP)["rows"]}
        self.assertEqual(by["theme"]["controls"], ["select"])
        self.assertEqual(by["ui_zoom"]["controls"], ["select"])
        self.assertEqual(by["autostart"]["controls"], ["input"])
        self.assertEqual(by["change-keys"]["controls"], ["Change keys"])

    def test_help_and_about_are_two_rows_and_the_version_has_its_own(self):
        r = draw(ZIP)
        tail = visible(r)[-2:]
        self.assertEqual(tail[0]["controls"], ["Show the welcome tour", "Keyboard shortcuts"])
        self.assertEqual(tail[1]["controls"], ["Project page", "♥ Support Glowstage"])
        version = [row for row in visible(r) if "free and open source" in row["title"]]
        self.assertEqual(len(version), 1)
        self.assertIn("Check for updates", version[0]["controls"])

    def test_the_privacy_line_of_the_update_check_stays(self):
        by = {row["key"]: row for row in visible(draw(ZIP))}
        self.assertIn("sends nothing about you", by["check_updates"]["sub"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class ServiceRow(unittest.TestCase):
    def line(self, service):
        r = draw(service)
        rows = [row for row in r["rows"] if row["key"] in ("running", "unreachable", "stopped")]
        return rows[0] if rows else None, r

    def test_no_line_and_no_button_for_the_zip_or_a_source_checkout(self):
        for service in (ZIP, {}, None):
            with self.subTest(service=service):
                row, r = self.line(service)
                self.assertIsNone(row)
                self.assertFalse(r["button"])

    def test_running_and_reachable_has_no_button(self):
        row, r = self.line(RUNNING)
        self.assertEqual(row["key"], "running")
        self.assertEqual(row["controls"], [])
        self.assertFalse(r["button"])

    def test_not_running_has_the_button(self):
        row, r = self.line(STOPPED)
        self.assertEqual(row["key"], "stopped")
        self.assertEqual(row["title"], "Glowstage Service isn't running")
        self.assertEqual(row["controls"], ["Restart Glowstage Service"])
        self.assertTrue(r["button"])

    def test_running_but_not_reachable_has_the_button(self):
        row, r = self.line(STUCK)
        self.assertEqual(row["key"], "unreachable")
        self.assertIn("doesn't answer", row["title"])
        self.assertEqual(row["controls"], ["Restart Glowstage Service"])

    def test_a_window_a_version_behind_that_sends_no_reachable_flag_counts_as_reachable(self):
        row, _ = self.line({"setup": True, "installed": True, "running": True})
        self.assertEqual(row["key"], "running")
        self.assertEqual(row["controls"], [])

    def test_not_installed_has_no_button_but_says_to_run_the_setup_again(self):
        row, r = self.line(MISSING)
        self.assertEqual(row["key"], "stopped")
        self.assertIn("Run the setup again", row["sub"])
        self.assertFalse(r["button"])

    def test_the_button_asks_the_backend_once_and_the_page_redraws(self):
        r = draw(STOPPED, click=True, reply={"ok": True, "result": {"state": "done", "text": "Glowstage Service restarted."}})
        self.assertEqual(r["calls"], [["restart_service"]])
        self.assertEqual(r["toasts"][-1], ["Glowstage Service restarted.", False])
        self.assertEqual((r["refreshed"], r["sig"], r["disabledAfter"]), (1, "", False))

    def test_a_cancelled_prompt_is_said_quietly(self):
        r = draw(STUCK, click=True, reply={"ok": True, "result": {"state": "cancelled", "text": "Cancelled: Glowstage Service wasn't restarted."}})
        self.assertEqual(r["toasts"][-1], ["Cancelled: Glowstage Service wasn't restarted.", False])

    def test_a_failed_restart_and_a_failed_call_are_said_as_trouble(self):
        r = draw(STOPPED, click=True, reply={"ok": True, "result": {"state": "failed", "text": "Glowstage Service didn't restart."}})
        self.assertEqual(r["toasts"][-1], ["Glowstage Service didn't restart.", True])
        r = draw(STOPPED, click=True, reply={"ok": False, "error": "Glowstage took too long to answer"})
        self.assertEqual(r["toasts"][-1], ["Glowstage took too long to answer", True])

    def test_the_call_gets_time_for_the_prompt_and_the_mock_knows_it(self):
        app = (ROOT / "glowstage" / "ui" / "app.js").read_text(encoding="utf-8")
        self.assertRegex(app, r"restart_service: \d+")
        self.assertIn("restart_service:", MOCK)
        self.assertIn("service=stuck", MOCK)
        self.assertIn('service: ["setup", "installed", "running", "reachable"]', SETUP)


class RestartCommand(unittest.TestCase):
    """winutil.restart_service: the one thing that runs elevated, with the Windows call faked."""

    def test_the_command_names_the_service_from_paths(self):
        self.assertEqual(winutil.service_restart_params(),
                         f'-NoProfile -WindowStyle Hidden -Command "Restart-Service -Name {paths.SERVICE_NAME} -Force"')
        self.assertEqual(paths.SERVICE_NAME, "GlowstageService")

    def test_the_name_is_never_typed_twice(self):
        for file in ("winutil.py", "api.py"):
            text = (ROOT / "glowstage" / file).read_text(encoding="utf-8")
            self.assertNotIn('"GlowstageService"', text, file)
        self.assertNotIn("GlowstageService", SETUP)

    def test_a_name_that_could_carry_a_second_command_is_refused(self):
        for name in ("", "a b", "x;calc", 'x" -Force; calc "', "x&y"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                winutil.service_restart_params(name)

    def test_it_runs_powershell_as_administrator_once_with_that_command(self):
        with mock.patch.object(winutil, "_run_elevated", return_value=0) as run:
            self.assertIs(winutil.restart_service(), True)
        run.assert_called_once_with(winutil.system_program(r"WindowsPowerShell\v1.0\powershell.exe"), winutil.service_restart_params(), 60.0)

    def test_the_program_run_as_administrator_is_windows_own_never_one_on_path(self):
        exe = winutil.system_program(r"WindowsPowerShell\v1.0\powershell.exe")
        self.assertTrue(exe.lower().endswith(r"\system32\windowspowershell\v1.0\powershell.exe"), exe)
        self.assertRegex(exe, r"^[A-Za-z]:\\")                          # (a full path: nothing is looked up on PATH)

    def test_a_no_at_the_prompt_is_none_and_a_failure_is_false(self):
        with mock.patch.object(winutil, "_run_elevated", return_value=None):
            self.assertIsNone(winutil.restart_service())
        for code in (1, -1, 5):
            with self.subTest(code=code), mock.patch.object(winutil, "_run_elevated", return_value=code):
                self.assertIs(winutil.restart_service(), False)

    def test_the_windows_call_is_the_runas_verb_and_a_cancelled_prompt_comes_back_as_none(self):
        seen = {}
        shell32 = mock.MagicMock()

        def execute(arg):
            info = arg._obj
            seen.update(verb=info.lpVerb, file=info.lpFile, params=info.lpParameters, show=info.nShow)
            return 0        # (ShellExecuteExW failed ...)

        shell32.ShellExecuteExW.side_effect = execute
        with mock.patch.object(winutil.ctypes, "WinDLL", side_effect=lambda name, **kw: shell32 if name == "shell32" else mock.MagicMock()), \
                mock.patch.object(winutil.ctypes, "get_last_error", return_value=1223):        # (... because the prompt got a No)
            self.assertIsNone(winutil.restart_service())
        self.assertTrue(seen.pop("file").lower().endswith(r"\system32\windowspowershell\v1.0\powershell.exe"))
        self.assertEqual(seen, {"verb": "runas", "params": winutil.service_restart_params(), "show": 0})


class ApiCall(unittest.TestCase):
    def api(self):
        api = api_module.Api.__new__(api_module.Api)
        api._app = SimpleNamespace()
        return api

    def call(self, installed, answer):
        with mock.patch.object(api_module, "SETUP_INSTALLED", installed), \
                mock.patch.object(winutil, "restart_service", return_value=answer) as run, \
                mock.patch.object(servicelink, "forget") as forget:
            out = self.api().restart_service()
        return out, run, forget

    def test_done_cancelled_and_failed(self):
        out, run, forget = self.call(True, True)
        self.assertEqual((out["ok"], out["result"]["state"]), (True, "done"))
        run.assert_called_once_with()
        forget.assert_called_once_with()
        out, _, _ = self.call(True, None)
        self.assertEqual((out["ok"], out["result"]["state"]), (True, "cancelled"))
        self.assertIn("wasn't restarted", out["result"]["text"])
        out, _, _ = self.call(True, False)
        self.assertEqual((out["ok"], out["result"]["state"]), (True, "failed"))

    def test_the_zip_and_a_source_checkout_never_ask_windows(self):
        out, run, _ = self.call(False, True)
        self.assertFalse(out["ok"])
        run.assert_not_called()

    def test_the_window_can_call_it_and_the_mock_has_it(self):
        self.assertTrue(callable(getattr(api_module.Api, "restart_service")))


class Reachable(unittest.TestCase):
    """servicelink.describe(): "reachable" is false when the service runs but the last call to it got no answer."""

    def setUp(self):
        servicelink.forget()
        self.addCleanup(servicelink.forget)
        patches = [mock.patch.object(servicelink, "_state", return_value=ServiceState(True, True, 4242))]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def ask(self, **kw):
        with mock.patch.object(servicelink, "_exchange", **kw):
            return servicelink.status()

    def test_it_is_reachable_until_a_call_finds_otherwise(self):
        self.assertTrue(servicelink.describe()["reachable"])

    def test_a_pipe_that_can_not_be_reached_or_does_not_answer_makes_it_false_and_an_answer_makes_it_true_again(self):
        for failure in (OSError("pipe gone"), TimeoutError()):
            with self.subTest(failure=type(failure).__name__):
                self.assertIsNone(self.ask(side_effect=failure))
                self.assertEqual(servicelink.describe(), {"installed": True, "running": True, "reachable": False})
                self.assertTrue(self.ask(return_value=b'{"ok":true}'))
                self.assertTrue(servicelink.describe()["reachable"])

    def test_a_service_that_says_no_is_still_reachable(self):
        self.assertIsNone(self.ask(return_value=b'{"ok":false,"error":"no"}'))
        self.assertTrue(servicelink.describe()["reachable"])

    def test_a_service_that_does_not_run_is_not_called_unreachable(self):
        self.assertIsNone(self.ask(side_effect=OSError("pipe gone")))
        with mock.patch.object(servicelink, "_state", return_value=ServiceState(True, False, 0)):
            self.assertEqual(servicelink.describe(), {"installed": True, "running": False, "reachable": True})

    def test_forgetting_it_after_a_restart_starts_over(self):
        self.assertIsNone(self.ask(side_effect=OSError("pipe gone")))
        servicelink.forget()
        self.assertTrue(servicelink.describe()["reachable"])


if __name__ == "__main__":
    unittest.main()
