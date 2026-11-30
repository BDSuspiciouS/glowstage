"""Odd arguments on the command line (commandline.py): handled and logged, never a crash, and a name can't
carry a control character into the log or the Undo history."""

import unittest

from glowstage.commandline import MAX_NAME, Command, parse


class OddArguments(unittest.TestCase):
    def test_nothing_crashes(self):
        odd = [[], [""], ["--"], ["---"], ["--preset"], ["--preset", ""], ["--preset", "--on"], ["--brightness", "-5"],
               ["--brightness", "NaN"], ["--brightness", "1e3"], ["--brightness", "٣٣"], ["--brightness", "²"],
               ["--brightness", "9" * 5000], ["--times", "٣"], ["--times", "9"], ["--times", "0"], ["--flash", "red"],
               ["--flash", "#" * 1000], ["--color", "#12345"], ["--color", "#gggggg"], ["--color", "\x00"], ["--group", "\n"],
               ["--preset", "x" * 100000], ["--preset=" + "=" * 100], ["--effect", "‮ "], ["--on", "--off"],
               ["--on", "--on", "--on"], ["\x00"], ["--preset\x00", "a"], ["--PRESET", "a"], ["-preset", "a"],
               ["--preset", "a", "--preset", "b"], ["--after", "123", "--minimized"], ["--times", "3"], ["--flash"],
               ["--flash=", "--times="], ["=", "=="], ["--=--"]]
        for argv in odd:
            with self.subTest(argv=[a[:20] for a in argv]):
                got = parse(argv)
                self.assertIsInstance(got.command, Command)
                self.assertIsInstance(got.problems, list)
                for name in (got.command.preset, got.command.effect, got.command.group):
                    self.assertTrue(name is None or len(name) <= MAX_NAME)

    def test_a_name_has_no_control_characters(self):
        for text in ("a\nb", "a\r\nINFO forged", "a\x1b[2Jb", "a\tb", "a\x00b", "a b", "a\x85b", "\n\n"):
            with self.subTest(text=text):
                for flag, field in (("--preset", "preset"), ("--effect", "effect"), ("--group", "group")):
                    name = getattr(parse([flag, text]).command, field)
                    self.assertTrue(name is None or (name.isprintable() and name == name.strip()), repr(name))
        self.assertEqual(parse(["--preset", "a\nb"]).command.preset, "a b")
        self.assertIsNone(parse(["--preset", "\n \t"]).command.preset)

    def test_a_name_from_a_file_has_no_control_characters_either(self):
        got = Command.from_dict({"preset": "x\nINFO forged", "group": "\x1b[31m", "effect": ["a"], "brightness": "--5", "flash": "\n"})
        self.assertEqual((got.preset, got.group, got.effect, got.brightness, got.flash), ("x INFO forged", "[31m", None, None, None))
        self.assertNotIn("\n", got.words())

    def test_a_normal_name_is_kept_as_typed(self):
        self.assertEqual(parse(["--preset", "Movie  night"]).command.preset, "Movie  night")
        self.assertEqual(parse(["--preset", "  Café 💡 "]).command.preset, "Café 💡")


if __name__ == "__main__":
    unittest.main()
