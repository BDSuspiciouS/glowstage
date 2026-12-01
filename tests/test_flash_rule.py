"""The photosensitive-safety guard: no look flashes more than three times a second, with "Soften flashes"
off. Every look in EFFECTS is rendered for ~25 s of simulated time at 30 fps on one bulb and on a strip of
30, at slow, middle and top speed, with and without 2 to 5 of the person's own colors (a mixed light and
dark pick), with the nastiest input each look can be given: music with a beat every 0.25 s (what the beat
finder allows), a screen that flips black and white five times a second, typing at 8 keys a second, and
the real game state classes fed every kind of event as fast as they come. The looks that start from the run's seed
(rain, stars, fields) are tried with a dozen seeds as well.

A "flash" is a rise of 0.5 or more in the light's brightness (the mean over its LEDs of their brightest channel, of
the colors as sent, 0..1) within 0.1 s; at most three of them may start in any one second. Also: the Thunderstorm
works out a frame as fast after days as at the start."""

import random
import time
import unittest
from unittest import mock

import numpy as np

from glowstage import audio, effects, elite, games, lol, racing, rocket_league, warthunder
from glowstage.effects import EFFECTS, RiseGate
from glowstage.state import LightState
from tests.parallel import pmap

FPS = 30
SECONDS = 25
RISE = 0.5          # of the whole range, within 0.1 s
LIMIT = 3           # flashes in any one second
WHITE, BLACK = np.array([255.0, 255.0, 255.0]), np.zeros(3)
# 2 to 5 own colors, light and dark mixed (the dark ones get lifted for LEDs, as show.led_color does)
OWN = {
    2: ["#ffffff", "#000000"],
    3: ["#ffffff", "#000022", "#ffcc00"],
    5: ["#ffffff", "#000033", "#ffee00", "#110000", "#00ffff"],
}
SKIP = {"music_show"}       # drawn from a show frame the engine works out (show.py has its own safety tests)
GAME_KEY = {"game_cs2": "game", "game_lol": "lol", "game_dota": "dota", "game_rl": "rl",
            "game_racing": "racing", "game_elite": "elite", "game_wt": "wt"}


def brightness(colors) -> tuple[float, ...]:
    """How bright the light is, two ways (each the mean over its LEDs, 0..1): by the brightest channel, so a
    dim purple strobe counts as much as a white one, and by Rec. 709 luma, which sees a lifted dark pick
    against a white one more truly; then the mean of each of red, green and blue (for a blink that changes
    the color and not the brightness, like the bomb's red on a blue room)."""
    a = np.array(colors, float).reshape(-1, 3)
    return (float(a.max(axis=1).mean() / 255.0), float((a @ (0.2126, 0.7152, 0.0722)).mean() / 255.0),
            *(float(x) for x in a.mean(axis=0) / 255.0))


def flash_starts(series, fps: int = FPS) -> list[float]:
    """When each flash starts (seconds): the first frame of a rise of RISE within 0.1 s."""
    back = max(1, round(0.1 * fps))
    starts, before = [], False
    for i in range(len(series)):
        now = series[i] - min(series[max(0, i - back):i + 1]) >= RISE
        if now and not before:
            starts.append(i / fps)
        before = now
    return starts


def worst_second(starts: list[float]) -> int:
    return max((sum(1 for s in starts if a <= s < a + 1.0) for a in starts), default=0)


# ---- what the looks are given ---------------------------------------------------------------------

class FakeShot:
    """A screen that flips between black and white five times a second."""

    def __init__(self, t: float):
        self.white = int(t * 10) % 2 == 0

    def colors(self, start, end, n):
        return np.tile(WHITE if self.white else BLACK, (n, 1))


def music(t: float) -> dict:
    """What the analysis gives with a beat every 0.25 s (240 BPM, as often as it allows)."""
    beats = [0.1 + 0.25 * k for k in range(int(max(0.0, t - 0.1) / 0.25) + 1) if 0.1 + 0.25 * k <= t]
    ages = [t - b for b in beats[-6:]]
    since = ages[-1] if ages else 99.0
    punch = float(np.exp(-since / 0.1))
    a = audio.quiet()
    a.update({"silent": False, "level": 0.4 + 0.6 * punch, "bass": 0.2 + 0.8 * punch, "mid": 0.3 + 0.5 * punch,
              "treble": 0.3, "bands": [min(1.0, 0.2 + 0.8 * punch)] * audio.BANDS, "beats_ago": ages,
              "since_beat": since, "beat_count": len(beats), "bpm": 240.0, "bpm_conf": 0.9,
              "rms": 0.2, "bass_raw": 0.3, "high_raw": 0.2, "hit_ago": since, "hat_ago": since})
    return a


def typing(t: float) -> list:
    """Eight key presses a second, kept for a second (what keys.recent gives)."""
    first = int(t * 8)
    return [(t - k / 8, 0.5 + 0.02 * ((k * 37) % 5 - 2), 0.4) for k in range(first, max(-1, first - 9), -1) if k / 8 <= t]    # (in the middle of the board: a bulb's own spot)


class Game:
    """A real game state class, held in a match and given every kind of event as soon as it lets one in."""

    def __init__(self, look: str, bomb_only: bool = False):
        self.look, self.bomb_only = look, bomb_only
        self.state = {"game_cs2": games.CS2State, "game_lol": lol.LolState, "game_dota": games.DotaState,
                      "game_rl": rocket_league.RocketLeagueState, "game_racing": racing.RacingState,
                      "game_elite": elite.EliteState, "game_wt": warthunder.WtState}[look]()
        self.kills = 0

    def snapshot(self, now: float) -> dict:
        s, look = self.state, self.look
        tick = int(now * 10)
        if look == "game_cs2" and self.bomb_only:      # the bomb planted at the start of the run and left to tick
            s.feed({"provider": {"steamid": "1"}, "map": {"name": "de_dust2"}, "round": {"phase": "live", "bomb": "planted"},
                    "player": {"steamid": "1", "activity": "playing", "team": "CT", "state": {"health": 100}}}, now)
        elif look == "game_cs2":
            self.kills += 1
            second = int(now)
            s.feed({"provider": {"steamid": "1"}, "map": {"name": "de_dust2"}, "round": {
                        "phase": ("freezetime", "live", "over", "live")[second % 4],
                        "bomb": ("planted", "exploded", "planted", "defused")[(second // 2) % 4] if second > 0 else None,
                        "win_team": "CT"},
                    "player": {"steamid": "1", "activity": "playing", "team": "CT", "state": {
                        "health": 20 + 60 * (tick % 2), "round_kills": self.kills, "round_killhs": self.kills // 2,
                        "flashed": 255 * (second % 2), "smoked": 0, "burning": 255 * ((second // 2) % 2)}}}, now)
        elif look == "game_lol":
            s.last = s.answered = now
            s.playing, s.team, s.dead = True, "ORDER", (int(now) % 7 == 0)
            s.pending += [(k, now, "fire") for k in lol.FLASHES]
        elif look == "game_dota":
            s.last, s.playing, s.team = now, True, "radiant"
            s.state = "DOTA_GAMERULES_STATE_GAME_IN_PROGRESS"
            s.pending += [(k, now) for k in games.DOTA_FLASHES]
            if tick % 20 == 0:
                s.events["death"] = now
            s.alive = (int(now) % 7 != 0)
        elif look == "game_rl":
            s.last, s.playing, s.team, s.me = now, True, 0, {"Name": "me"}
            for k in rocket_league.FLASHES:
                s._queue(k, now)
            s.demolished = int(now) % 3 == 0
            if tick % 15 == 0:
                s.events["goal_against"] = now
        elif look == "game_racing":
            s.last, s.source, s.game, s.race_on = now, "forza", "Forza", True
            s.rpm, s.gear, s.speed, s.limiter = 0.5 + 0.5 * np.sin(now * 20), 1 + tick % 6, 200.0, True
            s.pending += [(k, now) for k in racing.FLASHES]
            if tick % 20 == 0:
                s.events["lights_out"] = now
        elif look == "game_elite":
            s.running = s.seen = True
            s.flags = elite.MAIN_SHIP | elite.SHIELDS | elite.HARDPOINTS | elite.HOT | elite.DANGER
            for k in elite.FLASHES:
                s._queue(k, now)
            if tick % 20 == 0:
                s.events["died"] = now
        else:
            s.answered = s.ran = now
            s.in_vehicle, s.kind, s.level = True, "air", 0.5 + 0.5 * np.sin(now * 20)
            s.pending += [(k, now) for k in warthunder.FLASHES]
        return s.snapshot(now)


def context(look: str, t: float, rig) -> dict:
    ctx = {"fps": 60}
    if look.startswith("music_") or look == "screen_sound":
        ctx["audio"] = rig.beats.apply(music(t), t)
    if look in ("screen", "screen_sound"):
        ctx["screen"] = FakeShot(t)
        ctx["audio"] = ctx.get("audio") or {}
    if look in ("typing", "key_heat"):
        ctx["keys"] = typing(t)
    if look == "pc_load":
        ctx["load"] = (float(int(t * 2) % 2), 0.5)      # the load is read twice a second
    if look == "weather":
        ctx["weather"] = {"kind": "storm", "day": True, "temp": 15}
    if look in GAME_KEY:
        ctx[GAME_KEY[look]] = rig.game.snapshot(t)
    return ctx


class Rig:
    def __init__(self, look: str, bomb_only: bool = False):
        self.beats = audio.BeatFilter()     # (the engine filters the beats once a frame, for every look: audio.BeatFilter)
        self.game = Game(look, bomb_only) if look in GAME_KEY else None


def brightness_series(look: str, n: int, speed: int, own: int | None, seconds: int = SECONDS, start: float = 100.0,
                      bomb_only: bool = False) -> list[list[float]]:
    """The light's brightness every frame, both ways (see brightness())."""
    st = LightState().patched({"mode": "effect", "effect": look, "speed": speed, "my_colors": OWN[own] if own else []})
    rig, mem, out = Rig(look, bomb_only), {}, []
    for i in range(seconds * FPS):
        t = start + i / FPS
        out.append(brightness(EFFECTS[look].render(t, n, st, mem, context(look, t, rig))))
    return [list(x) for x in zip(*out)]


def worst(look: str, n: int, speed: int, own: int | None, channels: bool = False, **extra) -> int:
    """The most flashes in one second, by either measure of brightness (and with channels, by each color)."""
    series = brightness_series(look, n, speed, own, **extra)
    return max(worst_second(flash_starts(x)) for x in (series if channels else series[:2]))


def configs(look: str):
    """The grid, thinned to what the look reacts to: speed and own colors only where it takes them."""
    effect = EFFECTS[look]
    speeds = (1, 50, 100) if "speed" in effect.uses else (50,)
    owns = (None, 2, 3, 5) if "palette" in effect.uses else (None,)
    for n in (1, 30):
        for speed in speeds:
            for own in owns:
                if own in (2, 3) and speed != 100:
                    continue            # (the shorter picks of colors only at the top speed: it is the fastest)
                if own and n == 30 and speed == 50:
                    continue
                yield n, speed, own


def _worst_with_the_seed(job) -> int:
    """worst() for one job, worked out in a helper process (see tests.parallel): the job names the run's seed."""
    seed, look, n, speed, own = job
    effects.NIGHT_SEED = seed
    return worst(look, n, speed, own)


def uses_the_seed(look: str) -> bool:
    """A look whose rain, stars or fields start where the run's seed puts them (effects.NIGHT_SEED, new every
    start): it can be calm with one seed and not with another."""
    st, mem, rig = LightState().patched({"mode": "effect", "effect": look, "speed": 50}), {}, Rig(look)
    for i in range(3):
        EFFECTS[look].render(100 + i / FPS, 30, st, mem, context(look, 100 + i / FPS, rig))
    return "seed" in mem


class FlashRule(unittest.TestCase):
    def setUp(self):
        self.seed = mock.patch.object(effects, "NIGHT_SEED", 4242)      # (the same every run: a failure shows again)
        self.seed.start()
        self.addCleanup(self.seed.stop)

    def test_no_look_flashes_more_than_three_times_a_second(self):
        bad = []
        jobs = [(look, n, speed, own) for look in EFFECTS if look not in SKIP for n, speed, own in configs(look)]
        for (look, n, speed, own), w in zip(jobs, pmap(_worst_with_the_seed, [(4242, *job) for job in jobs])):
            if w > LIMIT:
                bad.append(f"{look} n={n} speed={speed} own={own}: {w} flashes in one second")
        self.assertEqual(bad, [], "\n" + "\n".join(bad))

    def test_nor_with_another_seed(self):
        # (the looks that start from the run's seed, at their fastest, on a bulb, with the five colors and without)
        bad = []
        looks = [look for look in EFFECTS if look not in SKIP and uses_the_seed(look)]
        self.assertGreaterEqual(len(looks), 10)
        # (the first three made Plasma flash four times a second with five colors, before it kept to 2.5 steps)
        jobs = [(seed, look, 1, 100, own)
                for seed in [9743488, 10879977, 8296122] + random.Random(3).sample(range(1 << 24), 9)
                for look in looks for own in ((None, 5) if "palette" in EFFECTS[look].uses else (None,))]
        for (seed, look, _, _, own), w in zip(jobs, pmap(_worst_with_the_seed, jobs)):
            if w > LIMIT:
                bad.append(f"{look} seed={seed} own={own}: {w} flashes in one second")
        self.assertEqual(bad, [], "\n" + "\n".join(bad))

    def test_the_bomb_in_counter_strike_blinks_calmly_however_long_it_ticks(self):
        for n in (1, 30):
            self.assertLessEqual(worst("game_cs2", n, 50, None, seconds=55, start=0.0, bomb_only=True, channels=True), LIMIT, n)

    def test_the_game_looks_are_really_in_a_game(self):
        """(The harness feeds each game state so that its look draws the match, not the idle picture.)"""
        for look in GAME_KEY:
            rig = Rig(look)
            for i in range(60):
                snap = rig.game.snapshot(100.0 + i / FPS)
            self.assertTrue(snap.get("inMatch") or snap.get("inRace") or snap.get("active") or snap.get("inGame"), look)

    def test_the_detector_sees_a_strobe(self):
        strobe = [float(int(i / 3) % 2) for i in range(FPS * 3)]    # five a second
        self.assertGreaterEqual(worst_second(flash_starts(strobe)), 4)
        calm = [0.5 + 0.5 * np.sin(i / FPS * 2 * np.pi) for i in range(FPS * 3)]    # a slow swell, once a second
        self.assertEqual(worst_second(flash_starts(calm)), 0)


class Pieces(unittest.TestCase):
    """The parts the looks keep the rule with."""

    def test_the_beat_filter_drops_a_beat_closer_than_the_gap_and_counts_the_rest(self):
        f, counts = audio.BeatFilter(), []
        for i in range(200):                         # 5 s at 40 fps, a beat every 0.25 s
            t = i / 40
            a = f.apply(music(t), t)
            counts.append(a["beat_count"])
            ages = a["beats_ago"]       # (oldest first: each age is smaller than the one before by at least the gap)
            self.assertTrue(all(x - y >= audio.FLASH_GAP - 1e-6 for x, y in zip(ages, ages[1:])))
        self.assertLessEqual(counts[-1], 5 / audio.FLASH_GAP + 1)
        self.assertGreaterEqual(counts[-1], 8)
        a = f.apply(music(5.0), 5.0)
        self.assertEqual(a["since_beat"], a["beats_ago"][-1])
        quiet = audio.quiet()
        self.assertIs(audio.BeatFilter().apply(quiet, 1.0), quiet)       # no beat yet: nothing to filter

    def test_a_strobing_screen_is_held_back_but_a_film_cut_shows_at_once(self):
        look, st, mem, shown = EFFECTS["screen"], LightState().patched({"mode": "effect", "effect": "screen"}), {}, []
        for i in range(FPS * 6):                      # black for 2 s, a cut to white, 2 s, a cut back, then 2 s of black
            t = i / FPS
            white = 2.0 <= t < 4.0

            class Shot:
                def colors(self, start, end, n):
                    return np.tile(WHITE if white else BLACK, (n, 1))
            shown.append((t, look.render(t, 4, st, mem, {"screen": Shot()})[0][0]))
        cut = next(t for t, v in shown if v > 128)
        self.assertLess(cut - 2.0, 0.15)             # (the cut shows within a tenth of a second)

    def test_the_gate_lets_small_rises_and_falls_through(self):
        gate = RiseGate()
        for level, t in ((0.0, 0.0), (0.3, 0.1), (0.6, 0.15), (0.2, 0.2), (0.9, 0.25), (0.1, 0.3), (0.9, 0.35), (0.0, 0.4), (0.9, 0.7)):
            out = gate.apply(np.array([[level * 255.0] * 3]), t)[0][0] / 255
            if t == 0.35:
                self.assertAlmostEqual(out, 0.1, 2)  # a second big rise 0.1 s after the first is held back
            if t in (0.4, 0.3, 0.2):
                self.assertAlmostEqual(out, level, 2)   # a fall is free
            if t == 0.7:
                self.assertAlmostEqual(out, 0.9, 2)     # and once the gap has passed the rise gets through

    def test_a_storm_never_has_two_strikes_closer_than_four_seconds_even_when_the_speed_changes(self):
        look, mem, starts = EFFECTS["storm"], {}, []
        for i in range(FPS * 600):
            t = i / FPS
            st = LightState().patched({"mode": "effect", "effect": "storm", "speed": 1 + (int(t / 7) * 37) % 100})
            look.render(t, 1, st, mem, {})
            for s in mem["strikes"]:
                if s["at"] not in starts:
                    starts.append(s["at"])
        starts.sort()
        self.assertGreater(len(starts), 30)
        self.assertGreaterEqual(min(b - a for a, b in zip(starts, starts[1:])), 4.0 - 1e-9)

    def test_the_bomb_never_blinks_three_times_a_second(self):
        # (the harness above checks it by the light's own colors; here the blink count over a long plant)
        look, st, ons = EFFECTS["game_cs2"], LightState(), []
        for i in range(FPS * 60):
            t = i / FPS
            g = {"inMatch": True, "me": True, "team": "CT", "health": 100, "phase": "live", "bomb": t, "ago": {}}
            red = look.render(t, 1, st, {}, {"game": g})[0][0] > 120
            ons.append(red)
        starts = [i / FPS for i in range(1, len(ons)) if ons[i] and not ons[i - 1]]
        self.assertLess(len(starts) / 60, 3.0)
        self.assertLessEqual(worst_second(starts), 3)

    def test_a_star_twinkles_at_most_2_9_times_a_second(self):
        look = EFFECTS["twinkle"]
        for n in (1, 5, 30):
            st = LightState().patched({"mode": "effect", "effect": "twinkle", "speed": 100})
            mem = {}
            look.render(0.0, n, st, mem, {})
            from glowstage.effects import rate
            for k, _ in mem["stars"]:
                self.assertLessEqual(min(rate(100) * k, look.MAX_RATE), 2.9)

    def test_own_colors_never_make_more_than_two_and_a_half_steps_a_second(self):
        from glowstage.effects import STEPS_PER_SECOND, _own_pace
        for count in (2, 3, 4, 5):
            for steps in (count, 2 * (count - 1)):
                self.assertLessEqual(_own_pace(1.5, steps) * steps, STEPS_PER_SECOND + 1e-9)
        self.assertEqual(_own_pace(0.15, 5), 0.15)       # (a slow look is left as it was)

    def test_typing_on_a_bulb_ignores_a_press_inside_the_gap(self):
        look, st, mem = EFFECTS["typing"], LightState().patched({"mode": "effect", "effect": "typing"}), {}
        counted = 0
        for i in range(FPS * 4):
            t = i / FPS
            counted = len(look._presses(t, 1, mem, typing(t)))
        self.assertLessEqual(counted, 3)
        self.assertEqual(len(look._presses(1.0, 30, {}, typing(1.0))), len(typing(1.0)))     # a strip keeps them all

    def test_counter_strike_kills_make_a_pop_at_most_three_times_a_second(self):
        state = games.CS2State()
        pops = []
        for i in range(60):                           # a kill every 0.1 s for 6 s
            before = dict(state.events)
            state.feed({"provider": {"steamid": "1"}, "map": {"name": "m"}, "round": {"phase": "live"}, "player": {
                "steamid": "1", "activity": "playing", "team": "CT", "state": {"health": 100, "round_kills": i + 1}}}, i / 10)
            if state.events != before:
                pops.append(i / 10)
        self.assertLessEqual(worst_second(pops), 3)
        self.assertGreaterEqual(len(pops), 10)


class StormStaysFast(unittest.TestCase):
    def test_a_storm_after_a_month_draws_as_fast_as_at_the_start(self):
        st = LightState().patched({"mode": "effect", "effect": "storm", "speed": 50})
        for look, ctx in (("storm", {}), ("weather", {"weather": {"kind": "storm", "day": True, "temp": 15}})):
            mem = {}
            EFFECTS[look].render(10.0, 30, st, mem, ctx)
            worst = 0.0
            for t in (2.6e6, 2.6e6 + 1 / 30, 2.6e6 + 2 / 30, 2.6e6 + 20.0, 9.9e6):
                begun = time.perf_counter()
                EFFECTS[look].render(t, 30, st, mem, ctx)
                worst = max(worst, time.perf_counter() - begun)
            self.assertLess(worst, 0.02, f"{look}: {worst * 1000:.1f} ms")


if __name__ == "__main__":
    unittest.main()
