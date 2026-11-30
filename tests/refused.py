"""A port nobody listens on, that refuses at once.

On Windows a connection to a closed port on this PC is refused only after about two seconds (the system
sends the first request again twice before it gives up), and a test that checks what happens with a light
that isn't there waits those two seconds. The test still gets what it got before, a ConnectionRefusedError
(error 10061) from connect(), but at once: the fake only answers for the one port (and, when given, the
one address) the test asked for, for the length of that test; every other connection goes to the real thing.
"""

import errno
import socket
from unittest import mock

REFUSED = 10061     # WSAECONNREFUSED


def _matches(address, port, host) -> bool:
    if not (isinstance(address, tuple) and len(address) >= 2 and address[1] == port):
        return False
    if host is not None:
        return address[0] == host
    return address[0] in ("localhost", "::1", "") or str(address[0]).startswith("127.")


def refuse(case, port: int, host: str | None = None) -> None:
    """For the length of this test case, a connection to this port on this PC (on the one address `host`, if
    given, else on any local one) is refused at once."""
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def connect(sock, address):
        if _matches(address, port, host):
            raise ConnectionRefusedError(errno.ECONNREFUSED, "the connection was refused")
        return real_connect(sock, address)

    def connect_ex(sock, address):
        if _matches(address, port, host):
            return REFUSED
        return real_connect_ex(sock, address)

    for name, fake in (("connect", connect), ("connect_ex", connect_ex)):
        patch = mock.patch.object(socket.socket, name, fake)
        patch.start()
        case.addCleanup(patch.stop)


def closed_port(case) -> int:
    """A port nothing listens on (it was free a moment ago), refused at once for the length of this test."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    refuse(case, port)
    return port
