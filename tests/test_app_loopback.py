"""The light show listening to one program (apploopback.py, audio.py, manager.py).

Nothing here touches Windows or plays a sound: Windows is replaced by a small fake with the same
methods (the process list, the audio sessions, descriptions, the capture), and soundcard by the
fake from test_mic."""

import time
import types
import unittest
from unittest import mock

import numpy as np

from glowstage import apploopback, audio
from glowstage.apploopback import Apps, clean_exe, make_source, parse_source, top_pids
from glowstage.audio import BLOCK, AudioAnalyzer, clean_source
from glowstage.config import DEFAULTS
from glowstage.manager import DeviceManager as Manager
from tests.test_mic import DictConfig, FakeDevice, FakeSoundcard, analyzer_for

# (pid, parent pid, exe): Spotify with helpers, a browser, a second Notepad, and a program that isn't audio at all
PROCESSES = [
    (4, 0, "System"),
    (100, 4, "explorer.exe"),
    (200, 100, "Spotify.exe"), (201, 200, "Spotify.exe"), (202, 200, "Spotify.exe"),
    (300, 100, "chrome.exe"), (301, 300, "chrome.exe"), (302, 301, "chrome.exe"),
    (400, 100, "notepad.exe"), (500, 100, "notepad.exe"),
    (600, 100, "discord.exe"),
]


def tone(frames: int, amplitude: float = 0.05) -> np.ndarray:
    t = np.arange(frames) / audio.RATE
    x = (amplitude * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    return np.column_stack([x, x])


class FakeCapture:
    """What Capture gives: read() until the analyzer is told that nothing needs the sound any more."""

    def __init__(self, pid, owner, sound, reads):
        self.pid, self.owner, self.sound, self.left = pid, owner, sound, reads
        self.closed = False

    def read(self):
        self.left -= 1
        if self.left <= 0:
            self.owner._wanted_until = 0.0
        if isinstance(self.sound, Exception):
            raise self.sound
        return self.sound() if callable(self.sound) else self.sound

    def close(self):
        self.closed = True


class FakeWindows:
    def __init__(self, processes=PROCESSES, sessions=(), descriptions=None, ok=True):
        self.ok, self.procs, self.sess = ok, list(processes), list(sessions)
        self.descriptions = descriptions or {}
        self.owner = None
        self.sound = lambda: tone(BLOCK * 2)
        self.reads = 3
        self.opened: list[FakeCapture] = []
        self.open_error: Exception | None = None
        self.after_open = None          # called with the pid once a capture is open (a program restarting, say)

    def available(self):
        return self.ok

    def processes(self):
        return list(self.procs)

    def sessions(self):
        return list(self.sess)

    def description(self, pid):
        return self.descriptions.get(pid, "")

    def open(self, pid):
        if self.open_error:
            raise self.open_error
        cap = FakeCapture(pid, self.owner, self.sound, self.reads)
        self.opened.append(cap)
        if self.after_open:
            self.after_open(pid)
        return cap


def analyzer_with(win, source="app:spotify.exe"):
    sc = FakeSoundcard([FakeDevice("mic-1", "Microphone (USB Audio)")])
    a = analyzer_for(sc, source)
    win.owner = a
    a.apps = Apps(win)
    return a, sc


class TheSetting(unittest.TestCase):
    def test_clean_exe(self):
        self.assertEqual(clean_exe("Spotify.exe"), "spotify.exe")
        self.assertEqual(clean_exe("spotify"), "spotify.exe")
        self.assertEqual(clean_exe(r"C:\Users\me\AppData\Roaming\Spotify\Spotify.EXE"), "spotify.exe")
        self.assertEqual(clean_exe("  "), "")
        self.assertEqual(clean_exe(None), "")
        self.assertEqual(clean_exe(".exe"), "")
        self.assertEqual(clean_exe("a|b.exe"), "")

    def test_parse_and_make(self):
        self.assertEqual(parse_source("app:spotify.exe"), "spotify.exe")
        self.assertEqual(parse_source(" APP:Spotify.exe "), "spotify.exe")
        for other in ("", None, "default", "{0.0.1}.{abc}", "app:", "application:x.exe"):
            self.assertEqual(parse_source(other), "", other)
        self.assertEqual(make_source("Chrome.exe"), "app:chrome.exe")
        self.assertEqual(make_source(""), "")

    def test_the_setting_is_cleaned(self):
        self.assertEqual(clean_source("app:Spotify"), "app:spotify.exe")
        self.assertEqual(clean_source("app:"), "")                  # (not a program: nothing, not a microphone called "app:")
        self.assertEqual(clean_source("app:  "), "")
        self.assertEqual(clean_source("default"), "default")        # (the others are as before)
        self.assertEqual(clean_source(" {0.0.1}.{abc} "), "{0.0.1}.{abc}")
        self.assertEqual(clean_source(""), "")

    def test_off_by_default(self):
        self.assertEqual(DEFAULTS["settings"]["show_input"], "")
        a = AudioAnalyzer()
        self.assertEqual((a.app_exe, a.microphone, a.app_info()), ("", False, None))

    def test_choosing_a_program(self):
        a = AudioAnalyzer()
        a.set_source("app:Spotify.exe", "Spotify")
        self.assertEqual((a.source, a.app_exe, a.microphone), ("app:spotify.exe", "spotify.exe", False))
        self.assertEqual((a.device, a.device_kind), ("", "local"))      # (a program has no microphone's name)
        self.assertEqual(a.app_info(), {"exe": "spotify.exe", "name": "Spotify", "state": "waiting"})
        a.set_source("default")
        self.assertEqual((a.microphone, a.app_info()), (True, None))
        a.set_source("")
        self.assertEqual((a.microphone, a.source), (False, ""))

    def test_the_name_falls_back_to_the_exe(self):
        a = AudioAnalyzer()
        a.set_source("app:spotify.exe")
        self.assertEqual(a.app_info()["name"], "Spotify")


class WhichProcess(unittest.TestCase):
    def test_the_top_of_the_tree(self):
        self.assertEqual(top_pids(PROCESSES, "spotify.exe"), [200])
        self.assertEqual(top_pids(PROCESSES, "Chrome.exe"), [300])
        self.assertEqual(top_pids(PROCESSES, "notepad.exe"), [400, 500])
        self.assertEqual(top_pids(PROCESSES, "nothing.exe"), [])

    def test_find_takes_the_one_with_sound_when_there_are_two(self):
        apps = Apps(FakeWindows(sessions=[(500, True)]))
        self.assertEqual(apps.find("notepad.exe"), 500)
        apps = Apps(FakeWindows(sessions=[(302, True)]))            # (a helper plays: its tree's top is the main process)
        self.assertEqual(apps.find("chrome.exe"), 300)
        self.assertEqual(Apps(FakeWindows()).find("notepad.exe"), 400)
        self.assertEqual(Apps(FakeWindows()).find("spotify.exe"), 200)
        self.assertIsNone(Apps(FakeWindows()).find("zoom.exe"))

    def test_a_process_list_that_fails_is_nothing_found(self):
        win = FakeWindows()
        win.processes = mock.Mock(side_effect=OSError("no list"))
        self.assertIsNone(Apps(win).find("spotify.exe"))
        self.assertTrue(Apps(win).alive(200, "spotify.exe"))        # (can't tell: keep listening)

    def test_alive(self):
        apps = Apps(FakeWindows())
        self.assertTrue(apps.alive(200, "Spotify.exe"))
        self.assertFalse(apps.alive(999, "spotify.exe"))
        self.assertFalse(apps.alive(200, "chrome.exe"))             # (the number was taken by another program)


class TheChoices(unittest.TestCase):
    def apps(self, sessions, descriptions=None, **kw):
        return Apps(FakeWindows(sessions=sessions, descriptions=descriptions or {}, **kw))

    def test_the_programs_with_sound_open(self):
        apps = self.apps([(201, True), (302, False), (600, False)],
                         {200: "Spotify", 300: "Google Chrome"})
        self.assertEqual(apps.choices(), [
            {"exe": "spotify.exe", "name": "Spotify", "playing": True},       # (playing first, a helper counts as its program)
            {"exe": "discord.exe", "name": "Discord", "playing": False},      # (no description: the exe name without .exe)
            {"exe": "chrome.exe", "name": "Google Chrome", "playing": False},  # (then by name)
        ])

    def test_a_program_with_several_sessions_is_listed_once(self):
        apps = self.apps([(200, False), (201, True), (202, False)])
        self.assertEqual([(a["exe"], a["playing"]) for a in apps.choices()], [("spotify.exe", True)])

    def test_the_one_chosen_before_is_added_when_it_is_not_there(self):
        apps = self.apps([(300, True)], {300: "Google Chrome"})
        out = apps.choices("app:spotify.exe")
        self.assertEqual([a["exe"] for a in out], ["chrome.exe", "spotify.exe"])
        self.assertEqual(out[1], {"exe": "spotify.exe", "name": "Spotify", "playing": False})
        self.assertEqual([a["exe"] for a in apps.choices("app:chrome.exe")], ["chrome.exe"])     # (not twice)
        self.assertEqual([a["exe"] for a in apps.choices("default")], ["chrome.exe"])            # (a microphone adds nothing)

    def test_system_sounds_and_unknown_processes_are_left_out(self):
        apps = self.apps([(4242, True), (300, True)])
        self.assertEqual([a["exe"] for a in apps.choices()], ["chrome.exe"])

    def test_windows_that_cannot_say_gives_the_chosen_one_only(self):
        win = FakeWindows()
        win.sessions = mock.Mock(side_effect=OSError("Core Audio answered 0x80004005"))
        self.assertEqual([a["exe"] for a in Apps(win).choices("app:spotify.exe")], ["spotify.exe"])
        self.assertEqual(Apps(win).choices(), [])

    def test_a_description_is_asked_once(self):
        win = FakeWindows(sessions=[(300, True)], descriptions={300: "Google Chrome"})
        apps = Apps(win)
        win.description = mock.Mock(wraps=win.description)
        apps.choices()
        apps.choices()
        self.assertEqual(win.description.call_count, 1)

    def test_available_follows_windows(self):
        self.assertTrue(Apps(FakeWindows()).available())
        self.assertFalse(Apps(FakeWindows(ok=False)).available())
        win = FakeWindows()
        win.available = mock.Mock(side_effect=OSError)
        self.assertFalse(Apps(win).available())


class Listening(unittest.TestCase):
    def listen(self, a, sc):
        with mock.patch.object(audio, "output_kind", return_value="local"):
            a._listen_once(sc)

    def test_only_the_program_is_heard(self):
        win = FakeWindows(descriptions={200: "Spotify"})
        win.reads = 40                                              # (a fresh start holds back the first half second)
        a, sc = analyzer_with(win)
        self.listen(a, sc)
        self.assertEqual([c.pid for c in win.opened], [200])
        self.assertTrue(win.opened[0].closed)                       # (let go again)
        self.assertEqual(sc.loopback.opened, 0)                     # the PC's sound was never opened
        self.assertEqual((a.app_state, a.app_name), ("listening", "Spotify"))
        self.assertEqual((a.device, a.device_kind, a.missing), ("Headphones (Test)", "local", False))
        self.assertFalse(a._snap["silent"])
        self.assertGreater(a._snap["rms"], 0.01)
        self.assertEqual(a.app_info(), {"exe": "spotify.exe", "name": "Spotify", "state": "listening"})

    def test_the_sound_reaches_the_analysis_in_whole_blocks(self):
        win = FakeWindows()
        win.sound = lambda: tone(700)                               # (a read that is not a whole block)
        win.reads = 9
        a, sc = analyzer_with(win)
        sizes = []
        real = a._analyze
        a._analyze = lambda data: (sizes.append(data.shape), real(data))
        self.listen(a, sc)
        self.assertTrue(sizes)
        self.assertEqual(set(sizes), {(BLOCK, 2)})
        self.assertEqual(len(sizes), 9 * 700 // BLOCK)

    def test_a_program_that_plays_nothing_is_silence(self):
        win = FakeWindows()
        win.sound = None                                            # (it sends nothing at all)
        win.reads = 30
        a, sc = analyzer_with(win)
        a._last_sound = time.monotonic() - 10
        self.listen(a, sc)
        self.assertTrue(a._snap["silent"])
        self.assertEqual(a._snap["level"], 0.0)

    def test_a_program_that_is_not_running_is_silence_and_is_looked_for(self):
        win = FakeWindows(processes=[p for p in PROCESSES if "potify" not in p[2]])
        a, sc = analyzer_with(win)
        with mock.patch.object(audio, "APP_LOOK_SECONDS", 0.0):
            with self.assertLogs("glowstage.audio", "INFO") as logs:
                self.listen(a, sc)
                self.listen(a, sc)                                  # (looks again, says it once)
        self.assertEqual(win.opened, [])
        self.assertEqual(sc.loopback.opened, 0)
        self.assertEqual((a.app_state, a.app_info()["state"]), ("not_running", "not_running"))
        self.assertTrue(a._snap["silent"])
        self.assertEqual(len([m for m in logs.output if "isn't running" in m]), 1)

    def test_a_restarted_program_is_found_again(self):
        win = FakeWindows()
        a, sc = analyzer_with(win)

        def restart(pid):
            if pid == 200:
                win.procs = [p for p in PROCESSES if p[0] not in (200, 201, 202)] + [(900, 100, "Spotify.exe")]
        win.after_open = restart
        win.reads = 10 ** 6                                         # (it would listen on and on)
        with mock.patch.object(audio, "FOLLOW_SECONDS", 0.0):
            self.listen(a, sc)                                      # the program ends: this stretch is over
        self.assertEqual([c.pid for c in win.opened], [200])
        self.assertTrue(a.active)
        win.reads = 3
        self.listen(a, sc)
        self.assertEqual([c.pid for c in win.opened], [200, 900])
        self.assertEqual(a.app_state, "listening")

    def test_a_program_that_starts_later_is_found(self):
        win = FakeWindows(processes=PROCESSES[:3])
        win.procs = [p for p in PROCESSES if p[2] != "Spotify.exe"]
        a, sc = analyzer_with(win)
        with mock.patch.object(audio, "APP_LOOK_SECONDS", 0.0):
            self.listen(a, sc)
        self.assertEqual((win.opened, a.app_state), ([], "not_running"))
        win.procs = list(PROCESSES)
        self.listen(a, sc)
        self.assertEqual([c.pid for c in win.opened], [200])

    def test_a_capture_that_fails_while_listening_does_not_stop_the_thread(self):
        win = FakeWindows()
        win.sound = OSError("The device was removed")
        a, sc = analyzer_with(win)
        with mock.patch("time.sleep"):
            self.listen(a, sc)                                      # (returns: the next turn looks for the program again)
        self.assertTrue(win.opened[0].closed)

    def test_the_audio_thread_survives_a_process_list_that_fails(self):
        win = FakeWindows()
        win.processes = mock.Mock(side_effect=OSError("no list"))
        a, sc = analyzer_with(win)
        with mock.patch.object(audio, "APP_LOOK_SECONDS", 0.0), mock.patch.object(audio, "output_kind", return_value="local"):
            a._step(sc)
        self.assertEqual(a.app_state, "not_running")
        self.assertFalse(a.missing)

    def test_the_choice_changing_ends_the_stretch(self):
        win = FakeWindows()
        a, sc = analyzer_with(win)
        win.reads = 10 ** 6
        win.after_open = lambda pid: a.set_source("")               # (chosen on the Light show page)
        self.listen(a, sc)
        self.assertEqual(len(win.opened), 1)
        self.assertTrue(win.opened[0].closed)
        self.assertEqual(a._source_now(), "")

    def test_the_pcs_own_sound_is_still_asked_for_by_the_automatic_start(self):
        a, _ = analyzer_with(FakeWindows())
        a._ensure_thread = lambda: None
        a.request(pc_sound=True)
        self.assertEqual(a._source_now(), "")
        a.request()
        self.assertEqual(a._source_now(), "app:spotify.exe")


class WhenItCannotWork(unittest.TestCase):
    def test_an_older_windows_listens_to_the_pc_and_says_so_once(self):
        win = FakeWindows(ok=False)
        a, sc = analyzer_with(win)
        with mock.patch.object(audio, "output_kind", return_value="local"):
            with self.assertLogs("glowstage.audio", "WARNING") as logs:
                a._listen_once(sc)
            self.assertEqual(len(logs.output), 1)
            self.assertIn("what the PC plays instead", logs.output[0])
            a._wanted_until = time.monotonic() + 100
            sc.loopback.blocks = 3
            with self.assertNoLogs("glowstage.audio", "WARNING"):
                a._listen_once(sc)
        self.assertEqual(win.opened, [])
        self.assertEqual(sc.loopback.opened, 2)
        self.assertEqual(a.app_state, "fallback")
        self.assertEqual(a.source, "app:spotify.exe")               # (the choice stays: nothing was changed)
        self.assertEqual(a.app_info()["state"], "fallback")
        self.assertEqual(a.device, "Headphones (Test)")

    def test_a_failed_activation_falls_back_and_tries_again_later(self):
        win = FakeWindows()
        win.open_error = OSError("Core Audio answered 0x88890008")
        a, sc = analyzer_with(win)
        seen = []
        real = a._listen_pc
        a._listen_pc = lambda sc, source="", seconds=None: (seen.append((source, seconds)), real(sc, source, seconds))
        with mock.patch.object(audio, "output_kind", return_value="local"):
            with self.assertLogs("glowstage.audio", "WARNING") as logs:
                a._listen_once(sc)
        self.assertEqual(seen, [("app:spotify.exe", audio.APP_RETRY_SECONDS)])      # (for a while, then the program again)
        self.assertEqual(sc.loopback.opened, 1)
        self.assertIn("0x88890008", logs.output[0])
        self.assertEqual(a.app_state, "fallback")

    def test_a_fallback_ends_when_the_time_is_up(self):
        a, sc = analyzer_with(FakeWindows())
        sc.loopback.blocks = 10 ** 6
        with mock.patch.object(audio, "output_kind", return_value="local"):
            a._listen_pc(sc, "app:spotify.exe", 0.05)
        self.assertEqual(sc.loopback.closed, 1)

    def test_the_fallback_listens_to_the_pc_not_the_program_after_the_choice_is_undone(self):
        a, sc = analyzer_with(FakeWindows(ok=False))
        sc.loopback.blocks = 10 ** 6
        sc.loopback.sound = lambda n: (a.set_source(""), tone(n))[1]    # (the person chooses the PC's sound)
        with mock.patch.object(audio, "output_kind", return_value="local"):
            a._listen_once(sc)
        self.assertEqual(a.app_state, "")


class Choosing(unittest.TestCase):
    def manager(self, win=None):
        a = AudioAnalyzer()
        a.apps = Apps(win or FakeWindows(sessions=[(200, True), (300, False)], descriptions={200: "Spotify", 300: "Google Chrome"}))
        a.microphones = lambda timeout=5.0: {"inputs": [{"id": "mic-a", "name": "Microphone (A)"}], "default": "mic-a"}
        config = DictConfig({"settings": {"show_input": ""}})
        m = types.SimpleNamespace(engine=types.SimpleNamespace(audio=a), config=config, changes=0,
                                  _changed=lambda: None)
        return m

    def test_choose_a_program_and_go_back(self):
        m = self.manager()
        Manager.set_show_input(m, "app:Spotify.exe")
        self.assertEqual(m.config.data["settings"]["show_input"], "app:spotify.exe")
        audio_ = m.engine.audio
        self.assertEqual((audio_.source, audio_.app_exe, audio_.app_name, audio_.microphone), ("app:spotify.exe", "spotify.exe", "Spotify", False))
        Manager.set_show_input(m, "default")
        self.assertEqual((audio_.app_exe, audio_.microphone), ("", True))
        Manager.set_show_input(m, "app:chrome.exe")
        Manager.set_show_input(m, "")
        self.assertEqual((m.config.data["settings"]["show_input"], audio_.source, audio_.app_info()), ("", "", None))

    def test_a_program_that_is_not_running_can_still_be_chosen(self):
        m = self.manager()
        Manager.set_show_input(m, "app:zoom.exe")
        self.assertEqual((m.engine.audio.app_exe, m.engine.audio.app_name), ("zoom.exe", "Zoom"))

    def test_not_a_program_is_refused(self):
        m = self.manager()
        for bad in ("app:", "app:  ", "app:a|b"):
            with self.assertRaises(ValueError):
                Manager.set_show_input(m, bad)
        self.assertEqual((m.config.data["settings"]["show_input"], m.engine.audio.source), ("", ""))

    def test_an_older_windows_refuses_it(self):
        m = self.manager(FakeWindows(ok=False))
        with self.assertRaises(ValueError):
            Manager.set_show_input(m, "app:spotify.exe")
        self.assertEqual(m.engine.audio.source, "")

    def test_the_list_has_the_programs_and_the_one_chosen(self):
        m = self.manager()
        out = Manager.show_inputs(m)
        self.assertTrue(out["appsOk"])
        self.assertEqual([(a["exe"], a["name"], a["playing"]) for a in out["apps"]],
                         [("spotify.exe", "Spotify", True), ("chrome.exe", "Google Chrome", False)])
        self.assertEqual(out["inputs"], [{"id": "mic-a", "name": "Microphone (A)", "default": True}])   # (the microphones as before)
        Manager.set_show_input(m, "app:zoom.exe")
        self.assertEqual([a["exe"] for a in Manager.show_inputs(m)["apps"]], ["spotify.exe", "chrome.exe", "zoom.exe"])

    def test_without_the_feature_no_programs_are_listed(self):
        out = Manager.show_inputs(self.manager(FakeWindows(ok=False)))
        self.assertEqual((out["appsOk"], out["apps"]), (False, []))

    def test_what_the_window_is_told(self):
        m = self.manager()
        Manager.set_show_input(m, "app:spotify.exe")
        a = m.engine.audio
        a.app_state = "not_running"
        self.assertEqual(a.app_info(), {"exe": "spotify.exe", "name": "Spotify", "state": "not_running"})


class Sync(unittest.TestCase):
    def manager(self, saved=None):
        a = AudioAnalyzer()
        a.set_source("app:spotify.exe", "Spotify")
        a.device, a.device_kind = "Headphones (X)", "bluetooth"     # (where the program's sound goes: set while listening)
        return types.SimpleNamespace(engine=types.SimpleNamespace(audio=a), config=types.SimpleNamespace(data={"show_sync": dict(saved or {})}),
                                     _changed=lambda: None)

    def test_a_program_is_late_like_the_output_it_plays_to(self):
        m = self.manager()
        self.assertEqual(Manager.show_sync(m), {"ms": 200, "auto": True})        # (Bluetooth, as for the PC's sound; not a microphone's 0)
        m = self.manager({"Headphones (X)": 120})
        self.assertEqual(Manager.show_sync(m), {"ms": 120, "auto": False})

    def test_the_sync_is_set_for_the_output(self):
        m = self.manager()
        m.config.save_soon = lambda: None
        Manager.set_show_sync(m, 90)
        self.assertEqual(m.config.data["show_sync"], {"Headphones (X)": 90})


class TheWindowsPart(unittest.TestCase):
    """Only what needs no Windows call."""

    def test_the_handler_answers_the_interfaces_windows_asks_for(self):
        import ctypes
        handler = apploopback._Handler()
        qi_t = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(apploopback._GUID), ctypes.POINTER(ctypes.c_void_p))
        fn = ctypes.cast(handler._vtable[0], ctypes.c_void_p).value
        query = qi_t(fn)
        for iid in (apploopback.IID_UNKNOWN, apploopback.IID_COMPLETION, apploopback.IID_AGILE):
            out = ctypes.c_void_p()
            self.assertEqual(query(handler.ptr, ctypes.byref(apploopback._guid(iid)), ctypes.byref(out)), 0, iid)
            self.assertEqual(out.value, handler.ptr)
        out = ctypes.c_void_p()
        self.assertLess(query(handler.ptr, ctypes.byref(apploopback._guid(apploopback.IID_AUDIO_CLIENT)), ctypes.byref(out)), 0)
        done_t = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)
        self.assertFalse(handler.done.is_set())
        self.assertEqual(done_t(ctypes.cast(handler._vtable[3], ctypes.c_void_p).value)(handler.ptr, None), 0)
        self.assertTrue(handler.done.is_set())


if __name__ == "__main__":
    unittest.main()
