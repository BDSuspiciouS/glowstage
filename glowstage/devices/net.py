"""Tiny HTTP/JSON helper (stdlib only) used by the network light drivers."""

from __future__ import annotations

import json
import select
import socket
import time
import urllib.error
import urllib.request


def local_ipv4s() -> list[str]:
    """This PC's own IPv4 addresses (not loopback or link-local): a broadcast or multicast search
    leaves through one network card only, so a search binds one socket to each of them."""
    ips: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith(("127.", "169.254.")))


def search_sockets(binds: list[str], broadcast: bool = False) -> list[socket.socket]:
    """One UDP socket per local address in `binds` ("" is the default interface); the ones that
    can't be opened are left out. Multicast leaves through the card of its address."""
    socks: list[socket.socket] = []
    for bind in binds:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if broadcast:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            sock.bind((bind, 0))
            if bind:
                try:   # multicast leaves through the card of the address (a broadcast does so by the bind)
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(bind))
                except OSError:
                    pass
        except OSError:
            sock.close()
            continue
        socks.append(sock)
    return socks


def udp_search(message: bytes, target: tuple[str, int], timeout: float, parse, spread: bool,
               broadcast: bool = False) -> list:
    """Send `message` to `target` and collect what `parse` makes of the answers (None: skip it)
    until `timeout`. With `spread` (a broadcast or multicast target) one socket per local address
    sends it, so lights behind a second network card answer too; a unicast target needs one."""
    out = []
    socks = search_sockets(["", *local_ipv4s()] if spread else [""], broadcast)
    try:
        for sock in socks:
            try:
                sock.sendto(message, target)
            except OSError:
                pass
        deadline = time.monotonic() + timeout
        while socks:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            try:
                ready = select.select(socks, [], [], left)[0]
            except (OSError, ValueError):
                break
            for sock in ready:
                try:
                    data, _ = sock.recvfrom(4096)
                except OSError:   # an ICMP "unreachable" for a unicast search: this socket is done
                    socks.remove(sock)
                    sock.close()
                    continue
                item = parse(data)
                if item is not None:
                    out.append(item)
    finally:
        for sock in socks:
            sock.close()
    return out


class HttpError(Exception):
    def __init__(self, status: int, message: str = ""):
        super().__init__(f"HTTP {status} {message}".strip())
        self.status = status


def http_json(method: str, url: str, payload=None, timeout: float = 3.0):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.reason) from None
    if not body:
        return None
    try:
        return json.loads(body)
    except ValueError:
        return None


class QuickHTTPServer(__import__("http.server").server.ThreadingHTTPServer):
    """ThreadingHTTPServer without looking up this PC's name when it starts. HTTPServer.server_bind
    asks the network for it (socket.getfqdn), and on a PC whose network is slow to answer that took
    five seconds, while the window waited for the phone remote to switch on. The name is only used
    in a header nobody here reads."""

    def server_bind(self):
        import socketserver
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = str(host), port

    # A thread per request, but not without end: a phone or a game asks one thing at a time, so a
    # flood of connections (someone on the same Wi-Fi) is closed at once instead of piling up threads.
    MAX_AT_ONCE = 64

    def process_request(self, request, client_address):
        import threading
        if not hasattr(self, "_slots"):
            self._slots = threading.BoundedSemaphore(self.MAX_AT_ONCE)
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()


def body_size(headers, limit: int) -> int | None:
    """The Content-Length of a request when it is a number from 0 to `limit`; None when it isn't
    (missing counts as 0). A negative one would make read() wait until the sender gives up."""
    text = str(headers.get("Content-Length") or "0").strip()
    if not text.isascii() or not text.isdigit():
        return None
    size = int(text)
    return size if size <= limit else None
