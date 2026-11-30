import tempfile
import time
import unittest
from pathlib import Path

from glowstage import games, warthunder
from glowstage.automations import RULES, Automations
from glowstage.config import Config
from glowstage.effects import EFFECTS, GAME_EFFECTS
from glowstage.warthunder import WtPoller, WtState, classify
from tests.test_app_looks import FakeManager


# ---- what the game says (shaped like the real answers of port 8111, trimmed) -------------------------

def aircraft(throttle=60, fuel=2000.0, full=3000.0, **more):
    return {"valid": True, "aileron, %": 0, "flaps, %": 0, "gear, %": 0, "H, m": 3000, "IAS, km/h": 480,
            "Mfuel, kg": fuel, "Mfuel0, kg": full, "throttle 1, %": throttle, "RPM 1": 2400, **more}


HANGAR_STATE = {"valid": False}
HANGAR_INDICATORS = {"valid": False}


def tank(rpm=1200.0, kind="tankModels/germ_pzkpfw_35t"):
    return {"valid": True, "army": "tank", "type": kind, "stabilizer": 1.0, "gear": 3.0, "speed": 20.0, "rpm": rpm,
            "crew_total": 4.0, "crew_current": 4.0}


def plane_indicators():
    return {"valid": True, "army": "air", "type": "f4u-4", "speed": 400.0}


def line(i, msg, t=100):
    return {"id": i, "msg": msg, "sender": "", "enemy": False, "mode": "", "time": t}


def log(*lines):
    return {"events": [], "damage": list(lines)}


def watching(name="Batikan", **kw):
    """A state that has looked at the (so far empty) battle log once, so what follows is news."""
    s = WtState()
    s.set_name(name)
    s.feed_state(aircraft(**kw), None, 1.0)
    s.feed_messages(log(), 1.0)
    return s


def render(snap, n=10, fps=100, t=0.0, mem=None, span=(0.0, 1.0, "front")):
    return EFFECTS["game_wt"].render(t, n, None, {} if mem is None else mem, {"wt": snap, "fps": fps, "span": span})


def bright(c):
    return sum(c)


# ---- the battle log ---------------------------------------------------------------------------------

class Lines(unittest.TestCase):
    def test_your_kill_is_a_line_that_starts_with_your_name(self):
        for msg in ("Batikan (F4U-4) shot down Foe (Bf 109 F)", "Batikan (T-34) destroyed Foe (Pz.IV H)",
                    "Batikan (F4U-4) shot down Foe (Bf 109 F)."):
            self.assertEqual(classify(msg, "Batikan"), "kill", msg)

    def test_a_squadron_tag_in_front_does_not_matter(self):
        for msg in ("=TAG= Batikan (F4U-4) shot down Foe (Bf 109 F)", "[Wied] Batikan (F4U-4) shot down Foe (Bf 109 F)",
                    "^Fund^ Batikan (F4U-4) shot down =FOE= Foe (Bf 109 F)", "*WDN* Batikan (F4U-4) destroyed Foe (Pz.IV H)"):
            self.assertEqual(classify(msg, "Batikan"), "kill", msg)
        self.assertEqual(classify("=TAG= Batikan (F4U-4) shot down Foe (Bf 109 F)", "=TAG= Batikan"), "kill")   # (typed with the tag too)

    def test_a_cross_play_mark_in_front_of_the_name_does_not_matter(self):
        self.assertEqual(classify("⋇Batikan (F4U-4) shot down Foe (Bf 109 F)", "Batikan"), "kill")
        self.assertEqual(classify("Foe (Bf 109 F) shot down =TAG= ⋇Batikan (▄P-63C)", "Batikan"), "death")

    def test_the_name_is_matched_without_caring_for_capitals(self):
        self.assertEqual(classify("batikan (F4U-4) shot down Foe (Bf 109 F)", "BATIKAN"), "kill")

    def test_being_shot_down_or_destroyed_is_a_death(self):
        self.assertEqual(classify("Foe (Bf 109 F) shot down Batikan (F4U-4)", "Batikan"), "death")
        self.assertEqual(classify("=FOE= Foe (Pz.IV H) destroyed =TAG= Batikan (T-34)", "Batikan"), "death")

    def test_a_crash_is_a_death_only_when_it_is_yours(self):
        self.assertEqual(classify("Batikan (F4U-4) has crashed.", "Batikan"), "death")
        self.assertEqual(classify("=TAG= Batikan (F4U-4) has crashed.", "Batikan"), "death")
        self.assertIsNone(classify("Cassidy (Yak-141) has crashed.", "Batikan"))

    def test_other_peoples_lines_and_other_verbs_are_nothing(self):
        for msg in ("Mate (P-51) shot down Foe (Bf 109 F)", "Batikan (F4U-4) set afire Foe (Bf 109 F)",
                    "Batikan (F4U-4) severely damaged Foe (Bf 109 F)", "Batikan (F4U-4) critically damaged Foe (Bf 109 F)",
                    "Foe (Bf 109 F) set afire Batikan (F4U-4)", "Batikan has disconnected from the game.",
                    "Batikantd! kd?NET_PLAYER_DISCONNECT_FROM_GAME", 'Batikan (F4U-4) has achieved "Double strike!"', ""):
            self.assertIsNone(classify(msg, "Batikan"), msg)

    def test_a_longer_name_is_not_yours(self):
        self.assertIsNone(classify("Batikan2 (F4U-4) shot down Foe (Bf 109 F)", "Batikan"))
        self.assertIsNone(classify("Foe (Bf 109 F) shot down xBatikan (F4U-4)", "Batikan"))

    def test_an_ai_target_has_no_name(self):
        self.assertIsNone(classify("Batikan (I-185) destroyed [ai] Bf 110 G-4", "Batikan"))      # (no name to count: not a kill)
        self.assertIsNone(classify("FieldShovel (I-185) destroyed [ai] Batikan", "Batikan"))   # (the target has no vehicle: not a player)

    def test_a_vehicle_with_brackets_in_its_name(self):
        self.assertEqual(classify("=CISA= Batikan (ITP (M-1)) shot down =FIDEI= Foe (Bf 110 G-4)", "Batikan"), "kill")
        self.assertEqual(classify("Foe (Bf 110 G-4) shot down =CISA= Batikan (ITP (M-1))", "Batikan"), "death")

    def test_without_your_name_nothing_counts(self):
        self.assertIsNone(classify("Batikan (F4U-4) shot down Foe (Bf 109 F)", ""))
        self.assertIsNone(classify("Batikan (F4U-4) has crashed.", "  "))
        self.assertIsNone(classify(None, "Batikan"))


# ---- the state --------------------------------------------------------------------------------------

class Aircraft(unittest.TestCase):
    def test_the_throttle_is_the_bar(self):
        for thr, level in ((0, 0.0), (60, 0.6), (100, 1.0)):
            s = WtState()
            s.feed_state(aircraft(throttle=thr), None, 1.0)
            snap = s.snapshot(1.0)
            self.assertEqual((snap["inVehicle"], snap["kind"], snap["wep"]), (True, "air", False))
            self.assertAlmostEqual(snap["level"], level)

    def test_over_a_hundred_percent_is_wep(self):
        s = WtState()
        s.feed_state(aircraft(throttle=110), None, 1.0)
        snap = s.snapshot(1.0)
        self.assertEqual((snap["level"], snap["wep"]), (1.0, True))

    def test_the_highest_engine_counts(self):
        s = WtState()
        s.feed_state(aircraft(throttle=40, **{"throttle 2, %": 90}), None, 1.0)
        self.assertAlmostEqual(s.snapshot(1.0)["level"], 0.9)

    def test_low_fuel_is_under_fifteen_percent_of_a_full_tank(self):
        for fuel, low in ((460.0, False), (449.0, True), (0.0, True)):
            s = WtState()
            s.feed_state(aircraft(fuel=fuel, full=3000.0), None, 1.0)
            self.assertEqual(s.snapshot(1.0)["lowFuel"], low, fuel)

    def test_no_full_tank_known_is_no_low_fuel(self):
        s = WtState()
        s.feed_state({"valid": True, "throttle 1, %": 50}, None, 1.0)
        self.assertFalse(s.snapshot(1.0)["lowFuel"])

    def test_garbage_does_not_break_it(self):
        s = WtState()
        s.feed_state({"valid": True, "throttle 1, %": "x", "Mfuel, kg": None, "Mfuel0, kg": float("nan")}, [], 1.0)
        snap = s.snapshot(1.0)
        self.assertEqual((snap["level"], snap["lowFuel"], snap["inVehicle"]), (0.0, False, True))


class Tanks(unittest.TestCase):
    def test_the_engine_revs_are_the_bar(self):
        s = WtState()
        s.feed_state(HANGAR_STATE, tank(rpm=600.0), 1.0)
        self.assertEqual(s.snapshot(1.0)["level"], 0.0)
        s.feed_state(HANGAR_STATE, tank(rpm=1200.0), 2.0)
        snap = s.snapshot(2.0)
        self.assertEqual((snap["inVehicle"], snap["kind"], snap["wep"], snap["lowFuel"]), (True, "tank", False, False))
        self.assertAlmostEqual(snap["level"], 0.5)

    def test_the_top_is_learned_per_tank(self):
        s = WtState()
        s.feed_state(None, tank(rpm=3000.0, kind="a"), 1.0)
        self.assertEqual(s.snapshot(1.0)["level"], 1.0)
        s.feed_state(None, tank(rpm=1800.0, kind="a"), 2.0)
        self.assertAlmostEqual(s.snapshot(2.0)["level"], 0.5)        # (of 600..3000)
        s.feed_state(None, tank(rpm=1800.0, kind="b"), 3.0)
        self.assertEqual(s.snapshot(3.0)["level"], 1.0)              # another tank: its own top (here the floor, 1800)

    def test_a_plane_seen_only_through_the_indicators_is_an_aircraft_with_no_bar(self):
        s = WtState()
        s.feed_state(None, plane_indicators(), 1.0)
        snap = s.snapshot(1.0)
        self.assertEqual((snap["inVehicle"], snap["kind"], snap["level"]), (True, "air", 0.0))


class Hangar(unittest.TestCase):
    def test_not_valid_is_not_in_a_vehicle_but_the_game_is_there(self):
        s = WtState()
        s.feed_state(HANGAR_STATE, HANGAR_INDICATORS, 1.0)
        snap = s.snapshot(1.0)
        self.assertEqual((snap["inGame"], snap["receiving"], snap["inVehicle"], snap["kind"]), (True, True, False, ""))

    def test_no_answer_at_all_is_not_in_the_game_after_a_moment(self):
        s = WtState()
        s.feed_state(aircraft(), None, 1.0)
        s.feed_state(None, None, 2.0)
        self.assertTrue(s.snapshot(2.0)["inVehicle"])                # a hiccup: still there
        snap = s.snapshot(1.0 + warthunder.ALIVE + 0.1)
        self.assertEqual((snap["inGame"], snap["inVehicle"], snap["level"]), (False, False, 0.0))

    def test_a_running_game_that_does_not_answer_yet_counts_as_open(self):
        s = WtState()
        s.set_running(True, 1.0)
        self.assertTrue(s.snapshot(2.0)["inGame"])
        self.assertFalse(s.snapshot(2.0)["receiving"])
        self.assertFalse(s.snapshot(1.0 + warthunder.RUN_GRACE + 0.5)["inGame"])


class Moments(unittest.TestCase):
    def test_your_kill_flashes(self):
        s = watching()
        s.feed_messages(log(line(1, "Batikan (F4U-4) shot down Foe (Bf 109 F)")), 2.0)
        snap = s.snapshot(2.1)
        self.assertAlmostEqual(snap["ago"]["my_kill"], 0.1)
        self.assertNotIn("death", snap["ago"])
        self.assertFalse(snap["dead"])

    def test_somebody_elses_kill_does_not(self):
        s = watching()
        s.feed_messages(log(line(1, "Mate (P-51) shot down Foe (Bf 109 F)"), line(2, "Foe (Bf 109 F) set afire Mate (P-51)")), 2.0)
        self.assertEqual(s.snapshot(2.1)["ago"], {})

    def test_a_line_is_seen_once(self):
        s = watching()
        s.feed_messages(log(line(1, "Batikan (F4U-4) shot down Foe (Bf 109 F)")), 2.0)
        s.feed_messages(log(line(1, "Batikan (F4U-4) shot down Foe (Bf 109 F)")), 4.0)      # (the log is asked in full every time)
        self.assertAlmostEqual(s.snapshot(4.1)["ago"]["my_kill"], 2.1)
        s.feed_messages(log(line(1, "Batikan (F4U-4) shot down Foe (Bf 109 F)"), line(2, "Batikan (F4U-4) destroyed Foe2 (Bf 109 F)")), 6.0)
        self.assertAlmostEqual(s.snapshot(6.1)["ago"]["my_kill"], 0.1)

    def test_what_was_in_the_log_when_we_first_looked_is_history(self):
        s = WtState()
        s.set_name("Batikan")
        s.feed_state(aircraft(), None, 1.0)
        s.feed_messages(log(line(1, "Batikan (F4U-4) shot down Foe (Bf 109 F)"), line(2, "Foe (Bf 109 F) shot down Batikan (F4U-4)")), 1.0)
        snap = s.snapshot(1.1)
        self.assertEqual(snap["ago"], {})
        self.assertFalse(snap["dead"])

    def test_being_shot_down_flashes_and_you_stay_lost_until_the_next_vehicle(self):
        s = watching()
        s.feed_messages(log(line(1, "Foe (Bf 109 F) shot down =TAG= Batikan (F4U-4)")), 2.0)
        snap = s.snapshot(2.1)
        self.assertTrue(snap["dead"])
        self.assertAlmostEqual(snap["ago"]["death"], 0.1)
        s.feed_state(aircraft(), None, 2.2)                  # (the state still says valid for a moment)
        self.assertTrue(s.snapshot(2.2)["dead"])
        s.feed_state(HANGAR_STATE, HANGAR_INDICATORS, 3.0)   # the hangar: out of the vehicle
        self.assertTrue(s.snapshot(3.0)["dead"])
        s.feed_state(aircraft(), None, 20.0)                 # the next vehicle
        self.assertFalse(s.snapshot(20.0)["dead"])

    def test_already_in_the_hangar_when_the_line_comes_the_next_vehicle_ends_it_too(self):
        s = watching()
        s.feed_state(HANGAR_STATE, HANGAR_INDICATORS, 2.0)
        s.feed_messages(log(line(1, "Batikan (F4U-4) has crashed.")), 2.5)
        self.assertTrue(s.snapshot(2.6)["dead"])
        s.feed_state(tank(), None, 5.0)
        self.assertTrue(s.snapshot(5.0)["dead"] is False)

    def test_a_vehicle_that_never_leaves_is_not_lost_for_ever(self):
        s = watching()
        s.feed_messages(log(line(1, "Batikan (F4U-4) has crashed.")), 2.0)
        s.feed_state(aircraft(), None, 2.5)
        self.assertTrue(s.snapshot(2.5)["dead"])
        s.feed_state(aircraft(), None, 2.0 + warthunder.DEAD_MAX + 1)
        self.assertFalse(s.snapshot(2.0 + warthunder.DEAD_MAX + 1)["dead"])

    def test_without_your_name_there_is_no_flash_at_all(self):
        s = watching(name="")
        s.feed_messages(log(line(1, "Batikan (F4U-4) shot down Foe (Bf 109 F)"), line(2, "Foe (Bf 109 F) shot down Batikan (F4U-4)")), 2.0)
        snap = s.snapshot(2.1)
        self.assertEqual(snap["ago"], {})
        self.assertFalse(snap["dead"])
        self.assertFalse(snap["named"])

    def test_a_new_battle_starts_the_log_again(self):
        s = watching()
        s.feed_messages(log(line(1, "Mate (P) shot down Foe (B)"), line(2, "Mate (P) shot down Foe (B)"), line(3, "Mate (P) shot down Foe (B)")), 2.0)
        s.feed_messages(log(line(1, "Batikan (F4U-4) shot down Foe (Bf 109 F)")), 31.0)    # the numbers started again: a new battle, its first look is history
        self.assertEqual(s.snapshot(31.1)["ago"], {})
        s.feed_messages(log(line(1, "Batikan (F4U-4) shot down Foe (Bf 109 F)"), line(2, "Batikan (F4U-4) destroyed Foe (Bf 109 F)")), 32.0)
        self.assertAlmostEqual(s.snapshot(32.1)["ago"]["my_kill"], 0.1)

    def test_a_death_comes_before_a_kill_in_the_same_second(self):
        s = watching()
        s.feed_messages(log(line(1, "Batikan (T) destroyed Foe (T)"), line(2, "Foe2 (T) destroyed Batikan (T)")), 2.0)
        self.assertEqual(set(s.snapshot(2.0)["ago"]), {"death"})

    def test_never_more_than_three_flashes_in_a_second(self):
        s = watching()
        starts = []
        n = 0
        t = 2.0
        for step in range(400):
            n += 1
            s.feed_messages(log(*[line(i, "Batikan (T) destroyed Foe (T)") for i in range(1, n + 1)]), t)
            at = s.events.get("my_kill")
            if at is not None and (not starts or starts[-1] != at):
                starts.append(at)
            t += 0.05
        self.assertGreater(len(starts), 5)
        for i in range(len(starts)):
            self.assertLessEqual(len([x for x in starts if starts[i] <= x < starts[i] + 1.0]), 3)
        for a, b in zip(starts, starts[1:]):
            self.assertGreaterEqual(b - a, 0.34 - 1e-9)

    def test_a_flash_that_waited_too_long_is_dropped(self):
        s = watching()
        s.feed_messages(log(line(1, "Foe (T) destroyed Batikan (T)")), 2.0)
        s.feed_messages(log(line(1, "Foe (T) destroyed Batikan (T)"), line(2, "Batikan (T) destroyed Foe (T)")), 2.1)
        self.assertNotIn("my_kill", s.snapshot(2.2)["ago"])            # (waiting for its turn)
        self.assertNotIn("my_kill", s.snapshot(2.1 + warthunder.STALE + 1)["ago"])


# ---- the light --------------------------------------------------------------------------------------

def snap(**kw):
    base = {"inGame": True, "receiving": True, "inVehicle": True, "kind": "air", "level": 0.5, "wep": False,
            "fuel": 1.0, "lowFuel": False, "dead": False, "named": True, "ago": {}}
    return {**base, **kw}


class Light(unittest.TestCase):
    def test_the_bar_fills_from_left_to_right(self):
        low, high = render(snap(level=0.3)), render(snap(level=0.9))
        self.assertGreater(bright(low[0]), bright(low[-1]) * 3)
        self.assertGreater(bright(high[-2]), bright(low[-2]) * 3)
        self.assertGreater(bright(high[-2]), bright(high[-1]) * 3)       # (a 90% bar leaves the last light dim)

    def test_olive_when_low_and_red_near_the_top(self):
        r, g, b = render(snap(level=1.0), n=20)[0]
        self.assertTrue(g > r * 0.9 and b < r * 0.6, (r, g, b))     # olive: green about as strong as red, almost no blue
        r, g, b = render(snap(level=1.0), n=20)[-1]
        self.assertTrue(r > 200 and g < 80 and b < 60, (r, g, b))     # red at the edge

    def test_with_colour_blind_friendly_signals_the_bar_is_blue_low_and_orange_at_the_top(self):
        px = EFFECTS["game_wt"].render(0.0, 20, None, {}, {"wt": snap(level=1.0), "fps": 100, "span": (0.0, 1.0, "front"), "blind": True})
        r, g, b = px[0]
        self.assertTrue(b > g > r, (r, g, b))                         # blue where it was olive
        r, g, b = px[-1]
        self.assertTrue(r > 200 and r > 2 * g and b < 20, (r, g, b))  # orange where it was red
        self.assertNotEqual(px, render(snap(level=1.0), n=20))

    def test_wep_makes_the_top_white_hot(self):
        plain, wep = render(snap(level=1.0), n=20)[-1], render(snap(level=1.0, wep=True), n=20)[-1]
        self.assertTrue(wep[1] > 150 and wep[2] > 120, wep)
        self.assertLess(plain[1], 80)

    def test_low_fuel_blinks_amber_slowly(self):
        plain = render(snap(level=0.0, fuel=0.1), n=1, t=0.0)[0]
        seen = [render(snap(level=0.0, lowFuel=True), n=1, t=t / 10)[0] for t in range(0, 40)]
        self.assertGreater(max(c[0] for c in seen), plain[0] + 40)
        self.assertGreater(max(c[0] for c in seen) - min(c[0] for c in seen), 40)     # it breathes
        swing = max(abs(a[0] - b[0]) for a, b in zip(seen, seen[1:]))
        self.assertLess(swing, 60)                                                  # ... slowly, a tenth of a second at a time

    def test_a_kill_flashes_gold_and_fades(self):
        calm = render(snap(level=0.3), n=1)[0]
        flash = render(snap(level=0.3, ago={"my_kill": 0.0}), n=1)[0]
        self.assertTrue(flash[0] > 200 and flash[1] > 140 and flash[2] < 80, flash)
        self.assertGreater(flash[1], calm[1])
        later = render(snap(level=0.3, ago={"my_kill": 0.3}), n=1)[0]
        self.assertLess(later[1], flash[1])
        self.assertEqual(render(snap(level=0.3, ago={"my_kill": 0.5}), n=1)[0], calm)

    def test_being_lost_is_a_red_flash_fading_to_dark_and_staying_dark(self):
        start = render(snap(dead=True, ago={"death": 0.0}), n=1)[0]
        self.assertTrue(start[0] > 200 and start[1] < 60 and start[2] < 60, start)
        mid = render(snap(dead=True, ago={"death": 0.6}), n=1)[0]
        self.assertLess(mid[0], start[0])
        for ago in (2.0, 20.0):
            out = render(snap(dead=True, inVehicle=False, ago={"death": ago}), n=5)
            self.assertTrue(all(sum(c) < 40 for c in out), out)

    def test_the_base_comes_back_in_the_next_vehicle(self):
        out = render(snap(dead=False, level=0.7, ago={"death": 30.0}), n=10)
        self.assertGreater(sum(sum(c) for c in out), 400)

    def test_the_hangar_and_a_silent_game_are_a_slow_calm_olive_glow(self):
        for s in (snap(inVehicle=False, kind="", level=0.0), {}, snap(inGame=False, receiving=False, inVehicle=False, kind="")):
            out = render(s, n=6)
            self.assertEqual(len(out), 6)
            for r, g, b in out:
                self.assertTrue(g >= r * 0.8 and b < r, (r, g, b))      # olive
                self.assertTrue(30 < r + g + b < 260, (r, g, b))        # calm
            a, b = render(s, n=1, t=0.0)[0], render(s, n=1, t=0.1)[0]
            self.assertLess(abs(a[1] - b[1]), 5)                        # (it moves slowly)

    def test_one_light_gets_the_level_as_one_color(self):
        low, high = render(snap(level=0.1), n=1)[0], render(snap(level=1.0), n=1)[0]
        self.assertGreater(sum(high), sum(low))
        self.assertGreater(high[0], low[0])

    def test_a_slow_light_holds_the_flash_and_shows_one_calm_color(self):
        a = render(snap(level=0.4, ago={"my_kill": 0.2}), n=3, fps=10)
        self.assertTrue(all(c == a[0] for c in a))
        self.assertTrue(a[0][0] > 200 and a[0][1] > 140 and a[0][2] < 80, a[0])

    def test_the_stage_position_is_used(self):
        left = render(snap(level=0.5), n=6, span=(0.0, 0.5, "front"))
        right = render(snap(level=0.5), n=6, span=(0.5, 1.0, "front"))
        self.assertGreater(sum(sum(c) for c in left), sum(sum(c) for c in right) * 2)       # the left half is lit, the right half is not

    def test_the_effect_is_known_and_there_is_always_one_color_per_light(self):
        self.assertEqual(EFFECTS["game_wt"].group, "game")
        self.assertEqual(EFFECTS["game_wt"].name, "War Thunder")
        self.assertIn("game_wt", GAME_EFFECTS)
        for n in (1, 2, 17):
            self.assertEqual(len(render(snap(), n=n)), n)
            self.assertEqual(len(EFFECTS["game_wt"].render(0.0, n, None, {}, {})), n)


# ---- the questions to the game ----------------------------------------------------------------------

class Fake:
    """A game that answers from a table of paths, and writes down what it was asked."""

    def __init__(self, **pages):
        self.pages, self.asked = pages, []

    def __call__(self, path):
        self.asked.append(path)
        value = self.pages.get(path.split("?")[0])
        if isinstance(value, Exception):
            raise value
        if value is None:
            raise ConnectionRefusedError("refused")
        return value


def poller(fake, running=True, **kw):
    p = WtPoller(fetch=fake, running=lambda: running, **kw)
    p.state.set_name("Batikan")
    return p


class Asking(unittest.TestCase):
    def test_an_aircraft_is_asked_for_its_state_and_the_log_but_not_the_indicators(self):
        fake = Fake(**{"/state": aircraft(throttle=80), "/hudmsg": log()})
        p = poller(fake)
        self.assertTrue(p.poll_once(1.0))
        self.assertEqual(fake.asked, ["/state", "/hudmsg?lastEvt=-1&lastDmg=-1"])
        self.assertAlmostEqual(p.snapshot(1.0)["level"], 0.8)

    def test_a_tank_or_the_hangar_is_asked_for_the_indicators_too(self):
        fake = Fake(**{"/state": HANGAR_STATE, "/indicators": tank(rpm=1500.0), "/hudmsg": log()})
        p = poller(fake)
        p.poll_once(1.0)
        self.assertEqual(fake.asked[:2], ["/state", "/indicators"])
        self.assertEqual(p.snapshot(1.0)["kind"], "tank")

    def test_the_log_is_asked_once_a_second_the_state_five_times(self):
        fake = Fake(**{"/state": aircraft(), "/hudmsg": log()})
        p = poller(fake)
        for i in range(10):
            p.poll_once(1.0 + i * 0.2)
        self.assertEqual(sum(1 for a in fake.asked if a.startswith("/state")), 10)
        self.assertEqual(sum(1 for a in fake.asked if a.startswith("/hudmsg")), 2)

    def test_a_kill_in_the_log_reaches_the_light(self):
        fake = Fake(**{"/state": aircraft(), "/hudmsg": log()})
        p = poller(fake)
        p.poll_once(1.0)
        fake.pages["/hudmsg"] = log(line(1, "=TAG= Batikan (F4U-4) shot down Foe (Bf 109 F)"))
        p.poll_once(2.5)
        self.assertIn("my_kill", p.snapshot(2.6)["ago"])

    def test_nothing_is_asked_while_the_game_does_not_run(self):
        fake = Fake(**{"/state": aircraft()})
        p = poller(fake, running=False)
        self.assertFalse(p.poll_once(1.0))
        self.assertEqual(fake.asked, [])
        self.assertFalse(p.in_game(1.0))

    def test_a_game_that_runs_but_does_not_answer_is_open_and_the_silence_is_logged_once(self):
        fake = Fake()
        p = poller(fake)
        with self.assertLogs("glowstage.warthunder", level="INFO") as logs:
            for i in range(20):
                self.assertFalse(p.poll_once(1.0 + i * 0.2))
        self.assertEqual(len([r for r in logs.records if "isn't answering" in r.getMessage()]), 1)
        self.assertTrue(p.in_game(5.0))
        snap = p.snapshot(5.0)
        self.assertEqual((snap["inGame"], snap["receiving"], snap["inVehicle"]), (True, False, False))

    def test_when_it_answers_again_a_new_silence_is_logged_again(self):
        fake = Fake()
        p = poller(fake)
        with self.assertLogs("glowstage.warthunder", level="INFO") as logs:
            p.poll_once(1.0)
            fake.pages.update({"/state": aircraft(), "/hudmsg": log()})
            p.poll_once(1.2)
            del fake.pages["/state"], fake.pages["/hudmsg"]
            p.poll_once(1.4)
            p.poll_once(1.6)
        self.assertEqual(len([r for r in logs.records if "isn't answering" in r.getMessage()]), 2)

    def test_garbage_and_errors_are_nothing_not_a_crash(self):
        for page in ("not json", [], 5, ValueError("half an answer"), TimeoutError("slow")):
            fake = Fake(**{"/state": page, "/indicators": page, "/hudmsg": page})
            p = poller(fake)
            p.poll_once(1.0)
            self.assertFalse(p.snapshot(1.0)["inVehicle"])

    def test_the_process_is_looked_for_every_few_seconds_not_every_ask(self):
        looks = []
        fake = Fake(**{"/state": aircraft(), "/hudmsg": log()})
        p = WtPoller(fetch=fake, running=lambda: looks.append(1) or True)
        for i in range(10):
            p.poll_once(1.0 + i * 0.2)
        self.assertEqual(len(looks), 1)
        p.poll_once(1.0 + warthunder.CHECK_EVERY + 0.1)
        self.assertEqual(len(looks), 2)

    def test_when_the_list_of_processes_fails_it_just_asks(self):
        def broken():
            raise OSError("no list")
        fake = Fake(**{"/state": aircraft(), "/hudmsg": log()})
        p = WtPoller(fetch=fake, running=broken)
        self.assertTrue(p.poll_once(1.0))

    def test_the_window_is_told_when_the_game_opens_and_closes(self):
        told = []
        fake = Fake(**{"/state": aircraft(), "/hudmsg": log()})
        ran = [False]
        p = WtPoller(on_change=lambda: told.append(1), fetch=fake, running=lambda: ran[0])
        p.poll_once(1.0)
        self.assertEqual(told, [])
        ran[0] = True
        p.poll_once(1.0 + warthunder.CHECK_EVERY)
        self.assertEqual(len(told), 1)
        ran[0] = False
        p.poll_once(100.0)
        self.assertEqual(len(told), 2)

    def test_it_asks_on_the_port_it_is_given_and_only_on_this_pc(self):
        urls = []
        p = WtPoller(running=lambda: True)
        real = warthunder.fetch_live
        try:
            warthunder.fetch_live = lambda port, path, timeout=0.6: urls.append((port, path)) or {"valid": False}
            p.port = 9222
            p.poll_once(1.0)
        finally:
            warthunder.fetch_live = real
        self.assertEqual(urls[0], (9222, "/state"))
        import inspect
        self.assertIn("http://127.0.0.1:", inspect.getsource(warthunder.fetch_live))

    def test_the_thread_asks_and_stops(self):
        calls = []
        p = WtPoller(fetch=lambda path: calls.append(path) or HANGAR_STATE, running=lambda: True)
        p.start()
        deadline = time.monotonic() + 3
        while not calls and time.monotonic() < deadline:
            time.sleep(0.02)
        p.stop()
        self.assertTrue(calls)
        time.sleep(0.4)
        n = len(calls)
        time.sleep(0.5)
        self.assertEqual(len(calls), n)

    def test_the_real_process_list_works_without_opening_anything(self):
        self.assertFalse(warthunder.process_running("no-such-game-here.exe"))


# ---- the switch -------------------------------------------------------------------------------------

class TheSwitch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._find, self._find_dota = games.find_cs2, games.find_dota2
        games.find_cs2 = games.find_dota2 = lambda: None
        self._find_rl, games.find_rocket_league = games.find_rocket_league, lambda: None
        self.calls = []
        self.g = games.Games(Config(Path(self.tmp.name) / "config.json"), lambda: None)
        self.g.wt.fetch = lambda path: self.calls.append(path) or (aircraft(throttle=70) if path == "/state" else log())
        self.g.wt.running = lambda: True

    def tearDown(self):
        self.g.stop()
        games.find_cs2, games.find_dota2, games.find_rocket_league = self._find, self._find_dota, self._find_rl
        self.tmp.cleanup()

    def test_the_defaults_are_off_8111_and_no_name(self):
        self.assertEqual(Config(Path(self.tmp.name) / "other.json").data["games"]["wt"], {"on": False, "port": 8111, "name": ""})

    def test_an_old_config_without_the_setting_gets_the_defaults(self):
        path = Path(self.tmp.name) / "old.json"
        path.write_text('{"games": {"cs2": true}}', encoding="utf-8")
        self.assertEqual(Config(path).data["games"]["wt"]["port"], 8111)

    def test_off_until_switched_on(self):
        self.g.start()
        time.sleep(0.2)
        self.assertEqual(self.calls, [])
        d = self.g.describe()["wt"]
        self.assertFalse(d["on"] or d["receiving"] or d["inGame"] or d["inVehicle"])
        self.assertFalse(self.g.wt_active(time.monotonic()))

    def test_on_asks_and_describes_the_game(self):
        self.g.set_wt(True, 8111, "Batikan")
        deadline = time.monotonic() + 3
        while not self.g.describe()["wt"]["inVehicle"] and time.monotonic() < deadline:
            time.sleep(0.02)
        d = self.g.describe()["wt"]
        self.assertEqual((d["on"], d["receiving"], d["inGame"], d["inVehicle"], d["kind"], d["port"], d["name"]),
                         (True, True, True, True, "air", 8111, "Batikan"))
        self.assertTrue(self.g.wt_active(time.monotonic()))
        self.g.set_wt(False)
        self.assertFalse(self.g.wt_active(time.monotonic()))
        self.assertFalse(self.g.describe()["wt"]["on"])
        self.assertEqual(self.g.wt_name(), "Batikan")                # (the name stays when it is off)
        time.sleep(0.4)
        n = len(self.calls)
        time.sleep(0.5)
        self.assertEqual(len(self.calls), n)

    def test_the_port_and_the_name_are_checked_and_kept(self):
        self.g.set_wt(False, 9000, "  =TAG= Me  ")
        self.assertEqual((self.g.wt_port(), self.g.wt_name(), self.g.wt.port), (9000, "=TAG= Me", 9000))
        for bad in (80, 70000, "abc"):
            with self.assertRaises(ValueError):
                self.g.set_wt(False, bad, "x")
        with self.assertRaises(ValueError):
            self.g.set_wt(False, 9000, "x" * 41)
        self.assertEqual((self.g.wt_port(), self.g.wt_name()), (9000, "=TAG= Me"))
        self.g.set_wt(False)
        self.assertEqual((self.g.wt_port(), self.g.wt_name()), (9000, "=TAG= Me"))
        self.g.set_wt(False, "", None)
        self.assertEqual(self.g.wt_port(), 9000)

    def test_the_describe_has_the_game_next_to_the_others(self):
        d = self.g.describe()
        self.assertEqual(set(d), {"cs2", "lol", "dota", "rl", "racing", "elite", "wt"})
        self.assertEqual(set(d["wt"]), {"on", "port", "name", "receiving", "inGame", "inVehicle", "kind"})

    def test_the_effect_gets_its_snapshot_from_the_game(self):
        self.g.set_wt(True, 8111, "")
        deadline = time.monotonic() + 3
        while not self.g.wt.snapshot(time.monotonic())["inVehicle"] and time.monotonic() < deadline:
            time.sleep(0.02)
        out = render(self.g.wt.snapshot(time.monotonic()), n=10)
        self.assertGreater(bright(out[0]), bright(out[-1]))


# ---- the automatic look -----------------------------------------------------------------------------

class Manager(FakeManager):
    def __init__(self):
        super().__init__()
        self.games.settings["wt"] = {"on": True, "port": 8111, "name": ""}

    def game_lights(self, effect="game_cs2", save=True):
        self.look = {"lamp": {"on": True, "mode": "effect", "effect": effect}}


class Automatic(unittest.TestCase):
    def setUp(self):
        self.m = Manager()
        self.a = Automations(self.m)
        self.t = 0

    def run_for(self, seconds, wt=False, racing=False, cs2=False, kind=None):
        for _ in range(seconds):
            self.a.step(self.t, self.a.rules(), kind, 0.0, cs2, frozenset(), False, False, False, False, racing=racing, wt=wt)
            self.t += 1

    def effect(self):
        return self.m.look["lamp"].get("effect") or self.m.look["lamp"].get("color")

    def test_the_rule_comes_after_the_other_games_and_only_with_the_switch_on(self):
        self.assertEqual(self.a.rules()["wt"], "game:wt")
        self.assertLess(RULES.index("racing"), RULES.index("wt"))
        self.assertLess(RULES.index("wt"), RULES.index("game"))
        self.m.games.settings["wt"]["on"] = False
        self.assertEqual(self.a.rules()["wt"], "")

    def test_the_game_opening_changes_the_lights_and_closing_it_puts_them_back(self):
        self.run_for(1, wt=True)
        self.assertEqual(self.effect(), "#ffffff")                # not yet: it has to last a second
        self.run_for(2, wt=True)
        self.assertEqual(self.effect(), "game_wt")
        self.assertEqual(self.a.active, "wt")
        self.run_for(4)
        self.assertEqual(self.effect(), "game_wt")                # a short gap: still playing along
        self.run_for(4)
        self.assertEqual(self.effect(), "#ffffff")
        self.assertIsNone(self.a.active)

    def test_nothing_happens_with_the_switch_off(self):
        self.m.games.settings["wt"]["on"] = False
        self.run_for(10, wt=True)
        self.assertEqual(self.effect(), "#ffffff")
        self.assertIsNone(self.a.active)

    def test_other_games_go_first_and_war_thunder_goes_before_a_full_screen_game(self):
        self.m.config.data["settings"]["auto_game"] = "preset:Gaming"
        self.run_for(10, wt=True, kind="game")
        self.assertEqual(self.a.active, "wt")
        self.m.games.settings["racing"] = {"on": True}
        self.run_for(10, wt=True, racing=True, kind="game")
        self.assertEqual(self.a.active, "racing")


class Wiring(unittest.TestCase):
    def test_the_tray_knows_it(self):
        from glowstage import tray
        self.assertIn("wt", tray.AUTO_LINES)

    def test_the_setup_check_says_what_is_missing_without_a_name(self):
        from types import SimpleNamespace
        from glowstage import setup_check
        info = {"wt": {"on": True, "port": 8111, "name": "", "receiving": False, "inGame": False, "inVehicle": False, "kind": ""}}
        g = SimpleNamespace(settings={"wt": {"on": True}}, describe=lambda: info, racing_on=lambda: False)
        app = SimpleNamespace(manager=SimpleNamespace(games=g, obs=SimpleNamespace(describe=lambda: {"on": False})))
        rows = setup_check.check_games(app, None)
        self.assertEqual([r.id for r in rows], ["game_wt"])
        self.assertIn("in-game name", rows[0].tip)
        info["wt"].update(name="Me", inGame=True, inVehicle=True)
        row = setup_check.check_games(app, None)[0]
        self.assertEqual((row.tip, row.text), ("", "In a vehicle right now."))


if __name__ == "__main__":
    unittest.main()
