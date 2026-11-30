"""Fixes found reviewing the game integrations: a datagram that is too big, two racing games at once, a racing switch
flipped off and on, and a journal that says Infinity. No real port is opened and nothing is sent."""

import threading
import time
import unittest

from glowstage import elite, gt7
from glowstage.racing import RacingListener, RacingState
from tests.test_gt7 import CONSOLE, Clock, FakeSocket, encrypt, plain_packet
from tests.test_racing import LOCAL, forza


def too_big():
    return OSError(10040, "A message sent on a datagram socket was larger than the buffer", None, 10040)


class OneBigDatagram:
    """A socket whose first read fails the way Windows fails a datagram bigger than the buffer, then goes on."""

    def __init__(self, packets):
        self.packets, self.failed, self.closed = list(packets), False, False

    def settimeout(self, t):
        pass

    def sendto(self, data, addr):
        pass

    def recvfrom(self, n):
        if not self.failed:
            self.failed = True
            raise too_big()
        if self.packets:
            return self.packets.pop(0)
        if self.closed:
            raise OSError("closed")
        time.sleep(0.005)
        raise TimeoutError()

    def close(self):
        self.closed = True


class ABigDatagramIsSkipped(unittest.TestCase):
    def test_gt7_keeps_reading_after_one(self):
        fed = []
        client = gt7.Gt7Client(fed.append, clock=Clock())
        sock = OneBigDatagram([(encrypt(plain_packet()), (CONSOLE, 33739))])
        stop = threading.Event()
        t = threading.Thread(target=client.serve, args=(sock, CONSOLE, stop))
        t.start()
        deadline = time.time() + 3
        while not fed and time.time() < deadline:
            time.sleep(0.005)
        stop.set()
        t.join(3)
        self.assertEqual(len(fed), 1)                      # (the read did not end at the big one)
        self.assertEqual(client.ignored, 1)

    def test_the_racing_listener_keeps_reading_after_one(self):
        lis = RacingListener(clock=lambda: 100.0)
        sock = OneBigDatagram([(forza(311), LOCAL)])
        stop = threading.Event()
        t = threading.Thread(target=lis.serve, args=("forza", sock, stop))
        t.start()
        deadline = time.time() + 3
        while not lis.in_race(100.0) and time.time() < deadline:
            time.sleep(0.005)
        stop.set()
        t.join(3)
        self.assertTrue(lis.in_race(100.0))


class TwoRacingGamesAtOnce(unittest.TestCase):
    def sim(self, game, live, rpm=0.5):
        return {"source": "sim", "game": game, "live": live, "rpm": rpm, "gear": 3, "speed": 100.0, "limiter": None,
                "caution": False, "chequered": False}

    def test_a_paused_console_does_not_wipe_the_race_you_drive(self):
        s = RacingState()
        for i in range(10):                                # (iRacing at 30 a second, the console in its garage at 60)
            now = 100.0 + i * 0.03
            s.feed(self.sim("iRacing", True, 0.8), now)
            s.feed(self.sim("Gran Turismo 7", False), now + 0.01)
            snap = s.snapshot(now + 0.02)
            self.assertTrue(snap["inRace"])
            self.assertEqual(snap["game"], "iRacing")
            self.assertAlmostEqual(snap["rpm"], 0.8)

    def test_forza_in_a_menu_does_not_either(self):
        s = RacingState()
        s.feed(self.sim("iRacing", True, 0.8), 100.0)
        s.feed({"source": "forza", "format": "dash", "race_on": False, "rpm": 0.0, "max": 8000.0, "idle": 800.0}, 100.01)
        self.assertEqual(s.snapshot(100.02)["game"], "iRacing")
        self.assertTrue(s.snapshot(100.02)["inRace"])

    def test_the_same_game_pausing_still_ends_its_race(self):
        s = RacingState()
        s.feed(self.sim("iRacing", True), 100.0)
        s.feed(self.sim("iRacing", False), 100.1)
        self.assertFalse(s.snapshot(100.2)["inRace"])

    def test_a_game_you_start_driving_takes_over(self):
        s = RacingState()
        s.feed(self.sim("iRacing", True), 100.0)
        s.feed(self.sim("Gran Turismo 7", True, 0.3), 100.1)
        self.assertEqual(s.snapshot(100.2)["game"], "Gran Turismo 7")


class ASwitchFlippedOffAndOn(unittest.TestCase):
    def test_the_port_is_free_again_when_the_new_listener_binds(self):
        held = set()

        class Sock:
            """Holds its port until closed, and is slow to notice that it should stop (a read that waits)."""

            def __init__(self, port):
                if port in held:
                    raise OSError("port in use")
                held.add(port)
                self.port = port

            def settimeout(self, t):
                pass

            def recvfrom(self, n):
                time.sleep(0.3)
                raise TimeoutError()

            def close(self):
                held.discard(self.port)

        lis = RacingListener(make_socket=Sock, gt7_socket=lambda port: FakeSocket(), sim_opener=lambda name: None)
        lis.start()
        time.sleep(0.1)
        lis.stop()
        lis.start()                                        # (the switch went off and on again at once)
        time.sleep(0.2)
        problems = dict(lis.problems)
        lis.stop()
        for t in list(lis._retired):
            t.join(3)
        self.assertEqual(problems, {})


class AJournalThatSaysInfinity(unittest.TestCase):
    def test_a_status_with_infinity_is_taken_not_thrown(self):
        data = elite.parse_status('{"Flags": 16777216, "GuiFocus": Infinity, "Fuel": {"FuelMain": NaN}}')
        self.assertIsNotNone(data)
        state = elite.EliteState()
        state.feed_status(data, 10.0)                      # (used to raise OverflowError out of the reader's step)
        self.assertTrue(state.seen)
        self.assertEqual(state.gui, 0)

    def test_a_hull_that_says_nan_changes_nothing(self):
        state = elite.EliteState()
        state.feed_line('{"event": "HullDamage", "Health": NaN}', 10.0)
        self.assertEqual(state.hull, 1.0)


if __name__ == "__main__":
    unittest.main()
