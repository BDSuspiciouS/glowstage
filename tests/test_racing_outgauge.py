"""OutGauge (BeamNG.drive, Live for Speed) and the older Codemasters format (DiRT, GRID): the packets as the
games write them, built with struct, and what the rev bar does with them. No port is opened for real."""

import math
import struct
import threading
import time
import unittest
from unittest import mock

from glowstage.config import Config
from glowstage.effects import EFFECTS
from glowstage.racing import (ALIVE, CODEMASTERS_LENGTH, F1_PORT, OUTGAUGE_PORT, RacingListener, RacingState,
                              parse_codemasters, parse_f1_port, parse_outgauge)
from tests.test_racing import LOCAL, FakeSocket, f1_event, f1_telemetry

# ---- packets -------------------------------------------------------------------------------------------


def outgauge(rpm=4000.0, car=b"XFG\0", gear=3, speed=20.0, dash=0, show=0, ident=None):
    """An OutGauge packet: 92 bytes, or 96 with an ID."""
    b = struct.pack("<I4sHBBfffffffIIfff16s16s", 1234, car, 0, gear, 0, speed, rpm, 0.0, 90.0, 0.5, 0.0, 80.0,
                    dash, show, 1.0, 0.0, 0.0, b"", b"")
    return b + struct.pack("<i", ident) if ident is not None else b


def dirt(rpm=400.0, top=800.0, idle=100.0, speed=30.0, gear=3.0, length=CODEMASTERS_LENGTH):
    """66 floats (264 bytes) with the fields the game fills."""
    f = [0.0] * (length // 4)
    f[7], f[33], f[37], f[63], f[64] = speed, gear, rpm, top, idle
    return struct.pack(f"<{len(f)}f", *f)


class OutGaugePackets(unittest.TestCase):
    def test_both_lengths_are_read(self):
        self.assertEqual(len(outgauge()), 92)
        self.assertEqual(len(outgauge(ident=7)), 96)
        for packet in (outgauge(), outgauge(ident=7)):
            p = parse_outgauge(packet)
            self.assertEqual(p["source"], "outgauge")
            self.assertAlmostEqual(p["rpm"], 4000.0)
            self.assertAlmostEqual(p["speed"], 72.0, places=3)        # (20 m/s)
            self.assertEqual(p["car"], "XFG")

    def test_gear_zero_is_reverse_and_one_is_neutral(self):
        self.assertEqual(parse_outgauge(outgauge(gear=0))["gear"], -1)
        self.assertEqual(parse_outgauge(outgauge(gear=1))["gear"], 0)
        self.assertEqual(parse_outgauge(outgauge(gear=2))["gear"], 1)
        self.assertEqual(parse_outgauge(outgauge(gear=7))["gear"], 6)
        self.assertEqual(parse_outgauge(outgauge(gear=200))["gear"], 0)

    def test_the_shift_light_bit_and_whether_the_car_has_one(self):
        p = parse_outgauge(outgauge(dash=1, show=1))
        self.assertTrue(p["shift_light"] and p["shift"])
        p = parse_outgauge(outgauge(dash=1, show=0))
        self.assertTrue(p["shift_light"] and not p["shift"])
        p = parse_outgauge(outgauge(dash=0, show=0b110))               # (other lights on, none of them the shift one)
        self.assertFalse(p["shift_light"] or p["shift"])

    def test_beamng_is_told_from_live_for_speed_by_the_car_name(self):
        self.assertEqual(parse_outgauge(outgauge(car=b"beam"))["game"], "BeamNG.drive")
        self.assertEqual(parse_outgauge(outgauge(car=b"UF1\0"))["game"], "Live for Speed")

    def test_bad_and_short_packets_are_ignored(self):
        for bad in (b"", b"x" * 91, outgauge()[:60], outgauge() + b"\0", b"\0" * 93, b"\0" * 264):
            self.assertIsNone(parse_outgauge(bad), len(bad))
        for rpm in (math.nan, math.inf, -1.0, 1e9):
            self.assertIsNone(parse_outgauge(outgauge(rpm=rpm)), rpm)
        self.assertIsNone(parse_outgauge(outgauge(speed=math.nan)))

    def test_junk_of_the_right_length_doesnt_raise(self):
        for n in (92, 96):
            parse_outgauge(bytes([0xFF]) * n)
            parse_outgauge(bytes(n))


class CodemastersPackets(unittest.TestCase):
    def test_the_fields_are_read_from_their_places(self):
        p = parse_codemasters(dirt(rpm=450.0, top=800.0, idle=100.0, speed=25.0, gear=4.0))
        self.assertEqual(p["source"], "codemasters")
        self.assertAlmostEqual(p["rpm"], (450 - 100) / 700)
        self.assertAlmostEqual(p["speed"], 90.0, places=3)
        self.assertEqual(p["gear"], 4)

    def test_the_scale_cancels_like_dirt_rally_2s_rpm_over_ten(self):
        a = parse_codemasters(dirt(rpm=6500.0, top=8000.0, idle=1000.0))
        b = parse_codemasters(dirt(rpm=650.0, top=800.0, idle=100.0))
        self.assertAlmostEqual(a["rpm"], b["rpm"])

    def test_gears(self):
        self.assertEqual(parse_codemasters(dirt(gear=0.0))["gear"], 0)
        self.assertEqual(parse_codemasters(dirt(gear=-1.0))["gear"], -1)
        self.assertEqual(parse_codemasters(dirt(gear=10.0))["gear"], -1)        # (some of the games write reverse as 10)
        self.assertEqual(parse_codemasters(dirt(gear=99.0))["gear"], 0)

    def test_only_this_exact_size_counts(self):
        for n in (0, 4, 260, 263, 265, 268, 1352):
            self.assertIsNone(parse_codemasters(bytes(n)), n)

    def test_nonsense_is_ignored(self):
        for bad in (dirt(top=0.0), dirt(top=-5.0), dirt(top=math.nan), dirt(rpm=math.inf), dirt(rpm=-1.0), dirt(top=1e9),
                    dirt(speed=math.nan), dirt(gear=math.nan)):
            self.assertIsNone(parse_codemasters(bad))

    def test_at_the_limit_is_the_top_of_the_bar(self):
        self.assertEqual(parse_codemasters(dirt(rpm=800.0))["rpm"], 1.0)
        self.assertEqual(parse_codemasters(dirt(rpm=900.0))["rpm"], 1.0)
        self.assertEqual(parse_codemasters(dirt(rpm=100.0))["rpm"], 0.0)


class TheF1Port(unittest.TestCase):
    def test_a_264_byte_packet_is_dirt_and_f1_still_works(self):
        self.assertEqual(parse_f1_port(dirt())["source"], "codemasters")
        self.assertEqual(parse_f1_port(f1_telemetry(rev=55))["source"], "f1")
        self.assertEqual(parse_f1_port(f1_event("SSTA"))["kind"], "event")

    def test_no_f1_packet_is_264_bytes(self):
        # the sizes of the F1 packets (2023 to 2025): none may be taken for the Codemasters format
        for size in (1349, 753, 1131, 45, 1306, 1107, 1352, 1239, 1020, 1218, 953, 1460, 231, 217, 101):
            self.assertNotEqual(size, CODEMASTERS_LENGTH)

    def test_other_lengths_are_left_to_f1(self):
        self.assertIsNone(parse_f1_port(bytes(263)))
        self.assertIsNone(parse_f1_port(bytes(92)))


# ---- the race --------------------------------------------------------------------------------------------

def feed(state, packets, start=100.0, step=0.02):
    t = start
    for p in packets:
        state.feed(p, t)
        t += step
    return t


class TheOutGaugeState(unittest.TestCase):
    def test_the_top_is_the_highest_rpm_seen(self):
        s = RacingState()
        now = feed(s, [parse_outgauge(outgauge(rpm=r)) for r in (3000.0, 6000.0, 8000.0)])
        snap = s.snapshot(now)
        self.assertTrue(snap["inRace"])
        self.assertEqual(snap["game"], "Live for Speed")
        self.assertAlmostEqual(snap["rpm"], 1.0)                              # (8000 is the top so far)
        s.feed(parse_outgauge(outgauge(rpm=4000.0)), now)
        self.assertAlmostEqual(s.snapshot(now)["rpm"], (4000 / 8000 - 0.3) / 0.7)
        s.feed(parse_outgauge(outgauge(rpm=9000.0)), now)                     # a new top
        self.assertAlmostEqual(s.snapshot(now)["rpm"], 1.0)
        s.feed(parse_outgauge(outgauge(rpm=4500.0)), now)
        self.assertAlmostEqual(s.snapshot(now)["rpm"], (4500 / 9000 - 0.3) / 0.7)

    def test_a_new_car_forgets_the_top(self):
        s = RacingState()
        now = feed(s, [parse_outgauge(outgauge(rpm=9000.0, car=b"XFG\0"))])
        s.feed(parse_outgauge(outgauge(rpm=4000.0, car=b"XFG\0")), now)
        self.assertLess(s.snapshot(now)["rpm"], 0.25)
        s.feed(parse_outgauge(outgauge(rpm=4000.0, car=b"UF1\0")), now)       # another car: 4000 is the top so far (floor of 3000)
        self.assertGreater(s.snapshot(now)["rpm"], 0.5)
        s.feed(parse_outgauge(outgauge(rpm=1000.0, car=b"UF1\0")), now)
        self.assertEqual(s.snapshot(now)["rpm"], 0.0)

    def test_a_low_top_doesnt_light_the_whole_bar_at_idle(self):
        s = RacingState()
        s.feed(parse_outgauge(outgauge(rpm=900.0)), 100.0)
        self.assertEqual(s.snapshot(100.0)["rpm"], 0.0)

    def test_the_shift_light_is_the_limiter(self):
        s = RacingState()
        now = feed(s, [parse_outgauge(outgauge(rpm=6000.0, dash=1))])
        self.assertFalse(s.snapshot(now)["limiter"])
        s.feed(parse_outgauge(outgauge(rpm=6000.0, dash=1, show=1)), now)
        self.assertTrue(s.snapshot(now)["limiter"])
        s.feed(parse_outgauge(outgauge(rpm=6000.0, dash=1, show=0)), now + 0.1)
        self.assertFalse(s.snapshot(now + 0.1)["limiter"])

    def test_with_a_shift_light_the_top_of_the_bar_alone_is_not_the_limiter(self):
        s = RacingState()
        s.feed(parse_outgauge(outgauge(rpm=8000.0, dash=1, show=0)), 100.0)
        self.assertAlmostEqual(s.snapshot(100.0)["rpm"], 1.0)
        self.assertFalse(s.snapshot(100.0)["limiter"])

    def test_without_a_shift_light_it_falls_back_to_the_top_of_the_bar_with_give(self):
        s = RacingState()
        s.feed(parse_outgauge(outgauge(rpm=8000.0, dash=0)), 100.0)
        self.assertTrue(s.snapshot(100.0)["limiter"])
        s.feed(parse_outgauge(outgauge(rpm=7700.0, dash=0)), 100.1)           # a little below: still held
        self.assertTrue(s.snapshot(100.1)["limiter"])
        s.feed(parse_outgauge(outgauge(rpm=6000.0, dash=0)), 100.2)
        self.assertFalse(s.snapshot(100.2)["limiter"])

    def test_the_limiter_pulses_through_the_usual_flash_rules(self):
        s = RacingState()
        s.feed(parse_outgauge(outgauge(rpm=6000.0, dash=1, show=1)), 100.0)
        self.assertIn("limiter", s.snapshot(100.0)["ago"])

    def test_gear_and_speed(self):
        s = RacingState()
        s.feed(parse_outgauge(outgauge(gear=4, speed=25.0)), 100.0)
        snap = s.snapshot(100.0)
        self.assertEqual(snap["gear"], 3)
        self.assertAlmostEqual(snap["speed"], 90.0, places=3)

    def test_it_ends_when_the_packets_stop(self):
        s = RacingState()
        s.feed(parse_outgauge(outgauge()), 100.0)
        self.assertTrue(s.in_race(100.0 + ALIVE - 0.1))
        self.assertFalse(s.in_race(100.0 + ALIVE + 0.1))
        self.assertEqual(s.snapshot(100.0 + ALIVE + 0.1)["rpm"], 0.0)

    def test_the_game_is_named(self):
        s = RacingState()
        s.feed(parse_outgauge(outgauge(car=b"beam")), 100.0)
        self.assertEqual(s.label(), "BeamNG.drive")

    def test_switching_games_forgets_the_old_top(self):
        s = RacingState()
        s.feed(parse_outgauge(outgauge(rpm=9000.0)), 100.0)
        s.feed(parse_codemasters(dirt()), 100.1)
        s.feed(parse_outgauge(outgauge(rpm=4000.0)), 100.2)
        self.assertGreater(s.snapshot(100.2)["rpm"], 0.5)


class TheCodemastersState(unittest.TestCase):
    def test_the_bar_follows_the_games_own_idle_and_limit(self):
        s = RacingState()
        s.feed(parse_codemasters(dirt(rpm=450.0)), 100.0)
        snap = s.snapshot(100.0)
        self.assertTrue(snap["inRace"])
        self.assertEqual(snap["game"], "DiRT / GRID")
        self.assertAlmostEqual(snap["rpm"], 0.5)
        self.assertFalse(snap["limiter"])

    def test_at_the_limit_with_a_little_give(self):
        s = RacingState()
        s.feed(parse_codemasters(dirt(rpm=800.0)), 100.0)
        self.assertTrue(s.snapshot(100.0)["limiter"])
        s.feed(parse_codemasters(dirt(rpm=780.0)), 100.1)
        self.assertTrue(s.snapshot(100.1)["limiter"])
        s.feed(parse_codemasters(dirt(rpm=500.0)), 100.2)
        self.assertFalse(s.snapshot(100.2)["limiter"])

    def test_it_ends_when_the_packets_stop(self):
        s = RacingState()
        s.feed(parse_codemasters(dirt()), 100.0)
        self.assertFalse(s.in_race(100.0 + ALIVE + 0.1))

    def test_dirt_and_f1_take_turns_on_one_port(self):
        s = RacingState()
        s.feed(parse_f1_port(f1_event("SSTA")), 100.0)
        s.feed(parse_f1_port(f1_telemetry(rev=80)), 100.1)
        self.assertEqual(s.label(), "F1 24")
        self.assertAlmostEqual(s.snapshot(100.1)["rpm"], 0.8)
        s.feed(parse_f1_port(dirt(rpm=450.0)), 100.2)
        self.assertEqual(s.label(), "DiRT / GRID")
        self.assertAlmostEqual(s.snapshot(100.2)["rpm"], 0.5)
        s.feed(parse_f1_port(f1_telemetry(rev=30)), 100.3)
        self.assertEqual(s.label(), "F1 24")
        self.assertAlmostEqual(s.snapshot(100.3)["rpm"], 0.3)


class TheLight(unittest.TestCase):
    def test_the_rev_bar_lights_like_forza_does(self):
        eff = EFFECTS["game_racing"]
        s = RacingState()
        s.feed(parse_outgauge(outgauge(rpm=8000.0)), 100.0)
        s.feed(parse_outgauge(outgauge(rpm=5000.0)), 100.1)
        ctx = {"racing": s.snapshot(100.1), "span": (0.0, 1.0, "front"), "fps": 60}
        out = eff.render(1.0, 10, {}, {}, ctx)
        lit = [sum(c) for c in out]
        self.assertGreater(lit[0], lit[-1])                                   # filled from the left, dark at the right
        self.assertEqual(len(out), 10)


# ---- the listener ----------------------------------------------------------------------------------------

class TheListener(unittest.TestCase):
    def serve(self, kind, packets):
        lis = RacingListener(clock=lambda: 100.0)
        sock = FakeSocket(packets)
        stop = threading.Event()
        t = threading.Thread(target=lis.serve, args=(kind, sock, stop))
        t.start()
        deadline = time.time() + 3
        while sock.packets and time.time() < deadline:
            time.sleep(0.005)
        time.sleep(0.02)
        stop.set()
        t.join(3)
        self.assertFalse(t.is_alive())
        return lis

    def test_outgauge_packets_feed_the_state(self):
        lis = self.serve("outgauge", [(outgauge(rpm=6000.0, car=b"beam"), LOCAL), (outgauge(rpm=3000.0, car=b"beam", ident=1), LOCAL)])
        self.assertTrue(lis.in_race(100.0))
        self.assertEqual(lis.label(), "BeamNG.drive")
        self.assertEqual(lis.ignored, 0)

    def test_the_outgauge_port_ignores_junk_other_games_and_other_machines(self):
        lis = self.serve("outgauge", [(b"", LOCAL), (b"junk", LOCAL), (f1_telemetry(), LOCAL), (dirt(), LOCAL),
                                      (outgauge(), ("192.168.1.9", 4444))])
        self.assertFalse(lis.in_race(100.0))
        self.assertEqual(lis.ignored, 5)

    def test_the_f1_port_takes_both_f1_and_dirt(self):
        lis = self.serve("f1", [(dirt(rpm=450.0), LOCAL)])
        self.assertTrue(lis.in_race(100.0))
        self.assertEqual(lis.label(), "DiRT / GRID")
        lis = self.serve("f1", [(f1_event("SSTA"), LOCAL), (f1_telemetry(rev=80), LOCAL)])
        self.assertEqual(lis.label(), "F1 24")

    def test_the_forza_port_still_ignores_dirt(self):
        lis = self.serve("forza", [(dirt(), LOCAL), (outgauge(), LOCAL)])
        self.assertFalse(lis.in_race(100.0))
        self.assertEqual(lis.ignored, 2)

    def test_it_opens_three_sockets_and_the_outgauge_one_is_4444_by_default(self):
        opened = []

        def make(port):
            s = FakeSocket()
            opened.append((port, s))
            return s

        lis = RacingListener(make_socket=make, sim_opener=lambda *a: None)
        with mock.patch.object(lis.sim, "start"):
            lis.start()
            deadline = time.time() + 3
            while len(opened) < 3 and time.time() < deadline:
                time.sleep(0.005)
            self.assertEqual(sorted(p for p, _ in opened), sorted([OUTGAUGE_PORT, F1_PORT, 5300]))
            self.assertEqual(OUTGAUGE_PORT, 4444)
            lis.stop()
            for _, sock in opened:
                sock.close()


class TheSettings(unittest.TestCase):
    def test_the_default_config_has_the_outgauge_port(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            d = Config(Path(tmp) / "c.json").data["games"]["racing"]
        self.assertEqual(d["outgauge_port"], 4444)


if __name__ == "__main__":
    unittest.main()
