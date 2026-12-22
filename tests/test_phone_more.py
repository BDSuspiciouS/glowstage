"""The phone page's More tab as a short list (phone.html): one row per part with its name and its state, a tap opens the part's
controls under it, the state words of a running timer, busy and an idle part, a part that stays open when the page redraws (and keeps
what is typed in it), one open at a time, and the ARIA of the rows."""
import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from glowstage.paths import UI_DIR

PHONE = (UI_DIR / "phone.html").read_text(encoding="utf-8").replace("\r\n", "\n")
STYLE = PHONE[PHONE.index("<style>"):PHONE.index("</style>")]
RUNNER = Path(__file__).parent / "phone_more_runner.js"
NODE = shutil.which("node") or (r"C:\Program Files\nodejs\node.exe" if os.path.exists(r"C:\Program Files\nodejs\node.exe") else None)

LIGHTS_AND_LOOKS = ["looks", "show", "busy", "sound", "photo", "find", "auto"]
TIMERS = ["countdown", "focus", "sleep", "breathe"]
PARTS = LIGHTS_AND_LOOKS + TIMERS
NAMES = ["Looks", "Light show", "Busy", "Sound alerts", "From a photo", "Find my lights", "Automatic looks", "Countdown", "Focus timer",
         "Sleep timer", "Breathe"]


def more() -> str:
    start = PHONE.index('<div id="panel-more"')
    return PHONE[start:PHONE.index("</main>")]


def rule(selector: str) -> str:
    return re.search(re.escape(selector) + r"\s*\{([^}]*)\}", STYLE).group(1)


class Markup(unittest.TestCase):
    def test_one_row_per_part_in_order_with_its_name_and_a_state(self):
        rows = re.findall(r'<details id="part-(\w+)">\s*<summary><h2[^>]*>([^<]+)</h2><span class="sr-only">: </span>'
                          r'<span class="part-state" id="state-(\w+)">([^<]+)</span></summary>', more())
        self.assertEqual([r[0] for r in rows], PARTS)
        self.assertEqual([r[1] for r in rows], NAMES)
        for pid, _name, state_id, text in rows:
            self.assertEqual(state_id, pid)
            self.assertTrue(text.strip())                       # (a state is there before the PC has answered)
            self.assertLessEqual(len(text.split()), 4, text)    # ("in a few words")

    def test_each_part_is_a_section_with_its_controls_in_a_body_under_the_row(self):
        self.assertEqual(more().count('<section class="part"'), len(PARTS))
        self.assertEqual(more().count('<div class="part-body">'), len(PARTS))
        for pid in PARTS:
            block = re.search(rf'<details id="part-{pid}">(.*?)</details>', more(), re.S).group(1)
            self.assertLess(block.index("</summary>"), block.index('<div class="part-body">'))
            self.assertRegex(block, r'<(button|input)|id="(looks|countdown-list|sleep)"')     # (its control, or the box the page draws it in)

    def test_every_control_is_still_there_under_its_id(self):
        for needle in ('id="looks"', 'id="show"', 'id="countdown-list"', 'id="countdown-choices"', 'id="focus-start"', 'id="focus-stop"', 'id="sleep"',
                       'id="breathe-lengths"', 'id="breathe-stop"', 'id="busy"', 'id="busy-note"', 'id="sound"', 'id="sound-note"', 'id="photo-btn"',
                       'id="photo-name"', 'id="find"', 'id="auto-box"', 'id="pause-hour"', 'id="pause-tomorrow"', 'id="countdown-title"'):
            self.assertIn(needle, more())

    def test_the_summary_is_a_native_disclosure_not_a_div_with_a_click(self):
        self.assertEqual(more().count("<summary>"), len(PARTS))
        self.assertNotIn("aria-expanded", more())                # (a <details> says expanded and collapsed itself)
        self.assertNotRegex(more(), r"<details[^>]*\sopen[\s>]")  # (all closed to start with)

    def test_the_state_is_not_a_live_region(self):
        self.assertNotRegex(more(), r'<summary[^>]*aria-live')
        self.assertNotRegex(more(), r'id="state-\w+"[^>]*(aria-live|role=)')

    def test_a_row_is_a_touch_target_with_a_visible_focus_and_a_marker(self):
        summary = rule(".part summary")
        self.assertGreaterEqual(int(re.search(r"min-height:\s*(\d+)px", summary).group(1)), 44)
        self.assertIn("cursor: pointer", summary)
        self.assertRegex(STYLE, r"\.part summary:focus-visible\s*\{[^}]*outline-offset")      # (the page's ring, kept inside the card)
        self.assertRegex(STYLE, r"\.part summary h2:focus\s*\{[^}]*outline: 2px solid")        # (the Countdown title takes the focus after Stop)
        self.assertIn("rotate(-135deg)", STYLE)                  # (the chevron turns when the part is open)
        self.assertIn(".part details.is-running .part-state", STYLE)

    def test_a_running_part_is_told_in_words_and_weight_not_color_alone(self):
        self.assertIn("font-weight: 600", rule(".part details.is-running .part-state"))
        script = PHONE[PHONE.index("function partStates"):PHONE.index("function renderParts")]
        self.assertEqual(script.count("Running"), 5)             # (show, countdown, focus, sleep and breathe: "Running", then how long)

    def test_one_part_is_open_at_a_time_and_a_redraw_does_not_touch_it(self):
        script = PHONE[PHONE.index("let openPart"):PHONE.index("// What runs, on every tab")]
        self.assertIn(".open = false", script)
        render = PHONE[PHONE.index("function renderParts"):PHONE.index("// One part is open at a time")]
        self.assertNotIn(".open", render)
        self.assertNotIn("replaceChildren", render)


@unittest.skipUnless(NODE, "needs Node")
class PageRuns(unittest.TestCase):
    def run_page(self, **options) -> list[dict]:
        out = subprocess.run([NODE, str(RUNNER), str(UI_DIR / "phone.html"), json.dumps(options)], capture_output=True, text=True,
                             encoding="utf-8", timeout=60)
        result = json.loads(out.stdout)
        self.assertNotIn("crash", result)
        self.assertEqual(result["parts"], PARTS)
        return result["snapshots"]

    RUNNING = dict(
        focus={"phase": "work", "label": "Work, round 1 of 4", "text": "18:00 left, then a break of 5 minutes.", "last": ""},
        breathe={"phase": "in", "label": "Box: breathe in", "text": "2:00 left", "last": "", "minutes": 3, "lengths": [1, 3], "patterns": []},
        countdown={"items": [{"id": 7, "name": "Tea", "state": "running", "clock": "4:59", "left": 299}], "choices": [3], "full": False},
        busy={"on": True, "state": "busy", "text": "Busy until 14:00"}, show=True, sleep={"until": 1_900_000_000},
        sound={"on": True, "last": ""}, current={"color": "", "effect": "fire"})

    def test_everything_off_says_so_row_by_row(self):
        snap = self.run_page()[0]
        self.assertEqual(snap["states"], {"looks": "None", "show": "Off", "countdown": "Off", "focus": "Off", "sleep": "Off", "breathe": "Off",
                                          "busy": "Off", "sound": "Off", "photo": "", "find": "", "auto": ""})     # (the last three never change: their words are in the markup)
        self.assertEqual(snap["running"], [])
        self.assertEqual(snap["open"], [])

    def test_running_parts_show_how_long_is_left(self):
        snap = self.run_page(state=self.RUNNING)[0]
        self.assertEqual(snap["states"]["countdown"], "Running · 4:59")
        self.assertEqual(snap["states"]["focus"], "Running · 18:00")
        self.assertEqual(snap["states"]["breathe"], "Running · 2:00")
        self.assertEqual(snap["states"]["busy"], "Busy until 14:00")
        self.assertEqual(snap["states"]["show"], "Running")
        self.assertTrue(snap["states"]["sleep"].startswith("Running · off at "))        # (the clock is local time)
        self.assertEqual(snap["states"]["sound"], "Listening")
        self.assertEqual(snap["states"]["looks"], "Fire")
        self.assertEqual(snap["running"], ["show", "busy", "sound", "countdown", "focus", "sleep", "breathe"])

    def test_several_countdowns_a_ringing_one_and_the_other_states(self):
        two = {"countdown": {"items": [{"id": 1, "name": "A", "state": "running", "clock": "", "left": 120},
                                       {"id": 2, "name": "B", "state": "running", "clock": "", "left": 60}], "choices": [3], "full": False}}
        ring = {"countdown": {"items": [{"id": 1, "name": "Tea", "state": "ringing", "clock": "0:00", "left": 0}], "choices": [3], "full": False}}
        self.assertEqual(self.run_page(state=two)[0]["states"]["countdown"], "2 running · 1:00")
        self.assertEqual(self.run_page(state=ring)[0]["states"]["countdown"], "Tea is done")
        self.assertEqual(self.run_page(state={"busy": {"on": False, "state": "", "text": ""}})[0]["states"]["busy"], "Not set up")
        self.assertEqual(self.run_page(state={"busy": {"on": True, "state": "free", "text": ""}})[0]["states"]["busy"], "Free")
        self.assertEqual(self.run_page(state={"sound": {"on": True, "last": "", "problem": "The microphone isn't there"}})[0]["states"]["sound"], "Problem")
        self.assertEqual(self.run_page(state={"sound": {"on": False, "last": "", "clap": True}})[0]["states"]["sound"], "Two claps on")
        done = {"breathe": {"phase": "done", "label": "Done", "text": "", "last": "", "minutes": 3, "lengths": [1], "patterns": []}}
        snap = self.run_page(state=done)[0]
        self.assertEqual(snap["states"]["breathe"], "Done")
        self.assertNotIn("breathe", snap["running"])

    def test_the_state_follows_the_pc_after_a_redraw(self):
        snaps = self.run_page(steps=["state:" + json.dumps({"busy": {"on": True, "state": "busy", "text": "Busy"}}), "poll"])
        self.assertEqual(snaps[0]["states"]["busy"], "Off")
        self.assertEqual(snaps[-1]["states"]["busy"], "Busy")
        self.assertEqual(snaps[-1]["running"], ["busy"])

    def test_tapping_a_row_opens_that_part_only_and_asks_nothing_of_the_pc(self):
        snaps = self.run_page(steps=["open:countdown", "close:countdown"])
        self.assertEqual([s["open"] for s in snaps], [[], ["countdown"], []])
        self.assertEqual([r for s in snaps for r in s["requests"]], [])

    def test_one_part_is_open_at_a_time(self):
        snaps = self.run_page(steps=["open:focus", "open:busy", "open:looks"])
        self.assertEqual([s["open"] for s in snaps], [[], ["focus"], ["busy"], ["looks"]])

    def test_an_open_part_survives_a_redraw_and_keeps_what_is_typed(self):
        snaps = self.run_page(steps=["open:photo", "type:Evening glow", "state:" + json.dumps({"brightness": 20, "show": True}), "poll", "poll"])
        for snap in snaps[1:]:
            self.assertEqual(snap["open"], ["photo"])
        self.assertEqual(snaps[-1]["typed"], "Evening glow")
        self.assertEqual(snaps[-1]["states"]["show"], "Running")           # (and the rows around it did follow the PC)

    def test_the_row_you_open_keeps_its_place_when_the_one_above_folds(self):
        snaps = self.run_page(steps=["open:looks", "open:busy"])
        self.assertEqual(snaps[2]["open"], ["busy"])
        self.assertEqual(snaps[1]["scrollBys"], [])                         # (nothing above it moved: no correction)
        self.assertEqual(snaps[2]["scrollBys"], [[0, 150]])                 # (Looks folded: the row is moved back to where it was)

    def test_what_is_on_comes_first_and_the_rest_keeps_its_order_in_two_groups(self):
        snap = self.run_page(state=self.RUNNING)[0]
        self.assertEqual(snap["order"], {"on": ["show", "busy", "sound", "countdown", "focus", "sleep", "breathe"],
                                         "lights": ["looks", "photo", "find", "auto"], "timers": []})
        self.assertEqual(snap["groupsHidden"], {"lights": False, "timers": True})
        idle = self.run_page()[0]
        self.assertEqual(idle["order"], {"on": [], "lights": LIGHTS_AND_LOOKS, "timers": TIMERS})

    def test_nothing_moves_while_you_look_and_the_next_opening_of_the_tab_sorts_again(self):
        sleeping = "state:" + json.dumps({"sleep": {"until": 1_900_000_000}})
        snaps = self.run_page(steps=["tab:more", "open:sleep", sleeping, "poll", "tab:home", "tab:more"])
        self.assertEqual(snaps[4]["order"], snaps[0]["order"])
        self.assertEqual(snaps[4]["states"]["sleep"][:7], "Running")
        self.assertEqual(snaps[4]["stops"]["sleep"], ["Stop", "Stop the sleep timer"])
        self.assertEqual(snaps[-1]["order"]["on"], ["sleep"])
        self.assertEqual(snaps[-1]["order"]["timers"], ["countdown", "focus", "breathe"])

    def test_what_stopped_goes_back_to_its_group_the_next_time(self):
        # (its row was once taken off the page with the ones that are on, and looked up after that: gone until a reload)
        off = {"show": False, "sleep": None, "busy": {"on": True, "state": "", "text": ""}, "sound": {"on": False, "last": ""},
               "focus": {"phase": "", "label": "", "text": "", "last": ""}, "countdown": {"items": [], "choices": [3], "full": False},
               "breathe": {"phase": "", "label": "", "text": "", "last": "", "minutes": 3, "lengths": [1], "patterns": []}}
        snaps = self.run_page(state=self.RUNNING, steps=["tab:more", "state:" + json.dumps(off), "poll", "tab:home", "tab:more", "poll"])
        self.assertEqual(snaps[-1]["order"], {"on": [], "lights": LIGHTS_AND_LOOKS, "timers": TIMERS})
        self.assertEqual(snaps[-1]["states"]["show"], "Off")

    def test_two_quick_taps_answered_the_other_way_round_show_what_is_true(self):
        both = {"show": True, "sleep": {"until": 1_900_000_000}}
        gone = "state:" + json.dumps({"show": False, "sleep": None})
        snaps = self.run_page(state=both, steps=["tab:more", "late:show", "stop:sleep", gone, "arrive"])
        self.assertEqual(snaps[3]["states"]["show"], "Running")              # (the answer to the second tap was made before the first was done)
        self.assertEqual(snaps[-1]["states"]["show"], "Off")
        self.assertEqual(snaps[-1]["states"]["sleep"], "Off")

    def test_the_show_button_asks_for_what_it_says(self):
        self.assertEqual(self.run_page(steps=["press:show"])[-1]["requests"], [{"do": "show", "on": True}])
        self.assertEqual(self.run_page(state={"show": True}, steps=["press:show"])[-1]["requests"], [{"do": "show", "on": False}])

    def test_every_row_that_is_on_has_its_button_and_no_other(self):
        snap = self.run_page(state=self.RUNNING)[0]
        self.assertEqual(snap["stops"], {
            "show": ["Stop", "Stop the light show"], "busy": ["Off", "Off: busy"], "sound": ["Off", "Off: sound alerts"],
            "countdown": ["Stop", "Stop Tea"], "focus": ["Stop", "Stop the focus timer"], "sleep": ["Stop", "Stop the sleep timer"],
            "breathe": ["Stop", "Stop breathing"]})
        self.assertEqual(self.run_page()[0]["stops"], {})

    def test_one_tap_on_the_button_stops_it_and_the_row_stays_where_it_is(self):
        stops = ["show", "busy", "sound", "countdown", "focus", "sleep", "breathe"]
        snaps = self.run_page(state=self.RUNNING, steps=["tab:more"] + ["stop:" + s for s in stops])
        self.assertEqual(snaps[-1]["requests"], [
            {"do": "show", "on": False}, {"do": "busy", "action": "free"}, {"do": "soundalerts", "on": False}, {"do": "countdown", "action": "stop", "id": 7},
            {"do": "focus", "action": "stop"}, {"do": "sleep", "minutes": 0}, {"do": "breathe", "action": "stop"}])
        self.assertEqual(snaps[-1]["open"], [])                    # (stopping opens nothing)

    def test_the_countdown_button_says_done_or_stop_all(self):
        def countdown(*states):
            return {"countdown": {"items": [{"id": n, "name": f"C{n}", "state": s, "clock": "", "left": 60} for n, s in enumerate(states, 1)],
                                  "choices": [3], "full": False}}
        two = self.run_page(state=countdown("running", "running"), steps=["stop:countdown"])
        self.assertEqual(two[0]["stops"]["countdown"], ["Stop all", "Stop all countdowns"])
        self.assertEqual(two[-1]["requests"], [{"do": "countdown", "action": "stop"}])
        ring = self.run_page(state=countdown("ringing"), steps=["stop:countdown"])
        self.assertEqual(ring[0]["stops"]["countdown"], ["Done", "Done, C1"])
        self.assertEqual(ring[-1]["requests"], [{"do": "countdown", "action": "done"}])

    def test_the_button_is_beside_the_row_not_inside_it_and_big_enough(self):
        for pid in ("show", "busy", "sound", "countdown", "focus", "sleep", "breathe"):
            self.assertRegex(more(), rf'</details>\n    <button class="chip part-stop" id="stop-{pid}" type="button" aria-label="[^"]+" hidden>')
        self.assertRegex(STYLE, r"\.chip \{[^}]*min-height: 44px")
        self.assertIn(".part-stop[hidden] { display: none; }", STYLE)


if __name__ == "__main__":
    unittest.main()
