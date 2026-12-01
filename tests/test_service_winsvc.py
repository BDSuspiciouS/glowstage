"""winsvc.py's thin wrappers, with fake DLLs: what needs administrator rights or a real service (the
service control manager, WTSQueryUserToken, CreateProcessAsUserW, a DACL on a protected folder) can't be
run here, so these tests look at the arguments each wrapper makes its Windows calls with, the order, and
that every handle it opens is closed again, also when a call fails. They don't prove Windows accepts them.
"""

import ctypes
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from glowstage import winsvc


def fake_dlls(**groups):
    base = {"kernel32": SimpleNamespace(), "advapi32": SimpleNamespace(), "wtsapi32": SimpleNamespace(), "userenv": SimpleNamespace()}
    base.update({k: SimpleNamespace(**v) for k, v in groups.items()})
    return mock.patch.object(winsvc, "dlls", return_value=SimpleNamespace(**base))


class Dacl(unittest.TestCase):
    def setUp(self):
        self.calls = []

    def groups(self, set_result=0):
        calls = self.calls

        def convert(sddl, rev, ppsd, n):
            calls.append(("convert", sddl, rev))
            ppsd._obj.value = 111
            return 1

        def get_dacl(psd, present, dacl, defaulted):
            calls.append(("get_dacl", psd.value))
            present._obj.value, dacl._obj.value = 1, 222
            return 1

        def set_info(path, kind, info, owner, group, dacl, sacl):
            calls.append(("set", path, kind, hex(info), owner, group, dacl.value, sacl))
            return set_result
        return {"advapi32": dict(ConvertStringSecurityDescriptorToSecurityDescriptorW=convert, GetSecurityDescriptorDacl=get_dacl,
                                 SetNamedSecurityInfoW=set_info),
                "kernel32": dict(LocalFree=lambda h: calls.append(("free", h.value)))}

    def test_the_permissions_replace_what_was_there_and_do_not_inherit(self):
        with fake_dlls(**self.groups()):
            winsvc.set_protected_dacl(r"C:\ProgramData\Glowstage\Service", "D:P(A;;GA;;;SY)")
        self.assertEqual(self.calls, [("convert", "D:P(A;;GA;;;SY)", 1), ("get_dacl", 111),
                                      ("set", r"C:\ProgramData\Glowstage\Service", winsvc.SE_FILE_OBJECT, "0x80000004", None, None, 222, None),
                                      ("free", 111)])

    def test_a_refused_change_is_an_error_and_the_descriptor_is_still_freed(self):
        with fake_dlls(**self.groups(set_result=5)), self.assertRaisesRegex(OSError, "Windows error 5"):
            winsvc.set_protected_dacl("C:\\x", "D:P")
        self.assertEqual(self.calls[-1], ("free", 111))

    def test_the_owner_comes_back_as_a_sid_string(self):
        freed = []

        def get_info(path, kind, info, ppowner, group, dacl, sacl, ppsd):
            freed.append(("get", path, kind, info))
            ppowner._obj.value, ppsd._obj.value = 5, 6
            return 0

        def to_string(sid, ptext):
            ptext._obj.value = "S-1-5-18"
            return 1
        with fake_dlls(advapi32=dict(GetNamedSecurityInfoW=get_info, ConvertSidToStringSidW=to_string),
                       kernel32=dict(LocalFree=lambda h: freed.append(("free", getattr(h, "value", h))))):
            self.assertEqual(winsvc.owner_sid("C:\\x"), "S-1-5-18")
        self.assertEqual(freed[0], ("get", "C:\\x", winsvc.SE_FILE_OBJECT, winsvc.OWNER_SECURITY_INFORMATION))
        self.assertIn(("free", 6), freed)

    def test_an_owner_that_cannot_be_read_is_none(self):
        with fake_dlls(advapi32=dict(GetNamedSecurityInfoW=lambda *a: 5)):
            self.assertIsNone(winsvc.owner_sid("C:\\x"))


class StartInSession(unittest.TestCase):
    def setUp(self):
        self.calls, self.closed, self.created = [], [], {}

    def groups(self, token_ok=True, create_ok=True, env_ok=True):
        calls, closed = self.calls, self.closed

        def query_token(session, ptoken):
            calls.append(("token", session))
            if token_ok:                    # (a call that fails makes no handle)
                ptoken._obj.value = 11
            return int(token_ok)

        def dup(token, access, attrs, level, kind, pnew):
            calls.append(("dup", token.value, hex(access), attrs, level, kind))
            pnew._obj.value = 22
            return 1

        def env(penv, token, inherit):
            calls.append(("env", token.value, inherit))
            penv._obj.value = 33
            return int(env_ok)

        def create(token, app, cmd, pa, ta, inherit, flags, environment, cwd, psi, ppi):
            self.created.update(app=app, cmd=cmd.value, flags=hex(flags), env=environment.value, cwd=cwd,
                                desktop=psi._obj.lpDesktop, cb=psi._obj.cb, inherit=inherit, token=token.value, pa=pa, ta=ta)
            if create_ok:
                ppi._obj.hProcess, ppi._obj.hThread, ppi._obj.dwProcessId = 31, 32, 5150
            return int(create_ok)
        return {"wtsapi32": dict(WTSQueryUserToken=query_token),
                "advapi32": dict(DuplicateTokenEx=dup, CreateProcessAsUserW=create),
                "userenv": dict(CreateEnvironmentBlock=env, DestroyEnvironmentBlock=lambda e: calls.append(("destroy_env", e.value))),
                "kernel32": dict(CloseHandle=lambda h: closed.append(h))}

    def test_the_users_token_environment_and_desktop_are_used_and_everything_is_closed(self):
        with fake_dlls(**self.groups()):
            pid = winsvc.start_in_session(3, r"C:\Program Files\Glowstage\Glowstage.exe", ["--minimized", "--restarted"],
                                          r"C:\Program Files\Glowstage")
        self.assertEqual(pid, 5150)
        self.assertEqual(self.calls, [("token", 3), ("dup", 11, "0x2000000", None, 2, 1), ("env", 22, False), ("destroy_env", 33)])
        self.assertEqual(self.created, dict(app=r"C:\Program Files\Glowstage\Glowstage.exe",
                                            cmd='"C:\\Program Files\\Glowstage\\Glowstage.exe" --minimized --restarted',
                                            flags="0x400", env=33, cwd=r"C:\Program Files\Glowstage", desktop="winsta0\\default",
                                            cb=ctypes.sizeof(winsvc.STARTUPINFOW), inherit=False, token=22, pa=None, ta=None))
        self.assertEqual(sorted(self.closed), [11, 22, 31, 32])

    def test_nobody_logged_in_is_an_error_and_nothing_is_left_open(self):
        with fake_dlls(**self.groups(token_ok=False)), self.assertRaises(OSError):
            winsvc.start_in_session(9, "C:\\x.exe", [], "C:\\")
        self.assertEqual(self.closed, [])
        self.assertEqual(self.calls, [("token", 9)])

    def test_a_failed_start_still_closes_the_handles_and_the_environment(self):
        with fake_dlls(**self.groups(create_ok=False)), self.assertRaisesRegex(OSError, "Starting the program"):
            winsvc.start_in_session(3, "C:\\x.exe", [], "C:\\")
        self.assertEqual(sorted(self.closed), [11, 22])
        self.assertIn(("destroy_env", 33), self.calls)

    def test_a_failed_environment_still_closes_the_tokens(self):
        with fake_dlls(**self.groups(env_ok=False)), self.assertRaises(OSError):
            winsvc.start_in_session(3, "C:\\x.exe", [], "C:\\")
        self.assertEqual(sorted(self.closed), [11, 22])


class Sessions(unittest.TestCase):
    def active(self, state):
        keep = []

        def query(server, session, info_class, pbuf, psize):
            arr = (ctypes.c_int * 1)(state)
            keep.append(arr)
            pbuf._obj.value = ctypes.addressof(arr)
            return 1
        freed = []
        with fake_dlls(wtsapi32=dict(WTSQuerySessionInformationW=query, WTSFreeMemory=freed.append)):
            got = winsvc.session_signed_in(2)
        self.assertEqual(len(freed), 1)
        return got

    def test_a_session_with_somebody_signed_in_counts_also_while_they_are_away(self):
        self.assertTrue(self.active(winsvc.WTS_CONNECTSTATE_CLASS_ACTIVE))
        self.assertTrue(self.active(winsvc.WTS_CONNECTSTATE_CLASS_DISCONNECTED))    # (switched user, dropped remote link)
        for state in (1, 2, 5, 6, 7, 8, 9):     # connected (the sign-in screen), shadow, listen, reset, down, init
            self.assertFalse(self.active(state))

    def test_a_session_windows_cannot_describe_is_not_active(self):
        with fake_dlls(wtsapi32=dict(WTSQuerySessionInformationW=lambda *a: 0)):
            self.assertFalse(winsvc.session_signed_in(99))


class Processes(unittest.TestCase):
    def test_the_image_path_is_asked_with_the_smallest_right(self):
        seen, closed = [], []

        def query(h, flags, buf, psize):
            buf.value = r"C:\Program Files\Glowstage\Glowstage.exe"
            return 1
        with fake_dlls(kernel32=dict(OpenProcess=lambda access, inherit, pid: seen.append((hex(access), inherit, pid)) or 5,
                                     QueryFullProcessImageNameW=query, CloseHandle=closed.append)):
            self.assertEqual(winsvc.process_image_path(4242), r"C:\Program Files\Glowstage\Glowstage.exe")
        self.assertEqual(seen, [("0x1000", False, 4242)])
        self.assertEqual(closed, [5])

    def test_a_process_that_cannot_be_opened_has_no_path(self):
        with fake_dlls(kernel32=dict(OpenProcess=lambda *a: None)):
            self.assertIsNone(winsvc.process_image_path(1))
            self.assertIsNone(winsvc.process_created(1))

    def test_waiting_for_a_process_gives_its_exit_code(self):
        waits, closed = [0x102, 0x102, 0], []

        def exit_code(h, pcode):
            pcode._obj.value = 0xC0000005
            return 1
        with fake_dlls(kernel32=dict(OpenProcess=lambda access, inherit, pid: hex(access) and 8, CloseHandle=closed.append,
                                     WaitForSingleObject=lambda h, ms: waits.pop(0), GetExitCodeProcess=exit_code)):
            self.assertEqual(winsvc.wait_process(10, threading.Event()), 0xC0000005)
        self.assertEqual(closed, [8])

    def test_waiting_ends_without_a_code_when_stopped(self):
        stop = threading.Event()
        stop.set()
        closed = []
        with fake_dlls(kernel32=dict(OpenProcess=lambda *a: 8, CloseHandle=closed.append, WaitForSingleObject=lambda h, ms: 0x102)):
            self.assertIsNone(winsvc.wait_process(10, stop))
        self.assertEqual(closed, [8])

    def test_terminating_asks_only_for_the_rights_it_needs(self):
        seen = []
        with fake_dlls(kernel32=dict(OpenProcess=lambda access, inherit, pid: seen.append(hex(access)) or 8,
                                     TerminateProcess=lambda h, code: 1, WaitForSingleObject=lambda h, ms: 0, CloseHandle=lambda h: 1)):
            self.assertTrue(winsvc.terminate_process(3))
        self.assertEqual(seen, [hex(winsvc.PROCESS_TERMINATE | winsvc.SYNCHRONIZE)])


class ServiceControl(unittest.TestCase):
    def advapi(self, states, log):
        queue = list(states)

        def query(svc, level, pbuf, size, pneeded):
            state, pid = queue.pop(0) if len(queue) > 1 else queue[0]
            st = pbuf._obj
            st.dwCurrentState, st.dwProcessId = state, pid
            return 1
        return dict(OpenSCManagerW=lambda m, d, access: log.append(("scm", hex(access))) or 1,
                    OpenServiceW=lambda scm, name, access: log.append(("open", name, hex(access))) or 2,
                    CloseServiceHandle=lambda h: log.append(("close", h)) or 1,
                    ControlService=lambda svc, control, pstatus: log.append(("control", control)) or 1,
                    QueryServiceStatusEx=query,
                    StartServiceW=lambda svc, argc, argv: log.append(("start", argc, argv)) or 1)

    def test_stop_asks_for_a_stop_waits_for_stopped_and_for_the_process_to_end(self):
        log = []
        kernel = dict(OpenProcess=lambda access, inherit, pid: log.append(("proc", hex(access), pid)) or 9,
                      WaitForSingleObject=lambda h, ms: 0, CloseHandle=lambda h: log.append(("closeproc", h)))
        with fake_dlls(advapi32=self.advapi([(winsvc.SERVICE_RUNNING, 777), (winsvc.SERVICE_STOP_PENDING, 777),
                                             (winsvc.SERVICE_STOPPED, 0)], log), kernel32=kernel), \
                mock.patch.object(winsvc.time, "sleep"):
            self.assertTrue(winsvc.stop_service("GlowstageService", 30))
        self.assertEqual(log[:3], [("scm", "0x1"), ("open", "GlowstageService", "0x24"), ("proc", "0x100000", 777)])
        self.assertIn(("control", 1), log)
        self.assertIn(("closeproc", 9), log)
        self.assertEqual([c for c in log if c[0] == "close"], [("close", 2), ("close", 1)])

    def test_stop_gives_up_after_the_time_it_is_given(self):
        log = []
        with fake_dlls(advapi32=self.advapi([(winsvc.SERVICE_STOP_PENDING, 0)], log), kernel32=dict(CloseHandle=lambda h: 1)), \
                mock.patch.object(winsvc.time, "sleep"), mock.patch.object(winsvc.time, "monotonic", side_effect=[0, 0, 100, 100, 100]):
            self.assertFalse(winsvc.stop_service("GlowstageService", 30))

    def test_a_service_that_is_stopped_already_is_fine(self):
        log = []
        with fake_dlls(advapi32=self.advapi([(winsvc.SERVICE_STOPPED, 0)], log), kernel32=dict(CloseHandle=lambda h: 1)):
            self.assertTrue(winsvc.stop_service("GlowstageService"))
        self.assertNotIn(("control", 1), log)

    def test_a_service_that_isnt_installed_is_an_error(self):
        log = []
        adv = self.advapi([(1, 0)], log)
        adv["OpenServiceW"] = lambda *a: None
        with fake_dlls(advapi32=adv), self.assertRaises(OSError):
            winsvc.stop_service("GlowstageService")
        self.assertEqual(log[-1], ("close", 1))        # (the manager's handle is closed anyway)

    def test_start_opens_with_the_start_right_only(self):
        log = []
        with fake_dlls(advapi32=self.advapi([(1, 0)], log)):
            self.assertTrue(winsvc.start_service("GlowstageService"))
        self.assertEqual(log[:3], [("scm", "0x1"), ("open", "GlowstageService", "0x10"), ("start", 0, None)])


class StatusReports(unittest.TestCase):
    def test_pending_states_count_up_and_accept_nothing(self):
        sent = []
        with fake_dlls(advapi32=dict(SetServiceStatus=lambda h, pst: sent.append(
                (pst._obj.dwCurrentState, pst._obj.dwControlsAccepted, pst._obj.dwCheckPoint, pst._obj.dwWaitHint, pst._obj.dwWin32ExitCode)) or 1)):
            status = winsvc.StatusReporter(5)
            status.set(winsvc.SERVICE_START_PENDING, wait_hint_ms=1000)
            status.set(winsvc.SERVICE_START_PENDING, wait_hint_ms=1000)
            status.set(winsvc.SERVICE_RUNNING, accepted=0x181)
            status.set(winsvc.SERVICE_STOPPED, exit_code=1)
        self.assertEqual(sent, [(2, 0, 1, 1000, 0), (2, 0, 2, 1000, 0), (4, 0x181, 0, 0, 0), (1, 0, 0, 0, 1)])


class RealWindowsLookups(unittest.TestCase):
    """The read-only calls and the child-process ones, for real (this process and a child of its own: nothing else is touched)."""

    def test_this_process_has_a_path_a_session_and_a_start_time(self):
        self.assertEqual(os.path.normcase(winsvc.process_image_path(os.getpid())), os.path.normcase(os.path.abspath(sys.executable)))
        self.assertIsInstance(winsvc.process_session(os.getpid()), int)
        self.assertGreater(winsvc.process_created(os.getpid()), 0)
        self.assertIsInstance(winsvc.session_signed_in(winsvc.process_session(os.getpid())), bool)
        self.assertIsNone(winsvc.process_image_path(0x7FFFFFF0))

    def test_the_process_list_finds_this_programs_name(self):
        name = os.path.basename(winsvc.process_image_path(os.getpid()))
        self.assertIn(os.getpid(), [pid for pid, path, created in winsvc.find_processes(name)])
        self.assertEqual(winsvc.find_processes("no-such-program-here.exe"), [])

    def test_a_child_that_ends_gives_its_exit_code(self):
        child = subprocess.Popen([sys.executable, "-c", "raise SystemExit(70)"], creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(child.wait)
        self.assertEqual(winsvc.wait_process(child.pid, threading.Event()), 70)

    def test_a_child_that_runs_can_be_stopped_and_a_wait_can_be_cancelled(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], creationflags=subprocess.CREATE_NO_WINDOW)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        stop = threading.Event()
        stop.set()
        self.assertIsNone(winsvc.wait_process(child.pid, stop))
        self.assertTrue(winsvc.terminate_process(child.pid))
        self.assertIsNotNone(child.wait(5))

    def test_the_owner_of_a_folder_made_here_is_a_sid(self):
        with tempfile.TemporaryDirectory() as d:
            sid = winsvc.owner_sid(d)
        self.assertRegex(sid, r"^S-1-5-")


class Dispatcher(unittest.TestCase):
    """The table and the call Windows' service manager gets, for real: a mistake here only shows when the
    service is installed (a table ctypes can't build stopped the built exe with an error box)."""

    def test_the_table_is_this_service_then_an_entry_of_zeros(self):
        callback = winsvc.SERVICE_MAIN(lambda argc, argv: None)
        table = winsvc.service_table("GlowstageService", callback)
        self.assertEqual(len(table), 2)
        self.assertEqual(table[0].lpServiceName, "GlowstageService")
        self.assertTrue(table[0].lpServiceProc)
        self.assertIsNone(table[1].lpServiceName)
        self.assertFalse(table[1].lpServiceProc)

    def test_started_by_hand_it_says_so_at_once_instead_of_running(self):
        called = []
        code = winsvc.run_dispatcher("GlowstageService.Test", called.append)
        self.assertEqual(code, 1063)        # ERROR_FAILED_SERVICE_CONTROLLER_CONNECT
        self.assertEqual(called, [])


if __name__ == "__main__":
    unittest.main()
