"""The phone page's More tab as a short list (phone.html): one row per part. What is one switch is a switch on its row, what is one
action has its button there, and what has choices opens them under the row (with its state in a few words). The lines and words of a
running timer, busy and an idle part, a part that stays open when the page redraws, one open at a time, and the ARIA of the rows."""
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
FOLDS = ["looks", "auto", "countdown", "sleep", "breathe"]              # (the rows with choices: they open)
SWITCHES = {"show": "Light show", "busy": "Busy", "sound": "Sound alerts"}
ACTIONS = {"photo": ["photo-btn"], "find": ["find"], "focus": ["focus-start", "focus-skip", "focus-stop"]}
NAMES = ["Looks", "Light show", "Busy", "Sound alerts", "From a photo", "Find my lights", "Pause automatic looks", "Countdown", "Focus timer",
         "Sleep timer", "Breathe"]


def more() -> str:
    start = PHONE.index('<div id="panel-more"')
    return PHONE[start:PHONE.index("</main>")]


def rule(selector: str) -> str:
    return re.search(re.escape(selector) + r"\s*\{([^}]*)\}", STYLE).group(1)


class Markup(unittest.TestCase):
    def test_one_row_per_part_in_order_with_its_name(self):
        rows = re.findall(r'<section class="part" id="([\w-]+)">.*?<h2[^>]*>([^<]+)</h2>', more(), re.S)
        self.assertEqual([r[0] for r in rows], ["auto-box" if p == "auto" else "row-" + p for p in PARTS])
        self.assertEqual([r[1] for r in rows], NAMES)
        self.assertEqual(re.findall(r' id="part-(\w+)"', more()), PARTS)

    def test_only_what_has_choices_opens_and_its_state_is_a_few_words(self):
        self.assertEqual(re.findall(r'<details id="part-(\w+)">', more()), FOLDS)
        rows = re.findall(r'<details id="part-(\w+)">\s*<summary><h2[^>]*>[^<]+</h2><span class="sr-only">: </span>'
                          r'<span class="part-state" id="state-(\w+)">([^<]*)</span></summary>', more())
        self.assertEqual([r[0] for r in rows], [p for p in FOLDS if p != "auto"])
        self.assertIn('<details id="part-auto">\n      <summary><h2>Pause automatic looks</h2></summary>', more())     # (its name says it all)
        for pid, state_id, text in rows:
            self.assertEqual(state_id, pid)
            self.assertLessEqual(len(text.split()), 4, text)    # ("in a few words")
            self.assertNotEqual(text, "None")
        self.assertEqual(more().count('<div class="part-body">'), len(FOLDS))
        for pid in FOLDS:
            block = re.search(rf'<details id="part-{pid}">(.*?)</details>', more(), re.S).group(1)
            self.assertLess(block.index("</summary>"), block.index('<div class="part-body">'))
            self.assertRegex(block, r'<(button|input)|id="(looks|countdown-list|sleep)"')     # (its control, or the box the page draws it in)

    def test_a_switch_is_on_its_row_named_by_the_row_and_no_second_control(self):
        for pid, name in SWITCHES.items():
            block = re.search(rf'<section class="part" id="row-{pid}">(.*?)</section>', more(), re.S).group(1)
            self.assertIn(f'<h2 id="{pid}-name">{name}</h2>', block)
            self.assertRegex(block, rf'<button class="switch" id="{pid}" type="button" role="switch" aria-checked="false" aria-labelledby="{pid}-name" aria-describedby="{pid}-note">')
            self.assertEqual(block.count("<button"), 1, pid)

    def test_one_action_has_its_button_on_the_row(self):
        for pid, ids in ACTIONS.items():
            block = re.search(rf'<section class="part" id="row-{pid}">(.*?)</section>', more(), re.S).group(1)
            self.assertNotIn("<details", block)
            acts = re.search(r'<div class="part-acts">(.*?)</div>', block, re.S).group(1)
            self.assertEqual(re.findall(r'<button class="chip" id="([\w-]+)"', acts), ids)
        self.assertNotIn('id="stop-focus"', more())             # (its own Stop is the one)

    def test_every_control_is_still_there_under_its_id(self):
        for needle in ('id="looks"', 'id="show"', 'id="countdown-list"', 'id="countdown-choices"', 'id="focus-start"', 'id="focus-stop"', 'id="sleep"',
                       'id="breathe-lengths"', 'id="breathe-stop"', 'id="busy"', 'id="busy-note"', 'id="sound"', 'id="sound-note"', 'id="photo-btn"',
                       'id="photo-name"', 'id="find"', 'id="auto-box"', 'id="pause-hour"', 'id="pause-tomorrow"', 'id="countdown-title"'):
            self.assertIn(needle, more())

    def test_the_summary_is_a_native_disclosure_not_a_div_with_a_click(self):
        self.assertEqual(more().count("<summary>"), len(FOLDS))
        self.assertNotIn("aria-expanded", more())                # (a <details> says expanded and collapsed itself)
        self.assertNotRegex(more(), r"<details[^>]*\sopen[\s>]")  # (all closed to start with)

    def test_a_group_is_one_card_with_lines_between_its_rows(self):
        self.assertIn("background: var(--card)", rule("#more-on, #more-lights, #more-timers"))
        self.assertIn("background: none", rule(".part"))
        self.assertIn("margin: 0", rule(".part"))
        self.assertIn("border-top: 1px solid var(--line)", rule(".part:not([hidden]) ~ .part"))
        forced = STYLE[STYLE.index("@media (forced-colors: active)"):]
        self.assertIn("#more-on, #more-lights, #more-timers { border: 1px solid CanvasText; }", forced)

    def test_the_state_is_not_a_live_region(self):
        self.assertNotRegex(more(), r'<summary[^>]*aria-live')
        self.assertNotRegex(more(), r'id="state-\w+"[^>]*(aria-live|role=)')

    def test_a_row_is_a_touch_target_with_a_visible_focus_and_a_marker(self):
        self.assertGreaterEqual(int(re.search(r"min-height:\s*(\d+)px", rule(".part-row")).group(1)), 44)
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
        self.assertEqual(script.count("Running"), 3)             # (countdown, sleep and breathe: "Running", then how long)
        self.assertIn("font-weight: 600", rule(".part .is-running .part-line"))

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
        self.assertEqual(snap["states"], {"looks": "", "countdown": "Off", "sleep": "Off", "breathe": "Off", "auto": ""})     # (auto never changes: its words are in the markup)
        self.assertEqual(snap["switches"], {"show": "false", "busy": "false", "sound": "false"})
        self.assertEqual(snap["lines"], {"busy": "Turns the light by your door red", "sound": "Choose the sounds in Setup on the PC", "focus": ""})
        self.assertEqual(snap["buttons"], ["photo-btn", "find", "focus-start"])
        self.assertEqual(snap["disabled"], [])
        self.assertEqual(snap["running"], [])
        self.assertEqual(snap["open"], [])

    def test_running_parts_show_how_long_is_left(self):
        snap = self.run_page(state=self.RUNNING)[0]
        self.assertEqual(snap["states"]["countdown"], "Running · 4:59")
        self.assertEqual(snap["states"]["breathe"], "Running · 2:00")
        self.assertTrue(snap["states"]["sleep"].startswith("Running · off at "))        # (the clock is local time)
        self.assertEqual(snap["states"]["looks"], "Fire")
        self.assertEqual(snap["switches"], {"show": "true", "busy": "true", "sound": "true"})
        self.assertEqual(snap["lines"], {"busy": "Busy until 14:00", "sound": "Listening for a doorbell or smoke alarm", "focus": "Work, round 1 of 4"})
        self.assertEqual(snap["buttons"], ["photo-btn", "find", "focus-skip", "focus-stop"])
        self.assertEqual(snap["running"], ["show", "busy", "sound", "countdown", "focus", "sleep", "breathe"])

    def test_the_busy_line_names_the_light_and_says_why_it_cannot_work(self):
        def line(**busy):
            return self.run_page(state={"busy": {"on": True, "state": "", "text": "", **busy}})[0]
        self.assertEqual(line(light="kb")["lines"]["busy"], "Keyboard turns red")
        self.assertEqual(line(light="kb", state="busy", text="Busy")["lines"]["busy"], "Keyboard turns red")     # (the switch says busy already)
        self.assertEqual(line(state="busy", text="Busy: on a call")["lines"]["busy"], "Busy: on a call")
        self.assertEqual(line(state="free", text="Free")["lines"]["busy"], "You're free")
        none = line(on=False)
        self.assertEqual(none["lines"]["busy"], "Choose the light that shows it in Setup on the PC.")
        self.assertEqual(none["disabled"], ["busy"])

    def test_the_sound_line_says_what_is_worth_saying(self):
        def line(**sound):
            return self.run_page(state={"sound": {"on": False, "last": "", **sound}})[0]["lines"]["sound"]
        self.assertEqual(line(clap=True), "Two claps switch the lights")
        self.assertEqual(line(on=True, last="Doorbell, 21:04"), "Last heard: Doorbell, 21:04")
        self.assertEqual(line(on=True, problem="The microphone isn't there"), "The microphone isn't there.")
        self.assertEqual(line(on=True, problem="The microphone isn't there", last="Doorbell, 21:04"), "The microphone isn't there. Last heard: Doorbell, 21:04")

    def test_several_countdowns_a_ringing_one_and_the_other_states(self):
        two = {"countdown": {"items": [{"id": 1, "name": "A", "state": "running", "clock": "", "left": 120},
                                       {"id": 2, "name": "B", "state": "running", "clock": "", "left": 60}], "choices": [3], "full": False}}
        ring = {"countdown": {"items": [{"id": 1, "name": "Tea", "state": "ringing", "clock": "0:00", "left": 0}], "choices": [3], "full": False}}
        self.assertEqual(self.run_page(state=two)[0]["states"]["countdown"], "2 running · 1:00")
        self.assertEqual(self.run_page(state=ring)[0]["states"]["countdown"], "Tea is done")
        done = {"breathe": {"phase": "done", "label": "Done", "text": "", "last": "", "minutes": 3, "lengths": [1], "patterns": []}}
        snap = self.run_page(state=done)[0]
        self.assertEqual(snap["states"]["breathe"], "Done")
        self.assertNotIn("breathe", snap["running"])

    def test_the_state_follows_the_pc_after_a_redraw(self):
        snaps = self.run_page(steps=["state:" + json.dumps({"busy": {"on": True, "state": "busy", "text": "Busy"}}), "poll"])
        self.assertEqual(snaps[0]["switches"]["busy"], "false")
        self.assertEqual(snaps[-1]["switches"]["busy"], "true")
        self.assertEqual(snaps[-1]["running"], ["busy"])

    def test_tapping_a_row_opens_that_part_only_and_asks_nothing_of_the_pc(self):
        snaps = self.run_page(steps=["open:countdown", "close:countdown"])
        self.assertEqual([s["open"] for s in snaps], [[], ["countdown"], []])
        self.assertEqual([r for s in snaps for r in s["requests"]], [])

    def test_one_part_is_open_at_a_time(self):
        snaps = self.run_page(steps=["open:sleep", "open:breathe", "open:looks"])
        self.assertEqual([s["open"] for s in snaps], [[], ["sleep"], ["breathe"], ["looks"]])

    def test_an_open_part_survives_a_redraw_and_keeps_what_is_typed(self):
        snaps = self.run_page(steps=["open:breathe", "type:Evening glow", "state:" + json.dumps({"brightness": 20, "show": True}), "poll", "poll"])
        for snap in snaps[1:]:
            self.assertEqual(snap["open"], ["breathe"])
        self.assertEqual(snaps[-1]["typed"], "Evening glow")               # (the photo's preset name, which sits under its row)
        self.assertEqual(snaps[-1]["switches"]["show"], "true")            # (and the rows around it did follow the PC)

    def test_the_row_you_open_keeps_its_place_when_the_one_above_folds(self):
        snaps = self.run_page(steps=["open:looks", "open:sleep"])
        self.assertEqual(snaps[2]["open"], ["sleep"])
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
        self.assertEqual(snaps[-1]["switches"]["show"], "false")

    def test_two_quick_taps_answered_the_other_way_round_show_what_is_true(self):
        both = {"show": True, "sleep": {"until": 1_900_000_000}}
        gone = "state:" + json.dumps({"show": False, "sleep": None})
        snaps = self.run_page(state=both, steps=["tab:more", "latepress:show", "stop:sleep", gone, "arrive"])
        self.assertEqual(snaps[3]["switches"]["show"], "true")               # (the answer to the second tap was made before the first was done)
        self.assertEqual(snaps[-1]["switches"]["show"], "false")
        self.assertEqual(snaps[-1]["states"]["sleep"], "Off")

    def test_the_show_switch_asks_for_what_it_says(self):
        self.assertEqual(self.run_page(steps=["press:show"])[-1]["requests"], [{"do": "show", "on": True}])
        self.assertEqual(self.run_page(state={"show": True}, steps=["press:show"])[-1]["requests"], [{"do": "show", "on": False}])

    def test_every_row_that_opens_and_is_on_has_its_button_and_no_other(self):
        snap = self.run_page(state=self.RUNNING)[0]
        self.assertEqual(snap["stops"], {"countdown": ["Stop", "Stop Tea"], "sleep": ["Stop", "Stop the sleep timer"], "breathe": ["Stop", "Stop breathing"]})
        self.assertEqual(self.run_page()[0]["stops"], {})

    def test_one_tap_stops_what_runs(self):
        steps = ["tab:more", "press:show", "press:busy", "press:sound", "stop:countdown", "press:focus-stop", "stop:sleep", "stop:breathe"]
        snaps = self.run_page(state=self.RUNNING, steps=steps)
        self.assertEqual(snaps[-1]["requests"], [
            {"do": "show", "on": False}, {"do": "busy", "action": "toggle"}, {"do": "soundalerts", "on": False}, {"do": "countdown", "action": "stop", "id": 7},
            {"do": "focus", "action": "stop"}, {"do": "sleep", "minutes": 0}, {"do": "breathe", "action": "stop"}])
        self.assertEqual(snaps[-1]["open"], [])                    # (stopping opens nothing)

    def test_the_focus_goes_to_the_button_that_took_the_pressed_ones_place(self):
        running = "state:" + json.dumps({"focus": {"phase": "work", "label": "Focus", "text": "", "last": ""}})
        stopped = "state:" + json.dumps({"focus": {"phase": "", "label": "", "text": "", "last": "25 min of work"}})
        snaps = self.run_page(steps=["hold:focus-start", running, "poll", "hold:focus-stop", stopped, "poll"])
        self.assertEqual(snaps[3]["focused"], ["focus-stop"])
        self.assertEqual(snaps[-1]["focused"], ["focus-start", "focus-stop"])
        self.assertEqual(snaps[-1]["lines"]["focus"], "25 min of work")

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
        for pid in ("countdown", "sleep", "breathe"):
            self.assertRegex(more(), rf'</details>\n    <button class="chip part-stop" id="stop-{pid}" type="button" aria-label="[^"]+" hidden>')
        self.assertRegex(STYLE, r"\.chip \{[^}]*min-height: 44px")
        self.assertIn(".part-stop[hidden] { display: none; }", STYLE)


if __name__ == "__main__":
    unittest.main()
