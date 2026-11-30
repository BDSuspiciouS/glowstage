"""Tiny HTTP/JSON helper (stdlib only) used by the network light drivers."""

from __future__ import annotations

import ipaddress
import json
import re
import select
import socket
import time
import urllib.error
import urllib.request

# ---- the address someone types for a light -----------------------------------------------------

_EXAMPLE = "type it like 192.168.1.40"
_SCHEME = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*)://")
_LABEL = re.compile(r"^[A-Za-z0-9_]([A-Za-z0-9_\-]{0,61}[A-Za-z0-9_])?$")


def _not_an_address() -> ValueError:
    return ValueError(f"That doesn't look like an address: {_EXAMPLE}")


def _port_number(text: str) -> int:
    if not (text.isascii() and text.isdigit()) or not 1 <= int(text) <= 65535:
        raise ValueError("The port must be a number from 1 to 65535")
    return int(text)


def parse_port(value, default: int) -> int:
    """A port sent on its own (not typed inside the address): `default` when it is empty, else a
    number from 1 to 65535."""
    text = str(value if value is not None else "").strip()
    return _port_number(text) if text else default


def parse_address(text, default_port: int, ipv6: bool = True) -> tuple[str, int]:
    """The (host, port) of an address as someone types it in "Add a light": 192.168.1.40, with a port
    (192.168.1.40:80), a name (my-strip.local), an IPv6 address (fe80::1 or [fe80::1]:80), with
    http:// or https:// in front, and with a slash and a path behind (the path is ignored). The host
    comes back without brackets and as typed (no case change), so an id built from it stays what it
    was. Raises ValueError with a plain message for what can't be an address. `ipv6=False` is for
    lights that are only reached over IPv4 (their streaming socket is IPv4): IPv6 is refused."""
    raw = str(text if text is not None else "").strip()
    if not raw:
        raise ValueError(f"Enter the address: {_EXAMPLE}")
    if any(ch.isspace() for ch in raw):
        raise ValueError(f"An address has no spaces in it: {_EXAMPLE}")
    scheme = _SCHEME.match(raw)
    if scheme:
        if scheme.group(1).lower() not in ("http", "https"):
            raise ValueError(f"Only http:// or https:// can start an address: {_EXAMPLE}")
        raw = raw[scheme.end():]
    for mark in "/?#":                       # a path (or query) behind the address is ignored
        raw = raw.split(mark, 1)[0]
    if not raw or "@" in raw or "\\" in raw:
        raise _not_an_address()

    port_text = ""
    if raw.startswith("["):                  # [fe80::1] or [fe80::1]:80
        host, close, rest = raw[1:].partition("]")
        if not close or ":" not in host or (rest and not (rest.startswith(":") and len(rest) > 1)):
            raise _not_an_address()
        port_text = rest[1:]
    elif raw.count(":") >= 2:                # fe80::1 (a bare IPv6 address has no port)
        host = raw
    else:
        host, colon, port_text = raw.partition(":")
        if colon and not port_text:
            raise _not_an_address()
    port = _port_number(port_text) if port_text else default_port

    if ":" in host:
        try:
            ipaddress.IPv6Address(host)
        except ValueError:
            raise _not_an_address() from None
        if not ipv6:
            raise ValueError(f"This light is reached over IPv4, so {_EXAMPLE}")
        return host, port

    host = host[:-1] if host.endswith(".") else host      # (one trailing dot)
    if not host or len(host) > 253:
        raise _not_an_address()
    if re.fullmatch(r"[0-9.]+", host):       # only digits and dots: it has to be a real IPv4 address
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            raise _not_an_address() from None
        return host, port
    if not all(_LABEL.match(label) for label in host.split(".")):
        raise _not_an_address()
    return host, port


def url_host(host: str) -> str:
    """`host` as it goes into a URL: an IPv6 address needs [brackets] (http://[fe80::1]:80/). A
    name, an IPv4 address and "host:port" (older saved lights) are left as they are."""
    host = str(host)
    if host.count(":") >= 2 and not host.startswith("["):
        return f"[{host}]"
    return host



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
