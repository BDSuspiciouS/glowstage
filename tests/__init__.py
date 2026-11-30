"""Test package setup (one thing, for speed).

A server made with socketserver / http.server looks for a stop request only every half second (the
`poll_interval` of serve_forever()), so shutdown() waits up to half a second for it: every test that starts
and stops a server (the phone remote, the game listener, the many fake lights) paid that on its way out.
Inside the test run the check is every 50 ms. Glowstage itself is not touched: the half second stays what
it was there; and a test that asks for an even shorter interval gets that one.
"""

import socketserver

_serve_forever = socketserver.BaseServer.serve_forever


def _serve_forever_quickly(self, poll_interval: float = 0.5):
    return _serve_forever(self, min(poll_interval, 0.05))


socketserver.BaseServer.serve_forever = _serve_forever_quickly
