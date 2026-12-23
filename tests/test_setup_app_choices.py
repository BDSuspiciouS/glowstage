"""Setup → App asks one question per row: "New versions" and "When Windows shuts down, switch off" are each one list
over two settings, and the command line has a window of its own. Jumps by the old keys still land.

Drawn and clicked with the real code of glowstage/ui (tests/setup_app_choices_runner.js)."""

import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
RUNNER = Path(__file__).parent / "setup_app_choices_runner.js"

NEW, OFF = "New versions", "When Windows shuts down, switch off"


def run(**case):
    out = subprocess.run(["node", str(RUNNER)], input=json.dumps(case), capture_output=True, text=True,
                         encoding="utf-8", check=True, cwd=ROOT).stdout
    return json.loads(out)


def updates(check, auto):
    return {"check_updates": check, "auto_update": auto}


def lights(pc, room):
    return {"pc_lights_off_at_shutdown": pc, "room_lights_off_at_shutdown": room}


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class NewVersions(unittest.TestCase):
    def test_the_list_shows_what_the_two_settings_do(self):
        # (installing with the daily check off: Glowstage only hears of a version when you check, and then installs it)
        for check, auto, chosen, says in ((True, True, "install", "Installs when you quit, or after 20 idle minutes."),
                                          (True, False, "tell", "when you click Update now"),
                                          (False, False, "check", "only when you check"),
                                          (False, True, "check", "installs by itself")):
            with self.subTest(check=check, auto=auto):
                row = run(settings=updates(check, auto))["lists"][NEW]
                self.assertEqual((row["chosen"], row["find"]), (chosen, "auto-update"))
                self.assertEqual(row["options"], ["Install by themselves", "Tell me", "Only when I check"])
                self.assertIn(says, row["sub"])
                self.assertIn("sends nothing about you", row["sub"])

    def test_without_restoring_the_lights_it_only_goes_in_at_a_quit(self):
        sub = run(settings={**updates(True, True), "restore_on_launch": False})["lists"][NEW]["sub"]
        self.assertIn("Installs when you quit.", sub)
        self.assertNotIn("idle", sub)

    def test_a_copy_that_cannot_install_has_no_first_choice_and_says_why(self):
        r = run(settings=updates(True, True), can=False)
        row = r["lists"][NEW]
        self.assertEqual((row["chosen"], row["options"]), ("tell", ["Tell me", "Only when I check"]))
        self.assertIn("You download it yourself.", row["sub"])
        self.assertIn("can't update itself", r["page"])

    def test_each_choice_saves_both_settings(self):
        for value, want in (("install", (True, True)), ("tell", (True, False)), ("check", (False, False))):
            for start in ((True, True), (True, False), (False, False), (False, True)):
                with self.subTest(value=value, start=start):
                    r = run(settings=updates(*start), pick=[NEW, value])
                    self.assertEqual((r["settings"]["check_updates"], r["settings"]["auto_update"]), want)
                    self.assertEqual((r["sig"], r["refreshed"], r["toasts"]), ("", 1, []))

    def test_a_refused_second_save_puts_the_first_back(self):
        r = run(settings=updates(False, False), pick=[NEW, "install"], refuse=["auto_update"])
        self.assertEqual(r["calls"], [["set_setting", "check_updates", True], ["set_setting", "auto_update", True],
                                      ["set_setting", "check_updates", False]])
        self.assertEqual(r["lists"][NEW]["chosen"], "check")
        self.assertEqual(r["toasts"], ["Refused: auto_update"])

    def test_a_refused_first_save_leaves_it_at_that(self):
        r = run(settings=updates(False, False), pick=[NEW, "install"], refuse=["check_updates"])
        self.assertEqual(len(r["calls"]), 1)
        self.assertEqual((r["lists"][NEW]["chosen"], r["sig"]), ("check", ""))
        self.assertEqual(r["toasts"], ["Refused: check_updates"])


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class ShutDown(unittest.TestCase):
    CHOICES = {"all": (True, True), "pc": (True, False), "room": (False, True), "none": (False, False)}

    def test_the_list_shows_the_two_settings_and_saves_them(self):
        for value, (pc, room) in self.CHOICES.items():
            with self.subTest(value):
                row = run(settings=lights(pc, room))["lists"][OFF]
                self.assertEqual((row["chosen"], row["find"]), (value, "pc_lights_off_at_shutdown"))
                self.assertEqual(row["options"], ["All lights", "The PC's lights", "The room lights", "Nothing"])
                got = run(settings=lights(not pc, not room), pick=[OFF, value])["settings"]
                self.assertEqual((got["pc_lights_off_at_shutdown"], got["room_lights_off_at_shutdown"]), (pc, room))

    def test_a_refused_save_leaves_both_as_they_were(self):
        r = run(pick=[OFF, "none"], refuse=["room_lights_off_at_shutdown"])
        self.assertTrue(r["settings"]["pc_lights_off_at_shutdown"])
        self.assertEqual(r["lists"][OFF]["chosen"], "all")
        self.assertEqual(r["toasts"], ["Refused: room_lights_off_at_shutdown"])

    def test_no_text_on_the_tab_is_broken(self):
        page = run()["page"]
        for broken in ("[object", "undefined", "NaN"):
            self.assertNotIn(broken, page)


@unittest.skipUnless(shutil.which("node"), "Node is needed")
class Jumps(unittest.TestCase):
    def test_the_old_keys_land_on_the_row_that_holds_them_now(self):
        for old, row in (("check_updates", "auto-update"), ("auto-update", "auto-update"),
                         ("pc_lights_off_at_shutdown", "pc_lights_off_at_shutdown"),
                         ("room_lights_off_at_shutdown", "pc_lights_off_at_shutdown")):
            with self.subTest(old):
                r = run(jump=old)
                self.assertEqual((r["findKey"], r["went"]), (row, ["setup"]))

    def test_command_line_options_opens_its_window(self):
        r = run(jump="command-line")
        self.assertEqual(r["went"], [])
        (window,) = r["windows"]
        self.assertEqual((window["title"], window["wide"], window["top"]), ("Command line", True, True))
        self.assertIn("--on", window["text"])
        self.assertIn("Copy", window["text"])

    def test_the_strobe_entry_goes_to_the_switch_on_the_light_show_page(self):
        out = subprocess.run(["node", "-e", "process.stdout.write(JSON.stringify(require('./glowstage/ui/commands.js').SETTINGS))"],
                             capture_output=True, text=True, encoding="utf-8", check=True, cwd=ROOT).stdout
        (entry,) = [s for s in json.loads(out) if s["name"] == "Strobe flashes in the light show"]
        self.assertEqual((entry["where"], entry["go"]), ("Light show", "show:#show-strobe"))
        self.assertIn('id="show-strobe"', (ROOT / "glowstage" / "ui" / "index.html").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
