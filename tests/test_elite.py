import inspect
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from glowstage import elite, games
from glowstage.automations import RULES, Automations
from glowstage.config import Config
from glowstage.effects import EFFECTS, GAME_EFFECTS
from glowstage.elite import (CHARGING, COOLDOWN, DANGER, DOCKED, FIGHTER, FLASHES, FSD_JUMP, HARDPOINTS, HOT, INTERDICTED, LANDED,
                             LENGTH, LOW_FUEL, MAIN_SHIP, NIGHT_VISION, SHIELDS, SILENT, SRV, SUPERCRUISE, EliteReader, EliteState,
                             parse_status)
from tests.test_app_looks import FakeManager

# ---- what the game writes (shaped like the manual describes it, trimmed) ----------------------------

FLYING = MAIN_SHIP | SHIELDS | 1 << 8                      # in the main ship, shields up, lights on


def status(flags=FLYING, **kw):
    body = {"timestamp": "2026-11-29T20:00:00Z", "event": "Status", "Flags": flags, "Flags2": 0, "Pips": [4, 4, 4],
            "FireGroup": 0, "GuiFocus": 0, "Fuel": {"FuelMain": 16.0, "FuelReservoir": 0.63}, "Cargo": 0.0,
            "LegalState": "Clean", "Balance": 1000}
    body.update(kw)
    return body


def line(event, **kw):
    return json.dumps({"timestamp": "2026-11-29T20:00:01Z", "event": event, **kw})


def fed(flags=FLYING, now=1.0):
    s = EliteState()
    s.running = True
    s.feed_status(status(flags), now)
    return s


# ---- Status.json ------------------------------------------------------------------------------

class TheStatusFile(unittest.TestCase):
    def test_a_status_is_read(self):
        d = parse_status(json.dumps(status(FLYING | HARDPOINTS)))
        self.assertEqual(d["Flags"], FLYING | HARDPOINTS)
        self.assertEqual(d["Fuel"]["FuelMain"], 16.0)

    def test_bytes_and_a_byte_order_mark_are_fine(self):
        self.assertIsNotNone(parse_status("﻿" + json.dumps(status())))
        self.assertIsNotNone(parse_status(json.dumps(status()).encode("utf-8")))

    def test_half_a_file_is_skipped(self):
        text = json.dumps(status())
        for cut in (0, 1, 20, len(text) - 1):
            self.assertIsNone(parse_status(text[:cut]), cut)

    def test_something_else_is_skipped(self):
        for text in ("[]", "null", "42", '{"Flags": "5"}', '{"Flags": true}', '{"event": "Status"}', "\x00\x00"):
            self.assertIsNone(parse_status(text), text)

    def test_the_flags_become_a_state(self):
        s = fed(FLYING | HARDPOINTS | SILENT | NIGHT_VISION | HOT | LOW_FUEL | DANGER)
        snap = s.snapshot(1.0)
        for key in ("hardpoints", "silent", "night", "hot", "lowFuel", "danger"):
            self.assertTrue(snap[key], key)
        self.assertFalse(snap["docked"] or snap["supercruise"] or snap["charging"] or snap["interdicted"])
        self.assertEqual(snap["where"], "in flight")

    def test_docked_landed_and_supercruise(self):
        self.assertTrue(fed(MAIN_SHIP | DOCKED).snapshot(1.0)["docked"])
        self.assertTrue(fed(MAIN_SHIP | LANDED).snapshot(1.0)["docked"])
        cruise = fed(MAIN_SHIP | SHIELDS | SUPERCRUISE).snapshot(1.0)
        self.assertTrue(cruise["supercruise"])
        self.assertEqual(cruise["where"], "in supercruise")
        self.assertEqual(fed(MAIN_SHIP | DOCKED).snapshot(1.0)["where"], "docked")

    def test_the_other_vehicles(self):
        self.assertEqual(fed(FIGHTER | SHIELDS).snapshot(1.0)["where"], "in a fighter")
        self.assertEqual(fed(SRV).snapshot(1.0)["where"], "in the SRV")
        self.assertEqual(fed(0).snapshot(1.0)["where"], "")

    def test_the_drive_charging_and_cooldown(self):
        s = fed(FLYING)
        s.feed_status(status(FLYING | CHARGING), 5.0)
        snap = s.snapshot(6.0)
        self.assertTrue(snap["charging"])
        self.assertAlmostEqual(snap["ago"]["charge"], 1.0)
        s.feed_status(status(FLYING | COOLDOWN), 7.0)
        snap = s.snapshot(7.0)
        self.assertFalse(snap["charging"])
        self.assertNotIn("charge", snap["ago"])

    def test_an_interdiction_is_danger_too(self):
        snap = fed(FLYING | INTERDICTED).snapshot(1.0)
        self.assertTrue(snap["danger"] and snap["interdicted"])

    def test_unknown_bits_and_a_strange_flags2_do_no_harm(self):
        s = fed(FLYING | (1 << 31) | (1 << 29))
        s.feed_status(status(FLYING, Flags2="x"), 2.0)
        s.feed_status({"Flags": FLYING, "Fuel": "empty", "GuiFocus": None}, 3.0)
        self.assertTrue(s.snapshot(3.0)["seen"])


# ---- the journal ------------------------------------------------------------------------------

class TheJournal(unittest.TestCase):
    def setUp(self):
        self.s = fed()

    def ev(self, name, now, **kw):
        self.assertTrue(self.s.feed_line(line(name, **kw), now))

    def started(self, kind="flash_kill"):
        return self.s.snapshot(100.0)["ago"].get(kind)

    def test_lines_that_are_not_events_are_skipped(self):
        for text in ("", "{", "[1]", '{"event": 5}', '{"timestamp": "x"}', None):
            self.assertFalse(self.s.feed_line(text, 1.0), text)

    def test_unknown_events_are_fine(self):
        self.ev("Music", 2.0, MusicTrack="Exploration")
        self.ev("FSSDiscoveryScan", 2.1, Progress=0.5)

    def test_a_hyperspace_jump(self):
        self.s.feed_status(status(FLYING | CHARGING), 1.0)
        self.ev("StartJump", 5.0, JumpType="Hyperspace", StarSystem="Sol", StarClass="G")
        snap = self.s.snapshot(5.0)
        self.assertEqual(snap["jump"], "hyperspace")
        self.assertFalse(snap["charging"])
        self.assertEqual(snap["ago"]["flash_jump"], 0.0)       # one white flash
        self.assertEqual(snap["where"], "jumping")
        self.ev("FSDJump", 21.0, StarSystem="Sol", JumpDist=8.2)
        snap = self.s.snapshot(21.5)
        self.assertEqual(snap["jump"], "")
        self.assertAlmostEqual(snap["ago"]["arrive"], 0.5)

    def test_a_jump_into_supercruise_has_no_flash_and_no_streaks(self):
        self.ev("StartJump", 5.0, JumpType="Supercruise")
        snap = self.s.snapshot(5.0)
        self.assertEqual(snap["jump"], "supercruise")
        self.assertNotIn("flash_jump", snap["ago"])
        self.ev("SupercruiseEntry", 9.0, StarSystem="Sol")
        snap = self.s.snapshot(9.0)
        self.assertEqual(snap["jump"], "")
        self.assertTrue(snap["supercruise"])
        self.assertNotIn("arrive", snap["ago"])
        self.ev("SupercruiseExit", 30.0, StarSystem="Sol")
        self.assertFalse(self.s.snapshot(30.0)["supercruise"])

    def test_a_jump_that_never_ends_ends_anyway(self):
        self.ev("StartJump", 5.0, JumpType="Hyperspace")
        self.assertEqual(self.s.snapshot(5.0 + elite.JUMP_MAX - 1)["jump"], "hyperspace")
        self.assertEqual(self.s.snapshot(5.0 + elite.JUMP_MAX + 1)["jump"], "")

    def test_docking_and_undocking(self):
        self.ev("Docked", 2.0, StationName="Jameson Memorial")
        self.assertTrue(self.s.snapshot(2.0)["docked"])
        self.ev("Undocked", 9.0, StationName="Jameson Memorial")
        self.assertFalse(self.s.snapshot(9.0)["docked"])

    def test_shields_going_down_flash_once_and_the_base_turns_red_until_they_are_back(self):
        self.ev("ShieldState", 2.0, ShieldsUp=False)
        snap = self.s.snapshot(2.0)
        self.assertTrue(snap["shieldsDown"])
        self.assertEqual(snap["ago"]["flash_shields"], 0.0)
        self.s.feed_status(status(MAIN_SHIP), 2.2)                  # (the status says the same a moment later)
        self.assertAlmostEqual(self.s.snapshot(2.2)["ago"]["flash_shields"], 0.2)
        self.ev("ShieldState", 9.0, ShieldsUp=True)
        self.assertFalse(self.s.snapshot(9.0)["shieldsDown"])

    def test_shields_going_down_in_the_status_alone_flash(self):
        self.s.feed_status(status(MAIN_SHIP), 3.0)
        snap = self.s.snapshot(3.0)
        self.assertTrue(snap["shieldsDown"])
        self.assertEqual(snap["ago"]["flash_shields"], 0.0)

    def test_no_shields_while_docked_or_after_undocking_is_no_flash(self):
        d = fed(MAIN_SHIP | DOCKED)
        self.assertFalse(d.snapshot(1.0)["shieldsDown"])
        d.feed_status(status(MAIN_SHIP), 5.0)                      # undocked, shields not up yet: unknown, not news
        self.assertNotIn("flash_shields", d.snapshot(5.0)["ago"])
        self.assertFalse(fed(0).snapshot(1.0)["shieldsDown"])      # (the menu: no ship at all)

    def test_hull_damage_pops_but_only_your_own(self):
        self.ev("HullDamage", 2.0, Health=0.7, PlayerPilot=False, Fighter=True)
        self.assertNotIn("flash_hull", self.s.snapshot(2.0)["ago"])
        self.ev("HullDamage", 3.0, Health=0.6, PlayerPilot=True)
        snap = self.s.snapshot(3.0)
        self.assertEqual(snap["ago"]["flash_hull"], 0.0)
        self.assertAlmostEqual(snap["hull"], 0.6)

    def test_kills_flash_gold(self):
        for i, name in enumerate(("Bounty", "FactionKillBond", "PVPKill")):
            s = fed()
            s.feed_line(line(name, Reward=1000, Victim="x"), 2.0)
            self.assertEqual(s.snapshot(2.0)["ago"]["flash_kill"], 0.0, name)

    def test_danger_after_an_attack_and_an_interdiction(self):
        self.ev("UnderAttack", 2.0, Target="You")
        self.assertTrue(self.s.snapshot(3.0)["danger"])
        self.assertFalse(self.s.snapshot(2.0 + elite.DANGER_ATTACK + 1)["danger"])
        self.ev("Interdicted", 50.0, Submitted=False, Interdictor="Pirate")
        self.assertTrue(self.s.snapshot(60.0)["danger"])
        self.assertFalse(self.s.snapshot(50.0 + elite.DANGER_INTERDICT + 1)["danger"])

    def test_dying_and_coming_back(self):
        self.ev("HullDamage", 2.0, Health=0.1, PlayerPilot=True)
        self.ev("Died", 3.0, KillerName="Pirate")
        snap = self.s.snapshot(3.5)
        self.assertTrue(snap["dead"])
        self.assertEqual(snap["where"], "destroyed")
        self.assertFalse(snap["shieldsDown"])
        self.ev("Bounty", 4.0, Reward=5)                           # (nothing flashes while you are dead)
        self.assertNotIn("flash_kill", self.s.snapshot(4.0)["ago"])
        self.ev("Resurrect", 30.0, Option="rebuy", Cost=1000)
        snap = self.s.snapshot(31.0)
        self.assertFalse(snap["dead"])
        self.assertAlmostEqual(snap["ago"]["resurrect"], 1.0)
        self.assertAlmostEqual(snap["ago"]["died"], 28.0)

    def test_a_loaded_game_is_alive(self):
        self.ev("Died", 3.0)
        self.ev("LoadGame", 20.0, Ship="Python")
        self.assertFalse(self.s.snapshot(20.0)["dead"])

    def test_a_new_session_forgets_the_old_one(self):
        self.ev("Died", 3.0)
        self.s.reset()
        snap = self.s.snapshot(4.0)
        self.assertFalse(snap["dead"] or snap["seen"])
        self.assertEqual(snap["ago"], {})


# ---- never more than three flashes in a second ------------------------------------------------

class TheFlashRate(unittest.TestCase):
    def burst(self, seconds, step):
        """Every kind of flash asked for over and over; when each flash started."""
        s = fed()
        starts: dict[str, float] = {}
        order = []
        t, i = 1.0, 0
        names = ["HullDamage", "Bounty", "ShieldState", "StartJump", "FactionKillBond", "PVPKill"]
        while t < 1.0 + seconds:
            name = names[i % len(names)]
            if name == "ShieldState":
                s.feed_line(line(name, ShieldsUp=bool(i % 2)), t)
            elif name == "StartJump":
                s.feed_line(line(name, JumpType="Hyperspace"), t)
            else:
                s.feed_line(line(name, Health=0.5, PlayerPilot=True), t)
            s.snapshot(t)
            for k, v in s.events.items():
                if k.startswith("flash_") and starts.get(k) != v:
                    starts[k] = v
                    order.append(v)
            t += step
            i += 1
        return sorted(order)

    def test_never_more_than_three_in_any_second(self):
        for step in (0.01, 0.05, 0.1, 0.3):
            starts = self.burst(20.0, step)
            self.assertGreater(len(starts), 10, step)
            for a in starts:
                self.assertLessEqual(len([b for b in starts if a <= b < a + 1.0]), 3, (step, a))

    def test_every_flash_is_known_and_has_a_length(self):
        self.assertEqual(set(FLASHES), set(LENGTH))
        self.assertEqual(FLASHES[0], "shields")

    def test_stale_flashes_are_dropped(self):
        s = fed()
        s.feed_line(line("Bounty"), 2.0)
        s.feed_line(line("HullDamage", Health=0.5, PlayerPilot=True), 2.01)    # waits for the kill's turn
        s.snapshot(2.0 + elite.STALE + 5)
        self.assertNotIn("flash_hull", s.events)

    def test_the_same_flash_waiting_is_one_flash(self):
        s = fed()
        for i in range(20):
            s.feed_line(line("HullDamage", Health=0.5, PlayerPilot=True), 2.0 + i * 0.01)
        self.assertEqual(len([p for p in s.pending if p[0] == "hull"]), 1)     # (the first started at once, the rest were one)
        s.feed_line(line("Bounty"), 2.3)
        self.assertEqual(len(s.pending), 2)


# ---- the files, followed ----------------------------------------------------------------------

class Following(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "Frontier Developments" / "Elite Dangerous"
        self.dir.mkdir(parents=True)
        self.up: float | None = None
        self.changed = []
        self.t = 100.0
        self.r = EliteReader(on_change=lambda: self.changed.append(1), folder=self.dir, find=lambda: self.up, clock=lambda: self.t)

    def tearDown(self):
        self.tmp.cleanup()

    def look(self, advance=0.3):
        self.t += advance
        self.r.step(self.t)

    def write_status(self, flags=FLYING, text=None, mtime=None):
        p = self.dir / "Status.json"
        p.write_text(json.dumps(status(flags)) if text is None else text, encoding="utf-8")
        if mtime is not None:
            os.utime(p, (mtime, mtime))
        return p

    def journal(self, name="Journal.2026-11-29T200000.01.log", lines=(), mtime=None, mode="a"):
        p = self.dir / name
        with open(p, mode, encoding="utf-8", newline="") as f:
            for ln in lines:
                f.write(ln + "\r\n")
        if mtime is not None:
            os.utime(p, (mtime, mtime))
        return p

    def snap(self):
        return self.r.snapshot(self.t)

    def test_nothing_is_read_while_the_game_is_not_running(self):
        self.write_status(FLYING | HARDPOINTS)
        for _ in range(5):
            self.look(1.0)
        self.assertFalse(self.r.running)
        self.assertFalse(self.snap()["seen"] or self.snap()["active"])
        self.assertEqual(self.changed, [])

    def test_the_game_starts_and_its_status_is_read(self):
        self.up = 0.0
        self.write_status(FLYING | HARDPOINTS)
        self.look()
        self.assertTrue(self.r.running)
        self.assertEqual(self.changed, [1])
        snap = self.snap()
        self.assertTrue(snap["active"] and snap["hardpoints"] and snap["seen"])

    def test_the_status_is_read_again_when_it_changes_and_not_otherwise(self):
        self.up = 0.0
        p = self.write_status(FLYING, mtime=1000)
        self.look()
        reads = []
        real = Path.read_bytes
        with mock.patch.object(Path, "read_bytes", lambda s: reads.append(s.name) or real(s)):
            for _ in range(5):
                self.look()
            self.assertEqual(reads, [])                         # unchanged: no read at all
            self.write_status(FLYING | SUPERCRUISE, mtime=1001)
            self.look()
        self.assertEqual(reads, ["Status.json"])
        self.assertTrue(self.snap()["supercruise"])
        self.assertTrue(p.exists())

    def test_a_half_written_status_is_skipped_until_the_next_change(self):
        self.up = 0.0
        self.write_status(FLYING, mtime=1000)
        self.look()
        full = json.dumps(status(FLYING | SUPERCRUISE))
        self.write_status(text=full[:25], mtime=1001)
        self.look()
        self.assertFalse(self.snap()["supercruise"])           # still what it was
        self.assertTrue(self.snap()["seen"])
        self.write_status(text=full, mtime=1002)
        self.look()
        self.assertTrue(self.snap()["supercruise"])

    def test_a_missing_or_empty_status_is_fine(self):
        self.up = 0.0
        self.look()
        self.write_status(text="")
        self.look()
        self.assertFalse(self.snap()["seen"])
        self.assertTrue(self.r.running)

    def test_a_status_from_an_earlier_run_is_not_this_run(self):
        self.up = 5000.0                                        # the game started at 5000 (seconds since 1970)
        self.write_status(FLYING | DOCKED, mtime=1000)          # what the last session left
        self.look()
        self.assertFalse(self.snap()["seen"])
        self.write_status(FLYING | HARDPOINTS, mtime=5003)
        self.look()
        self.assertTrue(self.snap()["hardpoints"])

    def test_the_journal_is_followed_from_where_it_was_when_the_game_was_found(self):
        old = self.journal(lines=[line("Died"), line("Bounty")])
        self.up = 0.0
        self.write_status()
        self.look()
        self.assertFalse(self.snap()["dead"])                   # (what happened before isn't news)
        with open(old, "a", encoding="utf-8", newline="") as f:
            f.write(line("Bounty") + "\r\n")
        self.look()
        self.assertIn("flash_kill", self.snap()["ago"])

    def test_events_are_taken_as_they_come_and_a_half_line_waits(self):
        self.up = 0.0
        j = self.journal(lines=[line("Music")])
        self.write_status()
        self.look()
        whole = line("StartJump", JumpType="Hyperspace") + "\r\n"
        with open(j, "ab") as f:
            f.write(whole[:15].encode())
        self.look()
        self.assertEqual(self.snap()["jump"], "")
        with open(j, "ab") as f:
            f.write(whole[15:].encode())
            f.write(b'{"event": "FSDJ')
        self.look()
        self.assertEqual(self.snap()["jump"], "hyperspace")     # the whole line, once it was whole
        with open(j, "ab") as f:
            f.write(b'ump"}\n')
        self.look()
        self.assertEqual(self.snap()["jump"], "")

    def test_broken_lines_in_the_journal_are_skipped(self):
        self.up = 0.0
        j = self.journal(lines=[line("Music")])
        self.write_status()
        self.look()
        with open(j, "ab") as f:
            f.write(b"garbage\r\n\xff\xfe\r\n{\r\n" + line("Died").encode() + b"\r\n")
        self.look()
        self.assertTrue(self.snap()["dead"])

    def test_a_newer_journal_is_followed_from_its_start(self):
        self.up = 0.0
        self.journal("Journal.2026-11-28T200000.01.log", lines=[line("Music")], mtime=1000)
        self.write_status()
        self.look()
        self.journal("Journal.2026-11-29T200000.01.log", lines=[line("Docked"), line("Undocked"), line("Died")], mtime=2000)
        self.look(elite.SCAN_EVERY + 1)
        self.assertTrue(self.snap()["dead"])
        self.assertFalse(self.snap()["docked"])

    def test_a_journal_that_shows_up_after_the_game_is_read_from_its_start(self):
        self.up = 0.0
        self.write_status()
        self.look()
        self.journal(lines=[line("Died")])
        self.look(elite.SCAN_EVERY + 1)
        self.assertTrue(self.snap()["dead"])

    def test_a_journal_that_shrinks_is_read_again(self):
        self.up = 0.0
        j = self.journal(lines=[line("Music")] * 5)
        self.write_status()
        self.look()
        self.journal(lines=[line("Died")], mode="w")
        self.assertLess(j.stat().st_size, 100 * 5)
        self.look()
        self.assertTrue(self.snap()["dead"])

    def test_the_game_closing_forgets_the_session(self):
        self.up = 0.0
        self.write_status(FLYING | HARDPOINTS)
        self.look()
        self.assertTrue(self.snap()["hardpoints"])
        self.up = None
        self.look(elite.CHECK_EVERY + 0.5)
        self.assertFalse(self.r.running)
        snap = self.snap()
        self.assertFalse(snap["active"] or snap["hardpoints"] or snap["seen"])
        self.assertEqual(self.changed, [1, 1])
        self.up = 0.0                                           # and the next session starts clean
        self.look(elite.CHECK_EVERY + 0.5)
        self.assertTrue(self.r.running)
        self.assertTrue(self.snap()["hardpoints"])              # (the status is read again from the file)

    def test_the_game_is_looked_for_every_couple_of_seconds_not_every_poll(self):
        looks = []
        self.r.find = lambda: looks.append(1) or None
        for _ in range(20):
            self.look(0.25)
        self.assertLessEqual(len(looks), 3)

    def test_a_failing_search_is_not_fatal(self):
        def boom():
            raise OSError("no")
        self.r.find = boom
        with self.assertLogs("glowstage.elite", "ERROR"):
            self.look()
        self.assertFalse(self.r.running)

    def test_a_missing_folder_is_fine(self):
        r = EliteReader(folder=Path(self.tmp.name) / "nowhere", find=lambda: 0.0, clock=lambda: 5.0)
        r.step(5.0)
        r.step(11.0)
        self.assertTrue(r.running)
        self.assertFalse(r.folder_there())
        self.assertFalse(r.snapshot(11.0)["seen"])

    def test_the_thread_starts_and_stops(self):
        r = EliteReader(folder=self.dir, find=lambda: None)
        r.start()
        self.assertTrue(r._thread.is_alive())
        thread = r._thread
        r.stop()
        thread.join(3)
        self.assertFalse(thread.is_alive())


class FindingTheGame(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_a_running_program_is_found_with_when_it_started(self):
        started = elite.find_game(os.path.basename(sys.executable))
        self.assertIsNotNone(started)
        self.assertGreaterEqual(started, 0.0)
        if started:
            import time
            self.assertLess(started, time.time() + 5)
            self.assertGreater(started, 1_600_000_000)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_a_program_that_is_not_running_is_not_found(self):
        self.assertIsNone(elite.find_game("no-such-game-here.exe"))

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_the_saved_games_folder_is_a_folder_path(self):
        p = elite.saved_games()
        self.assertTrue(p.is_absolute())
        self.assertEqual(elite.default_folder(), p / "Frontier Developments" / "Elite Dangerous")

    def test_the_game_is_the_64_bit_one(self):
        self.assertEqual(elite.GAME_EXE, "EliteDangerous64.exe")
        self.assertEqual(elite.SAVED_GAMES, "{4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4}")


# ---- the light --------------------------------------------------------------------------------

def render(snap, n=10, fps=100, t=0.0, span=(0.0, 1.0, "front"), mem=None):
    return EFFECTS["game_elite"].render(t, n, None, {} if mem is None else mem, {"elite": snap, "fps": fps, "span": span})


def total(px):
    return sum(sum(p) for p in px)


def snap_of(flags=FLYING, now=10.0, **after):
    s = fed(flags, 1.0)
    for k, v in after.items():
        setattr(s, k, v)
    return s.snapshot(now)


class TheLight(unittest.TestCase):
    def test_the_effect_is_known(self):
        self.assertIn("game_elite", EFFECTS)
        self.assertEqual(EFFECTS["game_elite"].group, "game")
        self.assertEqual(EFFECTS["game_elite"].name, "Elite Dangerous")
        self.assertIn("game_elite", GAME_EFFECTS)

    def test_any_number_of_pixels_and_no_snapshot(self):
        for n in (1, 2, 7, 60):
            self.assertEqual(len(render(snap_of(), n=n)), n)
            self.assertEqual(len(render({}, n=n)), n)
        self.assertEqual(len(EFFECTS["game_elite"].render(0.0, 5, None, {}, {})), 5)

    def test_the_base_is_the_dim_orange_of_the_hud(self):
        r, g, b = render(snap_of(), n=1)[0]
        self.assertTrue(r > g > b)
        self.assertLess(r, 100)                                  # low
        self.assertGreater(r, 20)
        self.assertAlmostEqual(g / r, 113 / 255, delta=0.1)      # #FF7100

    def test_hardpoints_make_it_brighter_and_redder(self):
        calm = render(snap_of(), n=1)[0]
        armed = render(snap_of(FLYING | HARDPOINTS), n=1)[0]
        self.assertGreater(armed[0], calm[0])
        self.assertLess(armed[1] / armed[0], calm[1] / calm[0])

    def test_supercruise_is_a_deep_blue_that_drifts(self):
        px = render(snap_of(MAIN_SHIP | SHIELDS | SUPERCRUISE), n=20)
        self.assertTrue(all(p[2] > p[0] and p[2] > p[1] for p in px))
        self.assertNotEqual(len({p[2] for p in px}), 1)           # along the stage
        later = render(snap_of(MAIN_SHIP | SHIELDS | SUPERCRUISE), n=20, t=8.0)
        self.assertNotEqual(px, later)

    def test_docked_is_a_soft_warm_white(self):
        r, g, b = render(snap_of(MAIN_SHIP | DOCKED), n=1)[0]
        self.assertTrue(r > g > b)
        self.assertGreater(g / r, 0.6)
        self.assertGreater(b / r, 0.4)
        self.assertLess(r, 90)

    def test_silent_running_dims_everything(self):
        for flags in (FLYING, FLYING | HARDPOINTS, MAIN_SHIP | SHIELDS | SUPERCRUISE, MAIN_SHIP | DOCKED):
            loud = total(render(snap_of(flags)))
            quiet = total(render(snap_of(flags | SILENT)))
            self.assertLess(quiet, loud * 0.6, flags)

    def test_night_vision_tints_green(self):
        r, g, b = render(snap_of(FLYING | NIGHT_VISION), n=1)[0]
        self.assertGreater(g, r)

    def test_a_charging_drive_swells_blue(self):
        s = fed()
        s.feed_status(status(FLYING | CHARGING), 10.0)
        calm = render(snap_of(), n=1)[0]
        seen = [render(s.snapshot(10.0 + a), n=1)[0] for a in (0.0, 1.0, 2.0, 4.0, 8.0)]
        self.assertGreater(seen[0][2], calm[2])
        for a, b in zip(seen, seen[1:]):
            self.assertGreaterEqual(b[2], a[2])                  # it rises
        self.assertGreater(seen[3][2], seen[0][2] + 40)
        self.assertEqual(seen[3], seen[4])                       # and holds
        self.assertGreater(seen[3][2], seen[3][0])

    def test_a_hyperspace_jump_is_a_white_flash_and_then_streaks(self):
        s = fed()
        s.feed_line(line("StartJump", JumpType="Hyperspace"), 10.0)
        flash = render(s.snapshot(10.0), n=1)[0]
        self.assertGreater(min(flash), 150)                      # white
        after = [render(s.snapshot(11.0), n=40, t=t)[0:40] for t in (11.0, 11.4, 11.8)]
        self.assertNotEqual(after[0], after[1])                  # the streaks move
        px = after[0]
        blues = [p[2] for p in px]
        self.assertGreater(max(blues) - min(blues), 40)          # bands along the stage, not one color
        self.assertTrue(all(p[2] >= p[0] for p in px))
        s.feed_line(line("FSDJump", StarSystem="Sol"), 30.0)
        home = render(s.snapshot(33.0), n=1)[0]
        self.assertTrue(home[0] > home[2])                       # and then back to the base

    def test_streaks_run_across_the_whole_room_by_stage_position(self):
        s = fed()
        s.feed_line(line("StartJump", JumpType="Hyperspace"), 10.0)
        snap = s.snapshot(12.0)
        left = render(snap, n=30, t=12.0, span=(0.0, 0.5, "front"))
        right = render(snap, n=30, t=12.0, span=(0.5, 1.0, "front"))
        whole = render(snap, n=60, t=12.0)
        self.assertNotEqual(left, right)
        self.assertEqual(len(whole), 60)
        for i in (0, 10, 29):          # (a light on one half sits where the same place of the whole stage is)
            self.assertAlmostEqual(left[i][2], whole[i][2], delta=10)
            self.assertAlmostEqual(right[i][2], whole[30 + i][2], delta=10)

    def test_slow_lights_get_no_streaks_but_a_calm_blue_and_a_held_flash(self):
        s = fed()
        s.feed_line(line("StartJump", JumpType="Hyperspace"), 10.0)
        snap = s.snapshot(11.0)
        px = render(snap, n=10, fps=10)
        self.assertEqual(len(set(px)), 1)                        # one color along the room
        self.assertGreater(px[0][2], px[0][0])
        held = render(s.snapshot(10.3), n=1, fps=10)[0]
        self.assertGreater(min(held), 150)                       # (still white, not faded)

    def test_shields_down_flash_and_the_base_turns_redder(self):
        s = fed()
        s.feed_line(line("ShieldState", ShieldsUp=False), 10.0)
        flash = render(s.snapshot(10.0), n=1)[0]
        self.assertGreater(flash[0], 200)
        self.assertLess(flash[2], 80)
        calm = render(snap_of(), n=1)[0]
        later = render(s.snapshot(14.0), n=1)[0]
        self.assertGreater(later[0] / max(1, later[1]), calm[0] / max(1, calm[1]))     # redder than the HUD orange
        s.feed_line(line("ShieldState", ShieldsUp=True), 20.0)
        back = render(s.snapshot(25.0), n=1)[0]
        self.assertLess(back[0] / max(1, back[1]), later[0] / max(1, later[1]))

    def test_a_hull_pop_a_kill_flash_and_their_fade(self):
        s = fed()
        s.feed_line(line("HullDamage", Health=0.5, PlayerPilot=True), 10.0)
        pop = render(s.snapshot(10.0), n=1)[0]
        self.assertGreater(pop[0], 180)
        self.assertLess(pop[1], 90)
        self.assertEqual(render(s.snapshot(11.5), n=1), render(snap_of(now=11.5), n=1))    # over
        k = fed()
        k.feed_line(line("Bounty", Reward=5), 10.0)
        gold = render(k.snapshot(10.0), n=1)[0]
        self.assertTrue(gold[0] > 200 and gold[1] > 130 and gold[2] < 80)
        self.assertLess(total(render(k.snapshot(10.9), n=1)), total([gold]))

    def test_overheating_low_fuel_and_danger_pulse_slowly(self):
        base = snap_of()
        for flags, key in ((FLYING | HOT, "hot"), (FLYING | LOW_FUEL, "lowFuel"), (FLYING | DANGER, "danger")):
            snap = snap_of(flags)
            seen = [total(render(snap, n=1, t=t / 10)) for t in range(0, 80)]
            self.assertGreater(max(seen) - min(seen), 40, key)   # it moves
            # slow: the light never changes by more than half of its range from one tenth of a second to the next
            top = max(seen) - min(seen)
            self.assertLess(max(abs(a - b) for a, b in zip(seen, seen[1:])), top * 0.5, key)
        hot = render(snap_of(FLYING | HOT), n=1, t=0.25)[0]
        self.assertTrue(hot[0] > hot[1] > hot[2])
        fuel = max(render(snap_of(FLYING | LOW_FUEL), n=1, t=t / 10)[0][1] for t in range(0, 30))
        self.assertGreater(fuel, render(base, n=1)[0][1])
        red = render(snap_of(FLYING | DANGER), n=1, t=0.5)[0]
        self.assertTrue(red[0] > red[1] * 2)

    def test_an_interdiction_pulses_harder_than_danger(self):
        a = max(total(render(snap_of(FLYING | DANGER), n=1, t=t / 10)) for t in range(20))
        b = max(total(render(snap_of(FLYING | INTERDICTED), n=1, t=t / 10)) for t in range(20))
        self.assertGreaterEqual(b, a)

    def test_dying_fades_to_dark_and_the_base_comes_back_slowly(self):
        s = fed()
        s.feed_line(line("Died"), 10.0)
        seen = [total(render(s.snapshot(10.0 + a), n=1)) for a in (0.0, 0.5, 1.0, 1.5, 5.0)]
        self.assertEqual(seen[0], total(render(snap_of(now=10.0), n=1)))
        for a, b in zip(seen, seen[1:]):
            self.assertLessEqual(b, a)
        self.assertEqual(seen[3], 0)
        self.assertEqual(seen[4], 0)
        s.feed_line(line("Resurrect"), 30.0)
        back = [total(render(s.snapshot(30.0 + a), n=1)) for a in (0.0, 2.0, 4.0, 8.0, 20.0)]
        self.assertEqual(back[0], 0)
        for a, b in zip(back, back[1:]):
            self.assertGreaterEqual(b, a)
        self.assertGreater(back[3], 20)
        self.assertEqual(back[3], back[4])

    def test_nothing_flashes_while_dead(self):
        s = fed(FLYING | HOT | LOW_FUEL)
        s.feed_line(line("Died"), 10.0)
        self.assertEqual(total(render(s.snapshot(15.0), n=5)), 0)

    def test_one_light_and_a_long_strip_agree_on_the_color(self):
        one = render(snap_of(FLYING | HARDPOINTS), n=1)[0]
        many = render(snap_of(FLYING | HARDPOINTS), n=50)
        self.assertEqual(len(set(many)), 1)
        self.assertEqual(many[0], one)

    def test_colors_are_always_valid(self):
        s = fed(FLYING | HOT | LOW_FUEL | DANGER | SILENT | NIGHT_VISION | HARDPOINTS)
        s.feed_line(line("StartJump", JumpType="Hyperspace"), 10.0)
        s.feed_line(line("Bounty"), 10.0)
        for t in (0.0, 3.3, 10.0, 11.0, 50.0):
            for n in (1, 3, 100):
                for fps in (100, 10):
                    for p in render(s.snapshot(10.0 + t / 3), n=n, fps=fps, t=t):
                        self.assertEqual(len(p), 3)
                        self.assertTrue(all(isinstance(c, int) and 0 <= c <= 255 for c in p), p)


# ---- Games, the automatic look, the window ------------------------------------------------------

class Wiring(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "Elite Dangerous"
        self.dir.mkdir()
        self.changed = []
        self.up = None
        self.patches = [mock.patch.object(games, "find_rocket_league", return_value=None),
                        mock.patch.object(games, "find_cs2", return_value=None),
                        mock.patch.object(games, "find_dota2", return_value=None)]
        for p in self.patches:
            p.start()
        self.g = games.Games(Config(Path(self.tmp.name) / "config.json"), lambda: self.changed.append(1))
        self.g.elite = EliteReader(on_change=self.g._elite_noticed, folder=self.dir, find=lambda: self.up)
        self.g.settings["elite"] = True        # (switched on in Setup → Games)

    def tearDown(self):
        self.g.stop()
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_it_is_off_until_you_switch_it_on_like_the_other_games(self):
        self.assertIs(Config(Path(self.tmp.name) / "other.json").data["games"]["elite"], False)
        old = Config(Path(self.tmp.name) / "old.json")
        old.data["games"].pop("elite")
        self.assertFalse(games.Games(old, lambda: None).elite_on())
        self.assertTrue(self.g.elite_on())

    def test_the_game_running_is_what_switches_it_on(self):
        self.assertFalse(self.g.elite_active(0.0))
        self.up = 0.0
        self.g.elite.step(10.0)
        self.assertTrue(self.g.elite_active(10.0))
        self.assertEqual(self.changed, [1])
        self.g.settings["elite"] = False
        self.assertFalse(self.g.elite_active(10.0))

    def test_the_window_hears_about_it(self):
        d = self.g.describe()["elite"]
        self.assertTrue(d["on"] and not d["running"])
        self.assertEqual(d["where"], "")
        self.up = 0.0
        (self.dir / "Status.json").write_text(json.dumps(status(MAIN_SHIP | SHIELDS | SUPERCRUISE)))
        self.g.elite.step(10.0)
        d = self.g.describe()["elite"]
        self.assertTrue(d["running"])
        self.assertEqual(d["where"], "in supercruise")

    def test_found_is_looked_up_in_the_background(self):
        disk, there = threading.Event(), self.g.elite.folder_there
        self.addCleanup(disk.set)
        with mock.patch.object(self.g.elite, "folder_there", lambda: disk.wait(10) and there()):
            self.assertFalse(self.g.describe()["elite"]["found"])        # (not known yet: the disk hasn't answered)
            disk.set()
            end = time.monotonic() + 5
            while not self.g.describe()["elite"]["found"] and time.monotonic() < end:
                time.sleep(0.01)
            self.assertTrue(self.g.describe()["elite"]["found"])

    def test_the_switch_starts_and_stops_following(self):
        self.g.set_elite(False)
        self.assertFalse(self.g.settings["elite"])
        self.assertFalse(self.g.describe()["elite"]["on"])
        self.assertIsNone(self.g.elite._thread)
        self.g.set_elite(True)
        self.assertTrue(self.g.elite._thread.is_alive())
        self.g.set_elite(0)
        self.assertFalse(self.g.elite_on())

    def test_switching_it_off_while_the_game_runs_lets_go(self):
        self.up = 0.0
        self.g.elite.step(10.0)
        self.assertTrue(self.g.elite.running)
        self.g.set_elite(False)
        self.assertFalse(self.g.elite.running)

    def test_start_and_stop_follow_the_switch(self):
        self.g.start()
        self.assertTrue(self.g.elite._thread.is_alive())
        self.g.stop()
        self.assertIsNone(self.g.elite._thread)
        self.g.settings["elite"] = False
        self.g.start()
        self.assertIsNone(self.g.elite._thread)

    def test_the_window_can_switch_it(self):
        from glowstage.api import Api
        g = mock.Mock()
        api = Api(SimpleNamespace(manager=SimpleNamespace(games=g)))
        self.assertEqual(api.games_elite(False), {"ok": True, "result": None})
        g.set_elite.assert_called_once_with(False)

    def test_the_engine_hands_the_effect_its_snapshot_only_while_it_runs(self):
        from glowstage.engine import EffectEngine
        src = inspect.getsource(EffectEngine._frame)
        self.assertIn('st.effect == "game_elite"', src)
        self.assertIn('ctx["elite"]', src)

    def test_the_diagnostics_and_the_check_say_it(self):
        from glowstage import setup_check
        self.assertIn("game_elite", inspect.getsource(setup_check.check_games))
        from glowstage import diagnostics
        self.assertIn("Elite Dangerous", inspect.getsource(diagnostics))


class Manager(FakeManager):
    def __init__(self):
        super().__init__()
        self.games.settings["elite"] = True

    def game_lights(self, effect="game_cs2", save=True):
        self.look = {"lamp": {"on": True, "mode": "effect", "effect": effect}}


class Automatic(unittest.TestCase):
    def setUp(self):
        self.m = Manager()
        self.a = Automations(self.m)
        self.t = 0

    def run_for(self, seconds, elite=False, rl=False, kind=None, racing=False):
        for _ in range(seconds):
            self.a.step(self.t, self.a.rules(), kind, 0.0, False, frozenset(), False, False, False, rl, racing=racing, elite=elite)
            self.t += 1

    def effect(self):
        return self.m.look["lamp"].get("effect") or self.m.look["lamp"].get("color")

    def test_the_rule_comes_after_the_other_games(self):
        self.assertEqual(self.a.rules()["elite"], "game:elite")
        self.assertEqual(RULES[1:8], ("live", "call", "cs2", "lol", "dota", "rl", "racing"))
        self.assertEqual(RULES[8], "elite")
        self.m.games.settings["elite"] = False
        self.assertEqual(self.a.rules()["elite"], "")

    def test_the_game_running_changes_the_lights_and_closing_it_puts_them_back(self):
        self.run_for(1, elite=True)
        self.assertEqual(self.effect(), "#ffffff")               # not yet: it has to last a second
        self.run_for(2, elite=True)
        self.assertEqual(self.effect(), "game_elite")
        self.assertEqual(self.a.active, "elite")
        self.run_for(4)
        self.assertEqual(self.effect(), "game_elite")            # a short gap (a restart): still playing along
        self.run_for(4)
        self.assertEqual(self.effect(), "#ffffff")
        self.assertIsNone(self.a.active)
        self.assertEqual(self.m.config.data["settings"]["active_preset"], "Mine")

    def test_nothing_happens_with_the_switch_off(self):
        self.m.games.settings["elite"] = False
        self.run_for(10, elite=True)
        self.assertEqual(self.effect(), "#ffffff")
        self.assertIsNone(self.a.active)

    def test_the_other_games_go_first_and_a_full_screen_game_after(self):
        self.m.config.data["settings"]["auto_game"] = "preset:Gaming"
        self.m.games.settings.update(rl=True, racing={"on": True})
        self.run_for(10, elite=True, kind="game")
        self.assertEqual(self.a.active, "elite")                 # (Elite runs full screen too: its look wins over the generic one)
        self.assertEqual(self.effect(), "game_elite")
        self.run_for(10, elite=True, rl=True, kind="game")
        self.assertEqual(self.a.active, "rl")
        self.run_for(10, elite=True, racing=True, kind="game")
        self.assertEqual(self.a.active, "racing")

    def test_it_keeps_music_from_taking_over(self):
        self.m.config.data["settings"]["auto_show"] = True
        self.run_for(5, elite=True)
        self.assertTrue(self.a._elite)
        self.a._listen(self.t, self.a.rules(), 1.0)
        self.assertEqual(self.a._checks, 0)

    def test_a_change_by_hand_is_left_alone(self):
        self.run_for(3, elite=True)
        self.m.look = {"lamp": {"on": True, "mode": "color", "color": "#123456"}}
        self.run_for(10, elite=True)
        self.assertEqual(self.effect(), "#123456")

    def test_the_loop_asks_games_whether_elite_runs(self):
        class Stop:
            def __init__(self, n):
                self.n = n

            def wait(self, _):
                self.n -= 1
                return self.n < 0

            def is_set(self):
                return self.n < 0

        seen = []
        self.m.away = type("A", (), {"active": False})()
        for name in ("active", "lol_active", "dota_active", "rl_active", "racing_active"):
            setattr(self.m.games, name, lambda now: False)
        self.m.games.elite_active = lambda now: True
        self.a._stop = Stop(2)
        with mock.patch.object(Automations, "step", lambda s, *args, **kw: seen.append(kw)):
            self.a._run()
        self.assertTrue(seen and all(kw.get("elite") is True and kw.get("racing") is False for kw in seen))

    def test_the_tray_and_the_window_know_the_rule(self):
        from glowstage import tray
        self.assertIn("elite", tray.AUTO_LINES)
        ui = Path(__file__).resolve().parent.parent / "glowstage" / "ui"
        self.assertIn("elite:", (ui / "app.js").read_text(encoding="utf-8"))
        setup_js = (ui / "setup.js").read_text(encoding="utf-8")
        self.assertIn("eliteCard()", setup_js)
        self.assertIn("needs nothing set up", setup_js)
        self.assertIn("only reads the files the game writes itself", setup_js)


class TheCheck(unittest.TestCase):
    def test_a_row_only_when_it_is_on_and_there(self):
        from tests.test_setup_check import Base, FakeGames
        from glowstage import setup_check

        class Check(Base):
            def runTest(self):
                pass

        c = Check()
        c.setUp()
        try:
            self.assertIsNone(c.run_check(setup_check.check_games))                         # (nothing known about Elite)
            g = c.app.manager.games = FakeGames()
            g.info["elite"] = {"on": True, "found": False, "running": False, "where": ""}
            self.assertIsNone(c.run_check(setup_check.check_games))                         # (not on this PC)
            g.info["elite"] = {"on": True, "found": True, "running": False, "where": ""}
            row = c.run_check(setup_check.check_games)[0]
            self.assertEqual(row.id, "game_elite")
            self.assertIn("once it starts", row.text)
            g.info["elite"] = {"on": True, "found": True, "running": True, "where": "docked"}
            self.assertIn("running (docked)", c.run_check(setup_check.check_games)[0].text)
            g.info["elite"] = {"on": False, "found": True, "running": False, "where": ""}
            self.assertIsNone(c.run_check(setup_check.check_games))
        finally:
            c.tearDown()


if __name__ == "__main__":
    unittest.main()
