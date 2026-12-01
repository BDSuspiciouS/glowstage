"""The welcome tour's last step ("Good to know"): a few things worth knowing, each opening the right place.

Reads the source: the step exists, every item points at a target showNew knows and a Setup section that
exists, and the main button still finishes the tour.
"""
import re
import unittest
from pathlib import Path

from glowstage import whatsnew

UI = Path(__file__).resolve().parent.parent / "glowstage" / "ui"
SETUP = (UI / "setup.js").read_text(encoding="utf-8")
APP = (UI / "app.js").read_text(encoding="utf-8")


def know_items():
    body = SETUP[SETUP.index("const WIZ_KNOW = ["):]
    body = body[:body.index("\n];")]
    return re.findall(r'\["([^"]+)", "([^"]+)", "([^"]+)"\]', body)


class LastStep(unittest.TestCase):
    def test_the_step_exists_and_is_the_last_one(self):
        steps = re.search(r"const WIZ_STEPS = \[(.*?)\];", SETUP).group(1)
        self.assertTrue(steps.rstrip().endswith('"Good to know"'))
        self.assertIn("step === 4", SETUP)
        self.assertIn('text: "Good to know"', SETUP)

    def test_four_or_five_short_plain_items(self):
        items = know_items()
        self.assertIn(len(items), (4, 5))
        for where, title, why in items:
            self.assertLess(len(title) + len(why), 90, title)    # one line
            self.assertNotIn("!", title + why)
            self.assertTrue(why.endswith("."), title)
            self.assertEqual(title, title[0].upper() + title[1:])
            self.assertNotRegex(title + why, r"\b(colour|favourite|grey)\b")      # US spelling

    def test_items_point_at_real_places(self):
        for where, _, _ in know_items():
            self.assertIn(where, whatsnew.GOES)                  # the same targets the update card uses
            if where.startswith("setup:"):
                self.assertIn(f'id: "set-{where[6:]}"', SETUP)
            elif where.startswith("presets:"):
                self.assertIn(f'where.startsWith("presets:")', APP)
                self.assertIn({"picture": "#from-picture"}[where[8:]], APP)
        self.assertIn('where.startsWith("setup:")', APP)

    def test_each_item_closes_the_tour_then_shows_it(self):
        block = SETUP[SETUP.index("function wizardKnow("):]
        step = SETUP[SETUP.index("} else if (step === 4) {"):SETUP.index("} else {", SETUP.index("} else if (step === 4) {"))]
        self.assertIn("await finishWizard(); showNew(where);", step)
        self.assertIn('type: "button"', step)
        self.assertIn("text: title", step)                       # a button with a name
        self.assertIn("wizardKnow(devs.length > 0)", step)
        self.assertIn("presets:", block)                         # (left out when there are no lights)

    def test_the_main_button_still_finishes_the_tour(self):
        self.assertIn('step === WIZ_STEPS.length - 1 ? "Finish" : "Next"', SETUP)
        self.assertIn("if (S.wiz.step >= WIZ_STEPS.length - 1) return finishWizard();", SETUP)
        self.assertIn('$("#wizard-skip").hidden = step === WIZ_STEPS.length - 1;', SETUP)

    def test_heading_and_dialog_conventions_as_the_other_steps(self):
        step = SETUP[SETUP.index("} else if (step === 4) {"):]
        self.assertIn('h("h2", { id: "wizard-title"', step[:200])
        self.assertIn('aria-labelledby="wizard-title"', (UI / "index.html").read_text(encoding="utf-8"))
        self.assertIn("$(\"#wizard-next\").focus();", SETUP)     # focus goes to the tour's button when it opens

    def test_the_mock_can_show_the_tour(self):
        mock = (UI / "mock.js").read_text(encoding="utf-8")
        self.assertIn("setup_done: !/[?&]tour\\b/.test(location.search)", mock)


if __name__ == "__main__":
    unittest.main()
