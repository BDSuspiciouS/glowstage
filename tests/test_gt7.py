"""Gran Turismo 7: the Salsa20 cipher (against the published test vectors), a packet encrypted here and decoded again,
the heartbeat and its timing, and the address that may be typed. No real socket is opened and nothing is sent."""

import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from glowstage import games, gt7
from glowstage.config import Config
from glowstage.effects import EFFECTS
from glowstage.gt7 import (HEARTBEAT, HEARTBEAT_EVERY, KEY, MAGIC, RECV_PORT, SEND_PORT, Gt7Client, Peak, decrypt_packet,
                           nonce_for, parse_packet, quarterround, salsa20_block, salsa20_xor, sample, valid_address)
from glowstage.racing import RacingListener, RacingState

CONSOLE = "192.168.1.20"


class Salsa20(unittest.TestCase):
    def test_the_quarterround_examples_of_the_specification(self):
        self.assertEqual(quarterround(0x00000000, 0x00000000, 0x00000000, 0x00000000), (0, 0, 0, 0))
        self.assertEqual(quarterround(0x00000001, 0x00000000, 0x00000000, 0x00000000),
                         (0x08008145, 0x00000080, 0x00010200, 0x20500000))
        self.assertEqual(quarterround(0x00000000, 0x00000001, 0x00000000, 0x00000000),
                         (0x88000100, 0x00000001, 0x00000200, 0x00402000))

    def test_ecrypt_set_1_vector_0_first_block(self):
        key = bytes([0x80]) + bytes(31)
        out = salsa20_block(key, bytes(8), 0)
        self.assertEqual(out.hex().upper(), "E3BE8FDD8BECA2E3EA8EF9475B29A6E7003951E1097A5C38D23B7A5FAD9F6844"
                                            "B22C97559E2723C7CBBD3FE4FC8D9A0744652A83E72A9C461876AF4D7EF1A117")

    def test_the_stream_goes_on_with_the_counter(self):
        key = bytes([0x80]) + bytes(31)
        stream = salsa20_xor(key, bytes(8), bytes(192))
        self.assertEqual(stream[:64], salsa20_block(key, bytes(8), 0))
        self.assertEqual(stream[64:128], salsa20_block(key, bytes(8), 1))
        self.assertEqual(stream[128:], salsa20_block(key, bytes(8), 2))

    def test_xor_goes_both_ways_and_handles_any_length(self):
        key, nonce = bytes(range(32)), bytes(range(8))
        for n in (0, 1, 63, 64, 65, 200):
            data = bytes((i * 7) & 0xFF for i in range(n))
            self.assertEqual(salsa20_xor(key, nonce, salsa20_xor(key, nonce, data)), data)

    def test_the_sizes_are_checked(self):
        with self.assertRaises(ValueError):
            salsa20_block(bytes(16), bytes(8), 0)
        with self.assertRaises(ValueError):
            salsa20_block(bytes(32), bytes(4), 0)

    def test_the_key_is_the_first_32_bytes_of_the_phrase(self):
        self.assertEqual(KEY, b"Simulator Interface Packet GT7 v")
        self.assertEqual(len(KEY), 32)


def plain_packet(rpm=6000.0, alert=(6500, 7200), flags=0x0001, gear=0x43, speed=30.0, length=296):
    b = bytearray(length)
    struct.pack_into("<I", b, 0, MAGIC)
    struct.pack_into("<f", b, 0x3C, rpm)
    struct.pack_into("<f", b, 0x4C, speed)
    struct.pack_into("<hh", b, 0x88, *alert)
    struct.pack_into("<H", b, 0x8E, flags)
    b[0x90] = gear
    return bytes(b)


def encrypt(plain: bytes, iv1=0x12345678, mask=0xDEADBEAF) -> bytes:
    """What the console does: the iv sits in the clear at 0x40, and the packet is the stream xor the plain text. (The four
    bytes at 0x40 are part of the plain packet in the real thing too; here they are set to the iv before encrypting, and
    the iv is put back in the clear afterwards.)"""
    b = bytearray(plain)
    struct.pack_into("<I", b, 0x40, iv1)
    out = bytearray(salsa20_xor(KEY, nonce_for(iv1, mask), bytes(b)))
    struct.pack_into("<I", out, 0x40, iv1)
    return bytes(out)


class ThePacket(unittest.TestCase):
    def test_a_packet_encrypted_here_comes_back_the_same(self):
        plain = plain_packet()
        data = encrypt(plain)
        self.assertNotEqual(data[:0x3C], plain[:0x3C])
        got = decrypt_packet(data)
        self.assertIsNotNone(got)
        self.assertEqual(struct.unpack_from("<I", got, 0)[0], MAGIC)
        self.assertEqual(got[0x3C:0x40], plain[0x3C:0x40])

    def test_the_nonce_is_iv2_then_iv1(self):
        self.assertEqual(nonce_for(0x11223344), struct.pack("<II", 0x11223344 ^ 0xDEADBEAF, 0x11223344))

    def test_the_fields(self):
        p = parse_packet(encrypt(plain_packet(rpm=6123.5, alert=(6500, 7200), flags=0x0001 | 0x0020, gear=0x53, speed=25.0)))
        self.assertTrue(p["live"])
        self.assertAlmostEqual(p["rpm"], 6123.5, places=2)
        self.assertEqual((p["alert_min"], p["alert_max"]), (6500, 7200))
        self.assertEqual(p["gear"], 3)                       # (low 4 bits: the current gear; the 5 above is the suggested one)
        self.assertAlmostEqual(p["speed"], 90.0, places=3)
        self.assertTrue(p["limiter"])

    def test_the_flags(self):
        self.assertTrue(parse_packet(encrypt(plain_packet(flags=1)))["live"])
        self.assertFalse(parse_packet(encrypt(plain_packet(flags=0)))["live"])             # not on the track
        self.assertFalse(parse_packet(encrypt(plain_packet(flags=1 | 2)))["live"])         # paused
        self.assertFalse(parse_packet(encrypt(plain_packet(flags=1 | 4)))["live"])         # loading
        self.assertFalse(parse_packet(encrypt(plain_packet(flags=1)))["limiter"])

    def test_the_longer_variants_with_their_own_mask(self):
        for length, mask in ((316, 0xDEADBEEF), (344, 0x55FABB4F), (368, 0xDEADBEEF)):
            p = parse_packet(encrypt(plain_packet(length=length), mask=mask))
            self.assertIsNotNone(p, length)
            self.assertAlmostEqual(p["rpm"], 6000.0, places=2)

    def test_packets_that_are_not_gt7s_are_refused(self):
        self.assertIsNone(parse_packet(b""))
        self.assertIsNone(parse_packet(b"A"))
        self.assertIsNone(parse_packet(bytes(296)))
        self.assertIsNone(parse_packet(bytes(range(256)) * 2))
        self.assertIsNone(parse_packet(encrypt(plain_packet())[:100]))
        bad = bytearray(plain_packet())
        struct.pack_into("<I", bad, 0, 0x12345678)                               # (another game's magic, even if the cipher is right)
        self.assertIsNone(parse_packet(encrypt(bytes(bad))))
        self.assertIsNone(parse_packet(encrypt(plain_packet(rpm=float("nan")))))
        self.assertIsNone(parse_packet(encrypt(plain_packet(rpm=-5.0))))

    def test_the_sample_runs_the_bar_to_the_top_of_the_alert_window(self):
        peak = Peak()
        s = sample(parse_packet(encrypt(plain_packet(rpm=7200.0, alert=(6500, 7200)))), peak)
        self.assertEqual(s["rpm"], 1.0)
        self.assertTrue(s["limiter"])
        self.assertEqual((s["source"], s["game"]), ("sim", "Gran Turismo 7"))
        s = sample(parse_packet(encrypt(plain_packet(rpm=3600.0, alert=(6500, 7200)))), peak)
        self.assertAlmostEqual(s["rpm"], (0.5 - 0.3) / 0.7)
        self.assertFalse(s["limiter"])
        self.assertTrue(s["live"])

    def test_without_a_window_the_highest_revs_are_the_top_and_the_limiter_is_left_to_the_state(self):
        peak = Peak()
        s = sample(parse_packet(encrypt(plain_packet(rpm=8000.0, alert=(0, 0)))), peak)
        self.assertEqual(s["rpm"], 1.0)
        self.assertIsNone(s["limiter"])
        s = sample(parse_packet(encrypt(plain_packet(rpm=4000.0, alert=(0, 0)))), peak)
        self.assertAlmostEqual(s["rpm"], (0.5 - 0.3) / 0.7)


class TheAddress(unittest.TestCase):
    def test_private_addresses_pass(self):
        for a in ("192.168.1.20", "10.0.0.7", "10.200.3.4", "172.16.0.5", "172.31.255.254", " 192.168.0.12 "):
            self.assertEqual(valid_address(a), a.strip(), a)

    def test_everything_else_does_not(self):
        for a in ("", "   ", None, 5, "8.8.8.8", "1.1.1.1", "127.0.0.1", "169.254.1.1", "172.15.0.1", "172.32.0.1", "192.169.1.1",
                  "192.168.1.255", "192.168.1.0", "10.255.255.255", "192.168.1", "192.168.1.1.1", "192.168.1.256", "192.168.01.5",
                  "playstation.local", "192.168.1.20:80", "192.168.1.20/24", "::1", "fe80::1", "192.168.1.2 3", "0xC0A80114",
                  "224.0.0.1", "255.255.255.255", "0.0.0.0", "192.168.1.20\n192.168.1.21"):
            self.assertIsNone(valid_address(a), repr(a))


class FakeSocket:
    """A socket that hands out packets, remembers what is sent, and times out when it has nothing."""

    def __init__(self, packets=(), on_idle=None):
        self.packets = list(packets)
        self.sent = []
        self.timeout = None
        self.closed = False
        self.on_idle = on_idle

    def settimeout(self, t):
        self.timeout = t

    def sendto(self, data, addr):
        self.sent.append((data, addr))

    def recvfrom(self, n):
        if self.packets:
            return self.packets.pop(0)
        if self.on_idle:
            self.on_idle()
        raise TimeoutError()

    def close(self):
        self.closed = True


class IdleSocket(FakeSocket):
    """For a listener that runs in its own thread: with nothing to hand out it waits a little before it times
    out, as a real socket does. Without the wait the reader spins, and every other thread (the test's own)
    has to fight it for the interpreter."""

    def recvfrom(self, n):
        if not self.packets:
            time.sleep(0.02)
        return super().recvfrom(n)


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class TheHeartbeat(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.fed = []
        self.opened = []
        self.sock = FakeSocket()
        self.c = Gt7Client(self.fed.append, make_socket=lambda port: self.opened.append(port) or self.sock, clock=self.clock)

    def test_the_first_round_asks_at_once(self):
        self.c.step(self.sock, CONSOLE)
        self.assertEqual(self.sock.sent, [(b"A", (CONSOLE, 33739))])
        self.assertEqual((HEARTBEAT, SEND_PORT, RECV_PORT), (b"A", 33739, 33740))

    def test_then_once_every_few_seconds_and_not_more(self):
        self.c.step(self.sock, CONSOLE)
        for _ in range(20):
            self.clock.t += 0.2                         # (four seconds in all: no second heartbeat yet)
            self.c.step(self.sock, CONSOLE)
        self.assertEqual(len(self.sock.sent), 1)
        self.clock.t = 100.0 + HEARTBEAT_EVERY
        self.c.step(self.sock, CONSOLE)
        self.assertEqual(len(self.sock.sent), 2)
        self.clock.t += HEARTBEAT_EVERY - 0.1
        self.c.step(self.sock, CONSOLE)
        self.assertEqual(len(self.sock.sent), 2)
        self.clock.t += 0.2
        self.c.step(self.sock, CONSOLE)
        self.assertEqual(len(self.sock.sent), 3)
        self.assertTrue(all(s == (b"A", (CONSOLE, 33739)) for s in self.sock.sent))
        self.assertLess(HEARTBEAT_EVERY, 10)            # (the console wants one about every 16 seconds)

    def test_a_refused_heartbeat_keeps_the_socket_and_the_asking(self):
        """GT7 not running yet: Windows answers the heartbeat's "port unreachable" with a ConnectionResetError
        on the next read. That is no reason to drop the socket: the telemetry comes as soon as GT7 starts."""
        resets = [1]

        def reset():
            if resets:
                resets.pop()
                raise ConnectionResetError(10054, "refused")
        self.sock.on_idle = reset
        self.c.step(self.sock, CONSOLE)                 # (no exception: the round just ends)
        self.sock.packets = [(encrypt(plain_packet()), (CONSOLE, 33739))]
        self.c.step(self.sock, CONSOLE)
        self.assertEqual(len(self.fed), 1)
        self.assertFalse(self.sock.closed)

    def test_packets_from_the_console_are_fed_and_anyone_else_is_ignored(self):
        data = encrypt(plain_packet())
        self.sock.packets = [(data, ("192.168.1.99", 33739)), (data, (CONSOLE, 33739)), (b"junk", (CONSOLE, 33739))]
        for _ in range(3):
            self.c.step(self.sock, CONSOLE)
        self.assertEqual(len(self.fed), 1)
        self.assertEqual(self.c.ignored, 2)
        self.assertEqual(self.fed[0]["game"], "Gran Turismo 7")
        self.assertTrue(self.c.receiving(self.clock()))
        self.clock.t += 5
        self.assertFalse(self.c.receiving(self.clock()))

    def test_a_failing_send_does_not_stop_it(self):
        def boom(data, addr):
            raise OSError("network is down")
        self.sock.sendto = boom
        self.c.step(self.sock, CONSOLE)
        self.assertEqual(self.c.sent, 0)

    def test_serve_runs_until_stopped_and_sets_the_timeout(self):
        import threading
        stop = threading.Event()
        self.sock.on_idle = lambda: (setattr(self.clock, "t", self.clock.t + 2.0), stop.set() if len(self.sock.sent) >= 3 else None)
        self.c.serve(self.sock, CONSOLE, stop)
        self.assertEqual(self.sock.timeout, gt7.READ_WAIT)
        self.assertEqual(len(self.sock.sent), 3)

    def test_the_thread_binds_the_port_asks_and_closes(self):
        import time
        self.c.start(CONSOLE)
        deadline = time.time() + 3
        while not self.sock.sent and time.time() < deadline:
            time.sleep(0.005)
        self.c.stop()
        self.assertEqual(self.opened[:1], [33740])
        self.assertEqual(self.sock.sent[:1], [(b"A", (CONSOLE, 33739))])
        self.assertTrue(self.sock.closed)

    def test_an_address_that_is_not_private_starts_nothing(self):
        self.c.start("8.8.8.8")
        self.c.start("")
        self.assertEqual(self.opened, [])
        self.assertEqual(self.sock.sent, [])
        self.assertIsNone(self.c._thread)

    def test_a_busy_port_is_told_and_nothing_is_sent(self):
        import time

        def busy(port):
            raise OSError("in use")
        self.c.make_socket = busy
        with mock.patch.object(gt7, "RETRY", 0.01):
            self.c.start(CONSOLE)
            deadline = time.time() + 3
            while not self.c.problem and time.time() < deadline:
                time.sleep(0.005)
            problem = self.c.problem
            self.c.stop()
        self.assertEqual(problem, "Port 33740 is busy")
        self.assertEqual(self.c.problem, "")


class TheListener(unittest.TestCase):
    def test_a_packet_reaches_the_state_and_the_name_shows(self):
        clock = Clock()
        lis = RacingListener(clock=clock, make_socket=lambda port: None, gt7_socket=lambda port: FakeSocket())
        sock = FakeSocket([(encrypt(plain_packet(rpm=7000.0)), (CONSOLE, 33739))])
        lis.gt7.step(sock, CONSOLE)
        snap = lis.snapshot(clock())
        self.assertTrue(snap["inRace"])
        self.assertEqual(snap["game"], "Gran Turismo 7")
        self.assertEqual(lis.seen(), "Gran Turismo 7")
        self.assertGreater(snap["rpm"], 0.9)
        px = EFFECTS["game_racing"].render(0.0, 10, None, {}, {"racing": snap, "span": (0.0, 1.0, "front"), "fps": 60})
        self.assertEqual(len(px), 10)

    def test_a_pause_ends_the_race_for_the_lights(self):
        clock = Clock()
        lis = RacingListener(clock=clock, make_socket=lambda port: None, gt7_socket=lambda port: FakeSocket())
        sock = FakeSocket([(encrypt(plain_packet(flags=1)), (CONSOLE, 1)), (encrypt(plain_packet(flags=1 | 2)), (CONSOLE, 1))])
        lis.gt7.step(sock, CONSOLE)
        self.assertTrue(lis.in_race(clock()))
        lis.gt7.step(sock, CONSOLE)
        self.assertFalse(lis.in_race(clock()))

    def test_the_limiter_flash_comes_from_the_games_alert(self):
        s = RacingState()
        peak = Peak()
        s.feed(sample(parse_packet(encrypt(plain_packet(rpm=7300.0, alert=(6500, 7200)))), peak), 100.0)
        self.assertTrue(s.snapshot(100.0)["limiter"])
        s.feed(sample(parse_packet(encrypt(plain_packet(rpm=4000.0, alert=(6500, 7200)))), peak), 100.5)
        self.assertFalse(s.snapshot(100.5)["limiter"])

    def test_start_hands_the_address_on_and_stop_lets_go(self):
        lis = RacingListener(clock=Clock(), make_socket=lambda port: IdleSocket(), gt7_socket=lambda port: IdleSocket(),
                             sim_opener=lambda name: None)
        lis.start(gt7_address=CONSOLE)
        self.assertEqual(lis.gt7.address, CONSOLE)
        lis.stop()
        self.assertEqual(lis.gt7.address, "")
        lis.start()
        self.assertEqual(lis.gt7.address, "")
        lis.stop()


class TheSettings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.patches = [mock.patch.object(games, "find_rocket_league", return_value=None),
                        mock.patch.object(games, "find_cs2", return_value=None),
                        mock.patch.object(games, "find_dota2", return_value=None)]
        for p in self.patches:
            p.start()
        self.g = games.Games(Config(Path(self.tmp.name) / "config.json"), lambda: None)
        self.sockets = []
        self.g.racing.make_socket = lambda port: self.sockets.append(port) or IdleSocket()
        self.g.racing.gt7.make_socket = lambda port: self.sockets.append(port) or IdleSocket()
        self.g.racing.sim.opener = lambda name: None

    def tearDown(self):
        self.g.stop()
        for p in self.patches:
            p.stop()
        with self.g.config.lock:             # (a save that is still on its timer must not write into the folder as it goes)
            self.g.config.closed = True
        self.tmp.cleanup()

    def test_it_is_off_by_default(self):
        self.assertEqual(self.g.settings["racing"]["gt7_address"], "")
        self.assertEqual(self.g.racing_gt7(), "")
        self.assertEqual(self.g.describe()["racing"]["gt7Address"], "")

    def test_a_valid_address_is_kept_and_started_only_while_on(self):
        self.g.set_racing(False, 5300, 20777, None, CONSOLE)
        self.assertEqual(self.g.settings["racing"]["gt7_address"], CONSOLE)
        self.assertEqual(self.g.racing.gt7.address, "")
        self.g.set_racing(True, 5300, 20777, None, CONSOLE)
        self.assertEqual(self.g.racing.gt7.address, CONSOLE)
        self.assertEqual(self.g.describe()["racing"]["gt7Address"], CONSOLE)
        self.g.set_racing(False, 5300, 20777, None, CONSOLE)
        self.assertEqual(self.g.racing.gt7.address, "")

    def test_a_bad_address_is_refused_and_nothing_changes(self):
        for bad in ("8.8.8.8", "playstation", "192.168.1", "127.0.0.1"):
            with self.assertRaises(ValueError):
                self.g.set_racing(True, 5300, 20777, None, bad)
        self.assertEqual(self.g.settings["racing"].get("gt7_address", ""), "")
        self.assertEqual(self.g.racing.gt7.address, "")

    def test_no_address_given_keeps_the_one_set_and_an_empty_one_clears_it(self):
        self.g.set_racing(True, 5300, 20777, None, CONSOLE)
        self.g.set_racing(True, 5300, 20777)
        self.assertEqual(self.g.racing_gt7(), CONSOLE)
        self.g.set_racing(True, 5300, 20777, None, "")
        self.assertEqual(self.g.racing_gt7(), "")
        self.assertEqual(self.g.racing.gt7.address, "")

    def test_a_new_address_restarts_it(self):
        self.g.set_racing(True, 5300, 20777, None, CONSOLE)
        self.g.set_racing(True, 5300, 20777, None, "10.0.0.8")
        self.assertEqual(self.g.racing.gt7.address, "10.0.0.8")

    def test_a_stored_address_that_is_not_private_is_never_used(self):
        self.g.settings["racing"]["gt7_address"] = "8.8.8.8"
        self.assertEqual(self.g.racing_gt7(), "")

    def test_a_busy_port_shows_in_the_problem_line(self):
        self.g.settings["racing"]["on"] = True

        def busy(port):
            raise OSError("in use")
        self.g.racing.gt7.make_socket = busy
        with mock.patch.object(gt7, "RETRY", 0.01):
            self.g.racing.gt7.start(CONSOLE)
            import time
            deadline = time.time() + 3
            while not self.g.racing.gt7.problem and time.time() < deadline:
                time.sleep(0.005)
            problem = self.g.describe()["racing"]["problem"]
            self.g.racing.gt7.stop()
        self.assertIn("Port 33740 is busy", problem)

    def test_the_api_passes_it_on(self):
        from types import SimpleNamespace
        from glowstage.api import Api
        g = mock.Mock()
        api = Api(SimpleNamespace(manager=SimpleNamespace(games=g)))
        self.assertEqual(api.games_racing(True, 5300, 20777, 4444, CONSOLE), {"ok": True, "result": None})
        g.set_racing.assert_called_once_with(True, 5300, 20777, 4444, CONSOLE)


class TheSocket(unittest.TestCase):
    def test_the_real_default_binds_on_every_address_but_only_when_asked(self):
        bound = []

        class Sock:
            def __init__(self, *a):
                pass

            def bind(self, addr):
                bound.append(addr)

            def close(self):
                pass
        with mock.patch.object(gt7.socket, "socket", Sock):
            gt7._bind(33740)
        self.assertEqual(bound, [("0.0.0.0", 33740)])
        with mock.patch.object(gt7.socket, "socket", side_effect=AssertionError("a socket was made")):
            Gt7Client(lambda s: None)                  # (making the client opens nothing)
            RacingListener()


if __name__ == "__main__":
    unittest.main()
