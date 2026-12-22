"""Light commands from the command line (commandline.py): reading the options, handing them to the
running copy, running them on the lights, and the shortcut for a preset.

Nothing here touches the real Desktop, the real app data folder or the running Glowstage: every
test uses its own folder and its own event name."""

import os
import shlex
import subprocess
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import commandline, winutil
from glowstage.api import Api
from glowstage.app import App
from glowstage.commandline import Command, CommandBox, parse
from glowstage.paths import launch_command
from tests.test_undo import Base, FakeLight


def unique_event() -> str:
    return f"Glowstage.Test.{uuid.uuid4().hex}"


class Parsing(unittest.TestCase):
    def test_every_command(self):
        cases = {
            ("--on",): Command(power="on"),
            ("--off",): Command(power="off"),
            ("--toggle",): Command(power="toggle"),
            ("--preset", "Movie night"): Command(preset="Movie night"),
            ("--preset=Movie night",): Command(preset="Movie night"),
            ("--brightness", "40"): Command(brightness=40),
            ("--brightness", "0"): Command(brightness=0),
            ("--brightness", "100"): Command(brightness=100),
            ("--brightness", "40%"): Command(brightness=40),
            ("--color", "#FFB46B"): Command(color="#ffb46b"),
            ("--color", "ffb46b"): Command(color="#ffb46b"),
            ("--color", "#f80"): Command(color="#ff8800"),
            ("--effect", "Light show"): Command(effect="Light show"),
            ("--effect", "aurora"): Command(effect="aurora"),
            ("--group", "room", "--off"): Command(group="room", power="off"),
            ("--group", "Desk", "--color", "#00ff00", "--brightness", "10"):
                Command(group="Desk", color="#00ff00", brightness=10),
        }
        for argv, want in cases.items():
            with self.subTest(argv=argv):
                got = parse(list(argv))
                self.assertTrue(got.asked)
                self.assertEqual(got.command, want)
                self.assertEqual(got.problems, [])

    def test_combined(self):
        got = parse(["--minimized", "--group", "room", "--color", "#ffb46b", "--brightness", "40", "--on"])
        self.assertEqual(got.command, Command(group="room", color="#ffb46b", brightness=40, power="on"))

    def test_other_options_are_not_ours(self):
        for argv in ([], ["--minimized"], ["--minimized", "--autostart"], ["--after", "1234"],
                     ["--install-update", "C:\\x", "--after", "12"], ["--updated"]):
            with self.subTest(argv=argv):
                got = parse(argv)
                self.assertFalse(got.asked)
                self.assertTrue(got.command.is_empty())

    def test_bad_values_are_ignored_and_reported(self):
        for argv in (["--brightness", "loud"], ["--brightness", "101"], ["--brightness", "-5"], ["--brightness", "4.5"],
                     ["--color", "red"], ["--color", "#12345"], ["--color", "#gggggg"], ["--preset", "  "],
                     ["--preset"], ["--preset", "--on"], ["--group"], ["--effect"]):
            with self.subTest(argv=argv):
                got = parse(argv)
                self.assertTrue(got.asked)               # (it was meant as a command: no window)
                self.assertEqual(len(got.problems), 1)
                self.assertTrue(got.command.is_empty() or got.command.power == "on")

    def test_a_bad_value_leaves_the_good_ones(self):
        got = parse(["--color", "nope", "--brightness", "30"])
        self.assertEqual(got.command, Command(brightness=30))
        self.assertEqual(len(got.problems), 1)

    def test_last_one_wins(self):
        self.assertEqual(parse(["--brightness", "10", "--brightness", "20"]).command.brightness, 20)
        got = parse(["--on", "--off"])
        self.assertEqual(got.command.power, "off")
        self.assertEqual(len(got.problems), 1)

    def test_color_and_effect_together_keep_the_effect(self):
        got = parse(["--color", "#ff0000", "--effect", "aurora"])
        self.assertEqual(got.command, Command(effect="aurora"))
        self.assertEqual(len(got.problems), 1)

    def test_the_commands_listed_in_setup_all_read_back(self):
        for options, text in commandline.HELP:
            with self.subTest(options=options):
                got = parse(shlex.split(options))
                self.assertTrue(got.asked)
                self.assertFalse(got.command.is_empty())
                self.assertEqual(got.problems, [])
                self.assertTrue(text)

    def test_a_file_is_checked_again(self):
        got = Command.from_dict({"preset": "A", "brightness": 500, "color": "blue", "power": "explode", "x": 1})
        self.assertEqual(got, Command(preset="A"))
        self.assertTrue(Command.from_dict("junk").is_empty())
        self.assertTrue(Command.from_dict({"brightness": True}).is_empty())

    def test_round_trip(self):
        c = Command(preset="P", power="toggle", brightness=5, color="#010203", group="room")
        self.assertEqual(Command.from_dict(c.to_dict()), c)


class HandOver(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)      # (Windows can hold a file that was just removed)
        self.folder = Path(self.tmp.name) / "commands"
        self.event = unique_event()
        self.boxes = []

    def tearDown(self):
        for b in self.boxes:
            b.stop()
        self.tmp.cleanup()

    def box(self, **kw) -> CommandBox:
        b = CommandBox(self.folder, self.event, **kw)
        self.boxes.append(b)
        return b

    def wait_for(self, check, seconds=5.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if check():
                return True
            time.sleep(0.02)
        return check()

    def test_the_running_copy_gets_what_a_second_copy_sends(self):
        got = []
        server, sender = self.box(), self.box()
        server.serve(got.append)
        sender.send(Command(preset="Movie night"))
        self.assertTrue(self.wait_for(lambda: got == [Command(preset="Movie night")]))
        self.assertEqual(list(self.folder.glob("*.json")), [])          # (taken off the folder)

    def test_commands_close_together_are_all_run_in_order(self):
        got = []
        server = self.box()
        server.serve(lambda c: (got.append(c.brightness), time.sleep(0.002)))
        senders = [self.box() for _ in range(4)]

        def burst(box, base):
            for n in range(25):
                box.send(Command(brightness=base + n))

        threads = [threading.Thread(target=burst, args=(b, k * 25)) for k, b in enumerate(senders)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertTrue(self.wait_for(lambda: len(got) == 100))
        self.assertEqual(sorted(got), list(range(100)))
        for k in range(4):                                                # (each sender's own order holds)
            mine = [v for v in got if k * 25 <= v < k * 25 + 25]
            self.assertEqual(mine, sorted(mine))

    def test_commands_that_came_before_the_server_started_are_waiting(self):
        self.box().send(Command(power="off"))
        self.box().send(Command(power="on"))
        got = []
        self.box().serve(got.append)
        self.assertTrue(self.wait_for(lambda: [c.power for c in got] == ["off", "on"]))

    def test_a_failing_command_does_not_stop_the_next(self):
        got = []

        def handler(c):
            if c.brightness == 1:
                raise RuntimeError("boom")
            got.append(c.brightness)

        self.box().serve(handler)
        for n in (1, 2):
            self.box().send(Command(brightness=n))
        self.assertTrue(self.wait_for(lambda: got == [2]))

    def test_nothing_is_read_half_written(self):
        self.folder.mkdir(parents=True)
        (self.folder / "00000000000000000001-00000001-0000.tmp").write_text('{"preset": "Hal', encoding="utf-8")
        self.assertEqual(self.box().take(), [])

    def test_damaged_and_empty_files_are_dropped(self):
        self.folder.mkdir(parents=True)
        (self.folder / "a.json").write_text("{not json", encoding="utf-8")
        (self.folder / "b.json").write_text("[]", encoding="utf-8")
        (self.folder / "c.json").write_text('{"brightness": 900}', encoding="utf-8")
        self.assertEqual(self.box().take(), [])
        self.assertEqual(list(self.folder.glob("*.json")), [])

    def test_a_file_held_for_a_moment_is_read_the_next_time_not_lost(self):
        """A virus scanner may hold a new file for a moment: that isn't a damaged file."""
        path = self.box().send(Command(power="off"))
        real = Path.read_text
        held = [path.name]

        def read_text(p, *a, **k):
            if p.name in held:
                held.remove(p.name)
                raise PermissionError(32, "used by another process")
            return real(p, *a, **k)
        with mock.patch.object(Path, "read_text", read_text):
            box = self.box()
            self.assertEqual(box.take(), [])
            self.assertTrue(path.exists())
            self.assertEqual(box.take(), [Command(power="off")])

    def test_an_old_command_is_not_run(self):
        path = self.box().send(Command(power="off"))
        old = time.time() - 600
        os.utime(path, (old, old))
        self.assertEqual(self.box().take(), [])
        self.assertFalse(path.exists())

    def test_a_command_file_is_small_and_in_the_folder_we_gave(self):
        path = self.box().send(Command(preset="P", group="room"))
        self.assertEqual(path.parent, self.folder)
        self.assertLess(path.stat().st_size, 200)


class SecondStart(unittest.TestCase):
    """claim_single_instance with its own names: a second start with a command must not ask for the window."""

    def test_a_command_does_not_show_the_window(self):
        shown = threading.Event()
        with mock.patch.object(winutil, "APP_NAME", f"GlowstageTest{uuid.uuid4().hex}"):
            self.assertTrue(winutil.claim_single_instance(shown.set))
            self.assertFalse(winutil.claim_single_instance(lambda: None, show_when_running=False))
            self.assertFalse(shown.wait(0.5))
            self.assertFalse(winutil.claim_single_instance(lambda: None))      # (a plain second start does)
            self.assertTrue(shown.wait(5))


class Running(Base):
    def setUp(self):
        super().setUp()
        self.m.devices["desk"].group = "pc"
        self.m.create_group("Bed", ["lamp"])
        self.m.save_preset("Movie night")

    def lamp(self):
        return self.look("lamp")

    def test_a_preset_by_name_in_any_case(self):
        before = self.look()
        self.assertTrue(commandline.run(self.m, Command(preset="warm WHITE")))
        self.assertEqual(self.m.config["settings"]["active_preset"], "Warm white")
        self.assertNotEqual(self.look(), before)

    def test_undo_covers_the_whole_command(self):
        before = self.look()
        commandline.run(self.m, Command(preset="Warm white", color="#ff0000", brightness=10, power="off"))
        self.assertEqual(self.m.undo(), True)
        self.assertEqual(self.look(), before)

    def test_on_off_and_toggle(self):
        commandline.run(self.m, Command(power="off"))
        self.assertFalse(self.m.any_on())
        commandline.run(self.m, Command(power="toggle"))
        self.assertTrue(self.m.states["desk"].on and self.m.states["lamp"].on)
        commandline.run(self.m, Command(power="toggle"))
        self.assertFalse(self.m.any_on())
        commandline.run(self.m, Command(power="on"))
        self.assertTrue(self.m.any_on())

    def test_toggle_flips_on_when_just_one_is_on(self):
        self.m.update(["desk"], {"on": False})
        commandline.run(self.m, Command(power="toggle"))
        self.assertFalse(self.m.any_on())

    def test_brightness_only_reaches_lights_that_are_on(self):
        self.m.update(["lamp"], {"on": False})
        commandline.run(self.m, Command(brightness=80))
        self.assertEqual(self.m.states["desk"].brightness, 80)
        self.assertEqual(self.m.states["lamp"].brightness, 50)

    def test_brightness_zero_and_hundred(self):
        commandline.run(self.m, Command(brightness=0))
        self.assertEqual(self.m.states["desk"].brightness, 0)
        commandline.run(self.m, Command(brightness=100))
        self.assertEqual(self.m.states["desk"].brightness, 100)

    def test_a_color_switches_lights_on_and_makes_it_a_plain_color(self):
        self.m.update(None, {"on": False, "mode": "effect", "effect": "rainbow"})
        commandline.run(self.m, Command(color="#ffb46b"))
        for i in ("desk", "lamp"):
            self.assertEqual(self.look(i)[:3], (True, "color", "#ffb46b"))

    def test_an_effect_by_name_or_id(self):
        commandline.run(self.m, Command(effect="Rainbow wave"))
        self.assertEqual(self.look()[:2], (True, "effect"))
        self.assertEqual(self.m.states["desk"].effect, "rainbow")
        commandline.run(self.m, Command(effect="light-show"))
        self.assertEqual(self.m.states["desk"].effect, "music_show")
        commandline.run(self.m, Command(effect="music_party"))
        self.assertEqual(self.m.states["lamp"].effect, "music_party")

    def test_a_group_of_the_pc_or_the_room(self):
        commandline.run(self.m, Command(group="pc", color="#00ff00"))
        self.assertEqual(self.look("desk")[2], "#00ff00")
        self.assertEqual(self.lamp()[2], "#123456")
        commandline.run(self.m, Command(group="ROOM", power="off", color="#0000ff"))
        self.assertEqual(self.look("desk")[:3], (True, "color", "#00ff00"))
        self.assertEqual(self.lamp()[0], False)

    def test_one_of_your_own_groups(self):
        commandline.run(self.m, Command(group="bed", color="#ffb46b", brightness=40))
        self.assertEqual(self.lamp(), (True, "color", "#ffb46b", 40))
        self.assertEqual(self.look("desk"), (True, "color", "#123456", 50))

    def test_toggle_looks_only_at_the_group(self):
        self.m.update(["desk"], {"on": False})
        commandline.run(self.m, Command(group="Bed", power="toggle"))      # (the lamp is on: off)
        self.assertFalse(self.m.states["lamp"].on)
        commandline.run(self.m, Command(group="pc", power="toggle"))       # (the desk is off: on)
        self.assertTrue(self.m.states["desk"].on)

    def test_color_and_brightness_together_on_a_group(self):
        self.m.update(None, {"on": False})
        commandline.run(self.m, Command(group="room", color="#ffb46b", brightness=40))
        self.assertEqual(self.lamp(), (True, "color", "#ffb46b", 40))
        self.assertFalse(self.m.states["desk"].on)

    def test_lights_you_leave_alone_stay(self):
        self.m.set_locked("lamp", True)
        commandline.run(self.m, Command(power="off"))
        self.assertFalse(self.m.states["desk"].on)
        self.assertTrue(self.m.states["lamp"].on)
        commandline.run(self.m, Command(color="#ff0000", brightness=20))
        self.assertEqual(self.lamp(), (True, "color", "#123456", 50))
        commandline.run(self.m, Command(group="Bed", power="off"))
        self.assertTrue(self.m.states["lamp"].on)

    def test_unknown_names_do_nothing_and_do_not_raise(self):
        before = (self.look(), self.look("lamp"))
        for bad in (Command(preset="No such preset"), Command(effect="No such look"), Command(group="Nowhere", power="off"),
                    Command(group="Nowhere", color="#ff0000"), Command(group="Nowhere", brightness=10)):
            with self.subTest(bad=bad):
                self.assertFalse(commandline.run(self.m, bad))
        self.assertEqual((self.look(), self.look("lamp")), before)
        self.assertFalse(self.m.can_undo())                 # (nothing changed: nothing to undo)

    def test_the_good_part_still_runs_when_another_is_unknown(self):
        commandline.run(self.m, Command(preset="Nope", brightness=20))
        self.assertEqual(self.m.states["desk"].brightness, 20)

    def test_a_group_without_lights_right_now(self):
        self.m.set_hidden("lamp", True)
        self.assertFalse(commandline.run(self.m, Command(group="Bed", power="off")))
        self.assertTrue(self.m.states["lamp"].on)

    def test_a_group_asked_for_with_a_preset_does_not_narrow_it(self):
        commandline.run(self.m, Command(preset="Warm white", group="pc"))
        self.assertEqual(self.m.config["settings"]["active_preset"], "Warm white")
        self.assertEqual(self.lamp()[2], "#ffb46b")


class ColdStart(Base):
    def app(self):
        app = App.__new__(App)             # (no window, no tray: only what a command needs)
        app.manager = self.m
        app._lights_ready = threading.Event()
        return app

    def test_a_command_waits_for_the_lights_and_then_runs(self):
        app = self.app()
        done = threading.Thread(target=app.run_command, args=(Command(power="off"),))
        with mock.patch.object(commandline, "READY_WAIT", 5):
            done.start()
            time.sleep(0.3)
            self.assertTrue(self.m.any_on())                  # (not yet: the lights aren't ready)
            app._lights_ready.set()
            done.join(5)
        self.assertFalse(self.m.any_on())

    def test_a_command_from_while_starting_runs_once_ready(self):
        folder = Path(self.tmp.name) / "commands"
        event = unique_event()
        CommandBox(folder, event).send(Command(color="#ff0000"))      # (a second start, before the first was up)
        app = self.app()
        server = CommandBox(folder, event)
        try:
            server.serve(app.run_command)
            time.sleep(0.3)
            self.assertEqual(self.look()[2], "#123456")
            app._lights_ready.set()
            end = time.monotonic() + 5
            while time.monotonic() < end and self.look()[2] != "#ff0000":
                time.sleep(0.02)
            self.assertEqual(self.look()[2], "#ff0000")
        finally:
            server.stop()

    def test_ready_when_the_lights_have_connected(self):
        m = SimpleNamespace(devices={"a": object()}, connecting=lambda: False)
        self.assertTrue(commandline.wait_until_ready(m, sleep=lambda s: None))
        busy = iter([True, True, False])
        m = SimpleNamespace(devices={"a": object()}, connecting=lambda: next(busy))
        self.assertTrue(commandline.wait_until_ready(m, sleep=lambda s: None))

    def test_ready_gives_up_after_the_timeout(self):
        now = [0.0]
        m = SimpleNamespace(devices={}, connecting=lambda: False)
        got = commandline.wait_until_ready(m, timeout=5, sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
        self.assertFalse(got)

    def test_the_manager_says_when_it_is_connecting(self):
        self.assertFalse(self.m.connecting())
        self.m._connecting.add("desk")
        self.assertTrue(self.m.connecting())


class Shortcut(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "Desktop"

    def tearDown(self):
        self.tmp.cleanup()

    def test_file_names(self):
        self.assertEqual(winutil.shortcut_file_name("Movie night"), "Glowstage \u2013 Movie night.lnk")
        self.assertEqual(winutil.shortcut_file_name('a/b:c*d?"e<f>g|h\\i'), "Glowstage \u2013 abcdefghi.lnk")
        self.assertEqual(winutil.shortcut_file_name("  ...  "), "Glowstage \u2013 lights.lnk")
        self.assertLessEqual(len(winutil.shortcut_file_name("x" * 300)), 100)

    def test_the_shortcut_goes_in_the_folder_we_gave_and_runs_the_preset(self):
        seen = {}

        def fake_run(cmd, **kw):
            seen.update(cmd=cmd, env=kw["env"])
            Path(kw["env"]["GS_LNK"]).write_bytes(b"lnk")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        icon = Path(self.tmp.name) / "icon.ico"
        lnk = winutil.make_command_shortcut("Movie night", ["--preset", "Movie night"], self.folder, icon, run=fake_run)
        self.assertEqual(lnk, self.folder / "Glowstage \u2013 Movie night.lnk")
        self.assertTrue(lnk.exists())
        want = launch_command("--preset", "Movie night")
        env = seen["env"]
        self.assertEqual(env["GS_TARGET"], want[0])
        self.assertEqual(env["GS_ARGS"], subprocess.list2cmdline(want[1:]))
        self.assertTrue(env["GS_ARGS"].endswith('--preset "Movie night"'))
        self.assertEqual(env["GS_ICON"], f"{icon},0")
        self.assertEqual(env["GS_LNK"], str(lnk))

    def test_a_failure_is_an_error_not_a_crash(self):
        fail = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "no")
        with self.assertRaises(OSError):
            winutil.make_command_shortcut("X", ["--on"], self.folder, Path("i.ico"), run=fail)

    def test_a_real_shortcut_in_a_temporary_folder(self):
        name = 'Say "hi" & more'
        lnk = winutil.make_command_shortcut(name, ["--preset", name], self.folder, Path(self.tmp.name) / "icon.ico")
        self.assertTrue(lnk.is_file())
        read = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:GS_LNK); $s.TargetPath; '|'; $s.Arguments"],
            capture_output=True, text=True, env={**os.environ, "GS_LNK": str(lnk)}, creationflags=winutil.NO_WINDOW)
        target, _, args = read.stdout.partition("|")
        self.assertEqual(target.strip(), launch_command()[0])
        self.assertIn(subprocess.list2cmdline(["--preset", name]), args.strip())


class WindowCalls(Base):
    def api(self):
        return Api(SimpleNamespace(manager=self.m))

    def test_copy_command(self):
        r = self.api().preset_command("Warm white")
        self.assertTrue(r["ok"])
        self.assertEqual(r["result"], subprocess.list2cmdline(launch_command("--preset", "Warm white")))
        self.assertTrue(r["result"].endswith('--preset "Warm white"'))

    def test_unknown_preset_is_an_error(self):
        self.assertFalse(self.api().preset_command("Nope")["ok"])
        with mock.patch.object(winutil, "make_command_shortcut") as made:
            self.assertFalse(self.api().preset_shortcut("Nope")["ok"])
            made.assert_not_called()

    def test_desktop_shortcut(self):
        with mock.patch.object(winutil, "make_command_shortcut", return_value=Path("C:/x/Glowstage \u2013 Warm white.lnk")) as made:
            r = self.api().preset_shortcut("Warm white")
        self.assertEqual(r, {"ok": True, "result": "Glowstage \u2013 Warm white"})
        made.assert_called_once_with("Warm white", ["--preset", "Warm white"])

    def test_the_window_gets_the_help(self):
        info = commandline.help_for_window()
        self.assertEqual(info["prefix"], subprocess.list2cmdline(launch_command()))
        self.assertEqual(len(info["rows"]), len(commandline.HELP))


if __name__ == "__main__":
    unittest.main()
