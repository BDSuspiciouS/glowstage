"""Test package setup: two things, one for speed and one for privacy.

Speed: a server made with socketserver / http.server looks for a stop request only every half second (the
`poll_interval` of serve_forever()), so shutdown() waits up to half a second for it: every test that starts
and stops a server (the phone remote, the game listener, the many fake lights) paid that on its way out.
Inside the test run the check is every 50 ms. Glowstage itself is not touched: the half second stays what
it was there; and a test that asks for an even shorter interval gets that one.

Privacy: no test ever listens to this PC's microphone or to the sound it plays. The `soundcard` package
(how Glowstage reaches the microphones and the speakers' loopback) is replaced for the whole run by a
stand-in: it lists one pretend microphone and one pretend speaker, and recording from or playing to
either of them raises at once. A test that wants sound hands in its own source (as the sound alert and
clap tests do); one that would have started the real listening thread by accident now gets an error in
that thread instead of the room's sound.
"""

import socketserver
import sys
import types

_serve_forever = socketserver.BaseServer.serve_forever


def _serve_forever_quickly(self, poll_interval: float = 0.5):
    return _serve_forever(self, min(poll_interval, 0.05))


socketserver.BaseServer.serve_forever = _serve_forever_quickly


class _PretendDevice:
    def __init__(self, kind: str):
        self.id = f"test-{kind}"
        self.name = f"Test {kind}"
        self.isloopback = False
        self.channels = 2

    def recorder(self, *args, **kwargs):
        raise RuntimeError("tests never record from a real device: hand the code a source of your own")

    def player(self, *args, **kwargs):
        raise RuntimeError("tests never play to a real device")


def _pretend_soundcard() -> types.ModuleType:
    sc = types.ModuleType("soundcard")
    sc.all_microphones = lambda *a, **k: [_PretendDevice("microphone")]
    sc.default_microphone = lambda *a, **k: _PretendDevice("microphone")
    sc.get_microphone = lambda *a, **k: _PretendDevice("microphone")
    sc.all_speakers = lambda *a, **k: [_PretendDevice("speaker")]
    sc.default_speaker = lambda *a, **k: _PretendDevice("speaker")
    sc.get_speaker = lambda *a, **k: _PretendDevice("speaker")
    return sc


sys.modules["soundcard"] = _pretend_soundcard()
