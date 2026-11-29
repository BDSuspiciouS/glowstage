import socket
import unittest
from http.server import BaseHTTPRequestHandler
from unittest import mock

from glowstage.devices.net import QuickHTTPServer


class QuickServer(unittest.TestCase):
    """The phone remote and the game listeners start without asking the network for this PC's name."""

    def test_no_name_lookup(self):
        with mock.patch.object(socket, "getfqdn", side_effect=AssertionError("looked up the name")):
            server = QuickHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
        try:
            self.assertEqual(server.server_name, "127.0.0.1")
            self.assertGreater(server.server_port, 0)
        finally:
            server.server_close()

    def test_used_by_the_phone_remote_and_the_games(self):
        from glowstage import games, remote
        self.assertIs(remote.QuickHTTPServer, QuickHTTPServer)
        self.assertIs(games.QuickHTTPServer, QuickHTTPServer)


if __name__ == "__main__":
    unittest.main()
