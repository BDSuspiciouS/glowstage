"""Automobilista 2 and Project CARS 2 and 3 through shared memory ("$pcars2$"). A fake block is built the way the
game writes it (from the struct of SharedMemory.h, with ctypes as a second opinion on the offsets); no real block
is ever opened."""

import ctypes
import struct
import unittest

from glowstage import racing
from glowstage.effects import EFFECTS
from glowstage.racing import RacingListener, RacingState
from glowstage.simracing import (IDLE, LET_GO, PC2_CAR_AT, PC2_END, PC2_INPUTS_AT, PC2_MAP, POLL, STALL, Automobilista2,
                                 SimReader, pc2_sample)


class ParticipantInfo(ctypes.Structure):
    _fields_ = [("mIsActive", ctypes.c_bool), ("mName", ctypes.c_char * 64), ("mWorldPosition", ctypes.c_float * 3),
                ("mCurrentLapDistance", ctypes.c_float), ("mRacePosition", ctypes.c_uint), ("mLapsCompleted", ctypes.c_uint),
                ("mCurrentLap", ctypes.c_uint), ("mCurrentSector", ctypes.c_int)]


class SharedMemory(ctypes.Structure):
    """The start of the struct of Project CARS 2's SharedMemory.h, in its order, up to mNumGears."""
    _fields_ = ([("mVersion", ctypes.c_uint), ("mBuildVersionNumber", ctypes.c_uint), ("mGameState", ctypes.c_uint),
                 ("mSessionState", ctypes.c_uint), ("mRaceState", ctypes.c_uint), ("mViewedParticipantIndex", ctypes.c_int),
                 ("mNumParticipants", ctypes.c_int), ("mParticipantInfo", ParticipantInfo * 64),
                 ("mUnfilteredThrottle", ctypes.c_float), ("mUnfilteredBrake", ctypes.c_float),
                 ("mUnfilteredSteering", ctypes.c_float), ("mUnfilteredClutch", ctypes.c_float),
                 ("mCarName", ctypes.c_char * 64), ("mCarClassName", ctypes.c_char * 64), ("mLapsInEvent", ctypes.c_uint),
                 ("mTrackLocation", ctypes.c_char * 64), ("mTrackVariation", ctypes.c_char * 64),
                 ("mTrackLength", ctypes.c_float), ("mNumSectors", ctypes.c_int), ("mLapInvalidated", ctypes.c_bool)]
                + [(n, ctypes.c_float) for n in (
                    "mBestLapTime", "mLastLapTime", "mCurrentTime", "mSplitTimeAhead", "mSplitTimeBehind", "mSplitTime",
                    "mEventTimeRemaining", "mPersonalFastestLapTime", "mWorldFastestLapTime", "mCurrentSector1Time",
                    "mCurrentSector2Time", "mCurrentSector3Time", "mFastestSector1Time", "mFastestSector2Time",
                    "mFastestSector3Time", "mPersonalFastestSector1Time", "mPersonalFastestSector2Time",
                    "mPersonalFastestSector3Time", "mWorldFastestSector1Time", "mWorldFastestSector2Time",
                    "mWorldFastestSector3Time")]
                + [(n, ctypes.c_uint) for n in ("mHighestFlagColour", "mHighestFlagReason", "mPitMode", "mPitSchedule", "mCarFlags")]
                + [(n, ctypes.c_float) for n in (
                    "mOilTempCelsius", "mOilPressureKPa", "mWaterTempCelsius", "mWaterPressureKPa", "mFuelPressureKPa",
                    "mFuelLevel", "mFuelCapacity", "mSpeed", "mRpm", "mMaxRPM", "mBrake", "mThrottle", "mClutch", "mSteering")]
                + [("mGear", ctypes.c_int), ("mNumGears", ctypes.c_int)])


def offset(name):
    return getattr(SharedMemory, name).offset


class Fake:
    def __init__(self, data):
        self.data = bytearray(data)
        self.size = len(data)
        self.closed = False

    def read(self, at, length):
        if at < 0 or length < 0 or at + length > self.size:
            return None
        return bytes(self.data[at:at + length])

    def close(self):
        self.closed = True


def block(state=2, rpm=6000.0, top=8000.0, gear=3, speed=40.0, version=14, throttle=0.5, steering=0.0, extra=100):
    m = SharedMemory()
    m.mVersion, m.mGameState = version, state
    m.mRpm, m.mMaxRPM, m.mGear, m.mNumGears, m.mSpeed = rpm, top, gear, 6, speed
    m.mUnfilteredThrottle, m.mUnfilteredSteering = throttle, steering
    return bytes(m) + bytes(extra)             # (the real struct goes on after mNumGears)


def opener(blocks):
    asked = []

    def open_(name):
        asked.append(name)
        b = blocks.get(name)
        return Fake(b) if isinstance(b, (bytes, bytearray)) else b
    open_.asked = asked
    return open_


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class TheLayout(unittest.TestCase):
    def test_the_offsets_in_the_reader_are_the_ones_of_the_published_struct(self):
        self.assertEqual(offset("mGameState"), 8)
        self.assertEqual(offset("mParticipantInfo"), 28)
        self.assertEqual(ctypes.sizeof(ParticipantInfo), 100)
        self.assertEqual(offset("mUnfilteredThrottle"), PC2_INPUTS_AT)
        self.assertEqual(offset("mOilTempCelsius"), PC2_CAR_AT)
        self.assertEqual(offset("mSpeed"), 6848)
        self.assertEqual(offset("mRpm"), 6852)
        self.assertEqual(offset("mMaxRPM"), 6856)
        self.assertEqual(offset("mGear"), 6876)
        self.assertEqual(offset("mNumGears"), 6880)
        self.assertEqual(ctypes.sizeof(SharedMemory), PC2_END)

    def test_the_map_name_is_the_games(self):
        self.assertEqual(PC2_MAP, "$pcars2$")


class TheSample(unittest.TestCase):
    def read(self, raw, peak=0.0):
        return pc2_sample(raw[:28], raw[PC2_INPUTS_AT:PC2_INPUTS_AT + 16], raw[PC2_CAR_AT:PC2_CAR_AT + 64], peak)

    def test_driving_gives_the_bar_from_the_revs(self):
        out, _ = self.read(block(rpm=6000, top=8000, gear=3, speed=40.0))
        self.assertTrue(out["live"])
        self.assertAlmostEqual(out["rpm"], (0.75 - 0.3) / 0.7)
        self.assertEqual(out["gear"], 3)
        self.assertAlmostEqual(out["speed"], 144.0, places=3)
        self.assertIsNone(out["limiter"])

    def test_only_playing_is_live(self):
        for state in (0, 1, 3, 4, 5, 6, 7):
            self.assertFalse(self.read(block(state=state))[0]["live"], state)
        self.assertTrue(self.read(block(state=2))[0]["live"])

    def test_the_bar_is_clamped_and_reverse_and_neutral_pass(self):
        self.assertEqual(self.read(block(rpm=9000, top=8000))[0]["rpm"], 1.0)
        self.assertEqual(self.read(block(rpm=0))[0]["rpm"], 0.0)
        self.assertEqual(self.read(block(gear=-1))[0]["gear"], -1)
        self.assertEqual(self.read(block(gear=0))[0]["gear"], 0)
        self.assertEqual(self.read(block(gear=99))[0]["gear"], 0)

    def test_no_limit_in_the_data_uses_the_highest_revs_seen(self):
        out, peak = self.read(block(rpm=5000, top=0.0))
        self.assertEqual(peak, 5000.0)
        out, peak = self.read(block(rpm=5000, top=0.0), peak=10000.0)
        self.assertAlmostEqual(out["rpm"], (0.5 - 0.3) / 0.7)

    def test_rubbish_is_not_live(self):
        self.assertFalse(self.read(block(rpm=float("nan")))[0]["live"])
        self.assertFalse(self.read(block(version=0))[0]["live"])
        self.assertFalse(pc2_sample(None, None, None)[0]["live"])
        self.assertFalse(pc2_sample(b"", b"", b"")[0]["live"])


class TheGame(unittest.TestCase):
    def test_it_opens_the_block_by_name_and_reads_it(self):
        op = opener({PC2_MAP: block()})
        g = Automobilista2()
        self.assertTrue(g.open(op))
        self.assertEqual(op.asked, [PC2_MAP])
        self.assertTrue(g.poll(100.0)["live"])
        g.close()
        self.assertIsNone(g.map)

    def test_no_game_no_block(self):
        self.assertFalse(Automobilista2().open(opener({})))

    def test_a_block_that_is_too_short_is_let_go(self):
        fake = Fake(bytes(100))
        self.assertFalse(Automobilista2().open(opener({PC2_MAP: fake})))
        self.assertTrue(fake.closed)

    def test_a_game_that_left_its_last_numbers_stops_being_live(self):
        g = Automobilista2()
        g.open(opener({PC2_MAP: block()}))
        self.assertTrue(g.poll(100.0)["live"])
        self.assertTrue(g.poll(100.0 + STALL - 0.5)["live"])
        self.assertFalse(g.poll(100.0 + STALL + 0.5)["live"])
        g.map.data[PC2_CAR_AT + 32:PC2_CAR_AT + 36] = struct.pack("<f", 6100.0)       # the revs move: it runs again
        self.assertTrue(g.poll(104.0)["live"])

    def test_the_paused_game_is_not_live(self):
        g = Automobilista2()
        g.open(opener({PC2_MAP: block(state=3)}))
        self.assertFalse(g.poll(100.0)["live"])


class TheReader(unittest.TestCase):
    def test_the_reader_finds_it_and_feeds_the_state(self):
        fed = []
        clock = Clock()
        r = SimReader(fed.append, opener=opener({PC2_MAP: block()}), clock=clock)
        self.assertEqual(r.step(), POLL)
        self.assertEqual(r.seen(), ["Automobilista 2"])
        self.assertEqual(fed[-1]["game"], "Automobilista 2")
        self.assertEqual(fed[-1]["source"], "sim")
        self.assertTrue(fed[-1]["live"])

    def test_a_menu_is_idle_and_is_let_go_after_a_while(self):
        fed = []
        clock = Clock()
        r = SimReader(fed.append, opener=opener({PC2_MAP: block(state=1)}), clock=clock)
        self.assertEqual(r.step(), IDLE)
        clock.t += LET_GO + 1
        r.step()
        self.assertEqual(r.seen(), [])

    def test_the_state_and_the_light_follow(self):
        s = RacingState()
        g = Automobilista2()
        g.open(opener({PC2_MAP: block(rpm=7900, top=8000)}))
        p = g.poll(100.0)
        p["source"], p["game"] = "sim", g.game
        s.feed(p, 100.0)
        snap = s.snapshot(100.1)
        self.assertTrue(snap["inRace"])
        self.assertEqual(snap["game"], "Automobilista 2")
        self.assertGreater(snap["rpm"], 0.9)
        px = EFFECTS["game_racing"].render(0.0, 10, None, {}, {"racing": snap, "span": (0.0, 1.0, "front"), "fps": 60})
        self.assertEqual(len(px), 10)

    def test_the_listener_names_it_through_the_injected_opener(self):
        lis = RacingListener(sim_opener=opener({PC2_MAP: block()}), clock=Clock(), make_socket=lambda port: None)
        lis.sim.step()
        self.assertEqual(lis.seen(), "Automobilista 2")
        self.assertTrue(lis.in_race(100.0))


if __name__ == "__main__":
    unittest.main()
