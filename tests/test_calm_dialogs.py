"""The dialogs and the welcome tour are as calm as the pages: one short line under a title or a control, and the
longer explanations folded away under "How it works" (moreInfo) or "Details" (foldable).

Static checks on the source of setup.js and app.js (nothing runs). A hint line is `h("p", { class: "hint", text: "..." })`
or a `text:` of a note under a control inside one of the dialog functions listed below; each must stay within
HINT_WORDS words (a ${...} piece counts as one word)."""
import re
import unittest
from pathlib import Path

UI = Path(__file__).resolve().parent.parent / "glowstage" / "ui"
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")

HINT_WORDS = 25            # (one short line: about a line and a half in the dialog)

SETUP_DIALOGS = ["renderWizard", "openHotkeys", "openCheck", "openPairDialog", "openDmxEditor", "openBalanceDialog",
                 "openGroupDialog", "confirmDeleteGroup", "confirmLoad", "openReport", "openBackups"]
APP_DIALOGS = ["openKeys", "openSavePreset", "openPresetMenu", "openSleepTimer", "openCycle", "openFocus",
               "openCountdown", "openBreathe", "openSupport", "openDropAdvice", "openHistory", "openChanges",
               "openAutomatic", "openCodeImport", "openPasteColors", "openUseLook", "openHueScenes"]


def body_of(src, name):
    m = re.search(r"^(?:async )?function %s\(" % re.escape(name), src, re.M)
    if not m:
        return None
    end = src.find("\n}\n", m.end())
    return src[m.start():end if end > 0 else len(src)]


def words(text):
    return len(re.sub(r"\$\{[^}]*\}", "x", text).split())


def hint_lines(code):
    """The text of every `class: "hint"` / `class: "control-hint"` line in a piece of source."""
    out = []
    for m in re.finditer(r'class: "(?:hint|control-hint)"[^\n]*?text: ("(?:[^"\\]|\\.)*"|`[^`]*`)', code):
        out.append(m.group(1)[1:-1])
    return out


class CalmDialogs(unittest.TestCase):
    def check(self, src, names):
        seen = 0
        for name in names:
            code = body_of(src, name)
            if code is None:
                continue
            seen += 1
            for line in hint_lines(code):
                self.assertLessEqual(words(line), HINT_WORDS, f"{name}: {line}")
        return seen

    def test_the_hint_lines_of_the_setup_dialogs_are_short(self):
        self.assertGreaterEqual(self.check(SETUP, SETUP_DIALOGS), 9)

    def test_the_hint_lines_of_the_app_dialogs_are_short(self):
        self.assertGreaterEqual(self.check(APP, APP_DIALOGS), 8)

    def test_the_tour_keeps_its_long_explanations_in_folds(self):
        tour = body_of(SETUP, "renderWizard")
        self.assertIn('moreInfo("wizard-brands"', tour)         # (the brands it works with)
        self.assertIn('moreInfo("wizard-stage"', tour)          # (how the stage is read)
        self.assertNotIn("Nothing found yet? Press Next, you can come back", tour)

    def test_the_tour_steps_stay_under_a_word_budget(self):
        tour = body_of(SETUP, "renderWizard")
        folded = re.findall(r'moreInfo\("[^"]+",(.*?)\)\);|moreInfo\("[^"]+",(.*?)\),\n', tour, re.S)
        for step in re.split(r"\n  \} else (?:if \(step === \d\) )?\{|\n  \} else if \(step === \d\) \{", tour):
            lines = hint_lines(step)
            self.assertLessEqual(sum(words(t) for t in lines), 60, step[:80])
        self.assertTrue(folded)

    def test_the_timer_dialogs_open_with_one_short_line(self):
        # (their line is a choice between "running now" and the plain one: `text: running ? ... : "..."`)
        for name in ("openSleepTimer", "openCycle", "openFocus", "openBreathe"):
            code = body_of(APP, name)
            m = re.search(r'class: "hint", text: running(.*?)\}\),', code, re.S)
            self.assertTrue(m, name)
            for lit in re.findall(r'"((?:[^"\\]|\\.)*)"|`([^`]*)`', m.group(1)):
                self.assertLessEqual(words("".join(lit)), HINT_WORDS, name)

    def test_the_things_to_try_are_one_short_line_each(self):
        for const in ("WIZ_TRY", "WIZ_KNOW"):
            block = SETUP[SETUP.index("const %s = [" % const):]
            block = block[:block.index("\n];")]
            for where, title, why in re.findall(r'\["([^"]+)", "([^"]+)", "([^"]+)"\]', block):
                self.assertLessEqual(words(why), 7, why)

    def test_hotkeys_keeps_the_key_rules_in_a_fold(self):
        code = body_of(SETUP, "openHotkeys")
        self.assertIn('moreInfo("hotkeys-keys"', code)
        self.assertNotIn("Use Ctrl, Alt, Shift or Win", "".join(hint_lines(code)))
        self.assertIn("moreInfo(", code)
        # (the one line above the rows: how to change a key)
        self.assertIn("Click a key, then press the new combination.", code)

    def test_check_my_setup_folds_the_details_of_a_row(self):
        code = body_of(SETUP, "checkRow")
        self.assertIn('foldable("check:" + r.title, "Details"', code)
        self.assertIn("What to do: ", code)                      # (the tip stays in view: it is what the user needs)

    def test_report_a_problem_folds_the_how(self):
        code = body_of(SETUP, "openReport")
        self.assertIn('moreInfo("report"', code)

    def test_what_a_destructive_button_deletes_is_still_said(self):
        self.assertIn("Your lights don't change.", body_of(SETUP, "confirmDeleteGroup"))
        self.assertIn("Your lights don't change.", body_of(APP, "confirmDeletePreset"))
        self.assertIn("What you have now is kept as a copy", body_of(SETUP, "confirmLoad"))

    def test_the_keyboard_shortcuts_say_when_they_are_off(self):
        code = body_of(APP, "openKeys")
        self.assertIn("Off now: switch them on in Setup", code)

    def test_every_dialog_still_has_its_own_ok_button_text(self):
        # (a smoke check that the words were cut, not the buttons)
        for src, names in ((SETUP, ["confirmDeleteGroup", "openGroupDialog", "openPairDialog", "openDmxEditor"]),
                           (APP, ["openSavePreset", "openCountdown", "openFocus", "openBreathe"])):
            for name in names:
                self.assertRegex(body_of(src, name), r'ok: ', name)


if __name__ == "__main__":
    unittest.main()
