"""Rev lights for Gran Turismo 7 on a PlayStation 5 or 4 on the same network. The console sends its
telemetry only to a program that asks for it: Glowstage sends it a 1-byte "A" every few seconds (the
heartbeat, to the console's address, UDP port 33739) and the console then sends about 60 packets a second
to this PC, to UDP port 33740. Both only while the racing switch is on and an address is typed in Setup ->
Games; nothing is sent anywhere else, and the address must be a private one (10.x, 172.16 to 172.31, 192.168.x).
Packets that come from any other address than the console's are thrown away. racing.py owns the thread
(RacingListener) and feeds RacingState with what comes out, as simracing.py does for the sims.

---- The packet (the community's reverse engineering: Nenkai's PDTools SimulatorInterface, the gt7-udp notes) ----
296 bytes ("A"; the longer variants B 316, "~" 344 and C 368 add fields at the end and use another IV mask),
little-endian, encrypted with Salsa20:

    key   the first 32 bytes of b"Simulator Interface Packet GT7 ver 0.0"
    iv1   the u32 at offset 0x40 of the packet as received (the part of the packet that stays in the clear)
    iv2   iv1 ^ 0xDEADBEAF (A; 0xDEADBEEF for B and 0x55FABB4F for "~")     nonce = iv2 (4 bytes LE) + iv1 (4 bytes LE)

After decrypting, offset 0 holds the magic 0x47375330 ("0S7G"). Used:

    0x3C f32 engine rpm     0x88 s16 minAlertRPM   0x8A s16 maxAlertRPM (the window in which the game flashes its own rev alert)
    0x8E u16 flags: bit 0 car on track, bit 1 paused, bit 2 loading or processing, bit 3 in gear, bit 4 has turbo,
             bit 5 rev limit alert active, ...
    0x90 u8 gear: low 4 bits the current gear (0 when none), high 4 bits the suggested gear
    0x4C f32 speed (m/s)

How sure: the offsets and the flag bits agree between the PDTools source notes and the gt7-udp field list (sure); the
nibble order of the gear byte is the one the community dashboards use (fairly sure); nothing here has run against a
real console. The heartbeat every 5 seconds is well inside what the console needs (one every 1000 packets, about 16 s).
"""

from __future__ import annotations

import errno
import ipaddress
import logging
import math
import socket
import struct
import threading
import time
from typing import Callable

log = logging.getLogger(__name__)

SEND_PORT, RECV_PORT = 33739, 33740
HEARTBEAT_EVERY = 5.0        # seconds between heartbeats while the switch is on
READ_WAIT = 0.5              # seconds a read waits: heartbeats and the stop switch are looked at this often
RETRY = 5.0                  # seconds between tries to take the port when it is busy
RECV = 2048                  # bytes a read takes (the longest variant is 368)
HEARTBEAT = b"A"
GAME = "Gran Turismo 7"

KEY = b"Simulator Interface Packet GT7 ver 0.0"[:32]
MAGIC = 0x47375330
IV_MASKS = (0xDEADBEAF, 0xDEADBEEF, 0x55FABB4F)      # packet A, B and "~" (C): the first is the one tried first
IV_AT = 0x40
DECRYPT = 192                                        # bytes decrypted: three Salsa20 blocks cover every field used (up to 0x91)
MIN_PACKET = 0x91

RPM_AT, SPEED_AT, ALERT_MIN_AT, ALERT_MAX_AT, FLAGS_AT, GEAR_AT = 0x3C, 0x4C, 0x88, 0x8A, 0x8E, 0x90
F_ON_TRACK, F_PAUSED, F_LOADING, F_LIMIT_ALERT = 1, 2, 4, 32
BAR_FROM = 0.3               # the bar starts at 30 % of the top (idle isn't in the data), as in the other games without an idle


# ---- the address ---------------------------------------------------------------------------------

_PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]


def valid_address(text) -> str | None:
    """`text` as a private IPv4 address of a single device ("192.168.1.20"), or None. Never a name, never a public
    address, never a network or broadcast address: what the heartbeat goes to must be one console on your own network."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not text or len(text) > 15 or text.count(".") != 3:
        return None
    try:
        ip = ipaddress.IPv4Address(text)
    except ValueError:
        return None
    if str(ip) != text or not any(ip in net for net in _PRIVATE) or ip.packed[3] in (0, 255):
        return None
    return text


# ---- Salsa20 (Bernstein's cipher, 20 rounds, 256-bit key), in plain Python ----------------------------

_M = 0xFFFFFFFF
_SIGMA = b"expand 32-byte k"


def _rotl(v: int, n: int) -> int:
    return ((v << n) & _M) | (v >> (32 - n))


def quarterround(y0: int, y1: int, y2: int, y3: int) -> tuple[int, int, int, int]:
    y1 ^= _rotl((y0 + y3) & _M, 7)
    y2 ^= _rotl((y1 + y0) & _M, 9)
    y3 ^= _rotl((y2 + y1) & _M, 13)
    y0 ^= _rotl((y3 + y2) & _M, 18)
    return y0, y1, y2, y3


def salsa20_block(key: bytes, nonce: bytes, counter: int) -> bytes:
    """The 64 bytes of key stream for block `counter` (a 32-byte key, an 8-byte nonce)."""
    if len(key) != 32 or len(nonce) != 8:
        raise ValueError("Salsa20 wants a 32-byte key and an 8-byte nonce")
    c = struct.unpack("<4I", _SIGMA)
    k = struct.unpack("<8I", key)
    n = struct.unpack("<2I", nonce)
    ctr = (counter & _M, (counter >> 32) & _M)
    start = [c[0], k[0], k[1], k[2], k[3], c[1], n[0], n[1], ctr[0], ctr[1], c[2], k[4], k[5], k[6], k[7], c[3]]
    x = list(start)
    for _ in range(10):                                 # 10 double rounds = 20 rounds
        x[0], x[4], x[8], x[12] = quarterround(x[0], x[4], x[8], x[12])         # columns
        x[5], x[9], x[13], x[1] = quarterround(x[5], x[9], x[13], x[1])
        x[10], x[14], x[2], x[6] = quarterround(x[10], x[14], x[2], x[6])
        x[15], x[3], x[7], x[11] = quarterround(x[15], x[3], x[7], x[11])
        x[0], x[1], x[2], x[3] = quarterround(x[0], x[1], x[2], x[3])           # rows
        x[5], x[6], x[7], x[4] = quarterround(x[5], x[6], x[7], x[4])
        x[10], x[11], x[8], x[9] = quarterround(x[10], x[11], x[8], x[9])
        x[15], x[12], x[13], x[14] = quarterround(x[15], x[12], x[13], x[14])
    return struct.pack("<16I", *[(a + b) & _M for a, b in zip(x, start)])


def salsa20_xor(key: bytes, nonce: bytes, data: bytes, counter: int = 0) -> bytes:
    """`data` xor the key stream: encrypts and decrypts alike."""
    out = bytearray()
    for i in range(0, len(data), 64):
        block = salsa20_block(key, nonce, counter + i // 64)
        out += bytes(a ^ b for a, b in zip(data[i:i + 64], block))
    return bytes(out)


# ---- reading a packet -----------------------------------------------------------------------------

def nonce_for(iv1: int, mask: int = IV_MASKS[0]) -> bytes:
    return struct.pack("<II", (iv1 ^ mask) & _M, iv1 & _M)


def decrypt_packet(data: bytes) -> bytes | None:
    """The decrypted start of a packet (enough for every field used), or None when it isn't a GT7 packet: too short,
    or the magic isn't there after decrypting (a packet from something else, or from a variant with an unknown mask)."""
    if len(data) < MIN_PACKET + 1 or len(data) > 1024:
        return None
    iv1 = struct.unpack_from("<I", data, IV_AT)[0]
    head = data[:DECRYPT]
    for mask in IV_MASKS:
        plain = salsa20_xor(KEY, nonce_for(iv1, mask), head)
        if struct.unpack_from("<I", plain, 0)[0] == MAGIC:
            return plain
    return None


def parse_packet(data: bytes) -> dict | None:
    """One packet from the console, or None when it isn't one. Returns what simracing's samples hold, plus the
    window of the rev alert: {"live", "rpm" (real rpm), "alert_min", "alert_max", "gear", "speed" (km/h), "limiter"}."""
    plain = decrypt_packet(data)
    if plain is None:
        return None
    rpm, speed = struct.unpack_from("<f", plain, RPM_AT)[0], struct.unpack_from("<f", plain, SPEED_AT)[0]
    lo, hi = struct.unpack_from("<hh", plain, ALERT_MIN_AT)
    flags = struct.unpack_from("<H", plain, FLAGS_AT)[0]
    gear = plain[GEAR_AT] & 0x0F
    if not math.isfinite(rpm) or not 0 <= rpm <= 50_000:
        return None
    return {"live": bool(flags & F_ON_TRACK) and not flags & (F_PAUSED | F_LOADING), "rpm": float(rpm),
            "alert_min": max(0, lo), "alert_max": max(0, hi), "gear": gear if gear <= 12 else 0,
            "speed": float(speed) * 3.6 if math.isfinite(speed) and 0 <= speed < 400 else 0.0,
            "limiter": bool(flags & F_LIMIT_ALERT)}


class Peak:
    """The highest rpm seen, for a car that gives no alert window (an electric car, or a menu): the top of the bar then."""

    def __init__(self):
        self.value = 3000.0

    def see(self, rpm: float) -> float:
        self.value = max(self.value, rpm)
        return self.value


def sample(p: dict, peak: Peak) -> dict:
    """A parsed packet as the sample RacingState takes (source "sim"): the bar runs to the top of the alert window, and the
    limiter is the game's own alert (or the revs reaching the top of the window). Without a window the highest rpm seen
    is the top and the limiter is left to RacingState's own guess (None)."""
    seen = peak.see(p["rpm"])
    top = float(p["alert_max"])
    if not 1000 <= top <= 30000:
        top = seen
        limiter = None
    else:
        limiter = p["limiter"] or p["rpm"] >= top
    bar = max(0.0, min(1.0, (p["rpm"] / top - BAR_FROM) / (1 - BAR_FROM))) if p["rpm"] > 0 else 0.0
    return {"source": "sim", "game": GAME, "live": p["live"], "rpm": bar, "gear": p["gear"], "speed": p["speed"],
            "limiter": limiter, "caution": False, "chequered": False}


def oversize(e: OSError) -> bool:
    """Windows' answer to a datagram bigger than the read buffer (WSAEMSGSIZE): one odd or hostile packet, not a broken
    socket, so the read goes on (it would otherwise end the listening for a few seconds, again and again)."""
    return getattr(e, "winerror", None) == 10040 or e.errno == errno.EMSGSIZE


# ---- talking to the console -----------------------------------------------------------------------

def _bind(port: int):
    """The real thing: a UDP socket that takes packets from the network (the console is not on this PC)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind(("0.0.0.0", port))
    except OSError:
        sock.close()
        raise
    return sock


class Gt7Client:
    """Asks one console for its telemetry and hands what comes back to `feed(sample)`. `make_socket(port)` and `clock`
    are injectable, so tests never open a real port or send a byte. step() is one round: the heartbeat when it is
    due, then one read; run() repeats that until stopped."""

    def __init__(self, feed: Callable[[dict], None], make_socket: Callable[[int], object] | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.feed = feed
        self.make_socket = make_socket or _bind
        self.clock = clock
        self.address = ""
        self.problem = ""                       # why the port isn't open
        self.last = -1e9                        # when a packet from the console last came
        self.ignored = 0                        # packets from anywhere else or that aren't GT7's: for the tests
        self.sent = 0                           # heartbeats sent: for the tests
        self._beat = -1e9
        self._peak = Peak()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def receiving(self, now: float, within: float = 3.0) -> bool:
        return now - self.last < within

    def step(self, sock, address: str) -> None:
        now = self.clock()
        if now - self._beat >= HEARTBEAT_EVERY:
            self._beat = now
            try:
                sock.sendto(HEARTBEAT, (address, SEND_PORT))
                self.sent += 1
            except OSError as e:                # (no network for a moment: the next round tries again)
                log.debug("GT7 heartbeat failed: %s", e)
        try:
            data, addr = sock.recvfrom(RECV)
        except (TimeoutError, ConnectionResetError):
            # (ConnectionResetError: Windows' answer to a heartbeat the console refused, GT7 not running
            # yet. The socket is fine: keep it and keep asking, so the telemetry comes as soon as GT7 starts.)
            return
        except OSError as e:
            if not oversize(e):
                raise
            self.ignored += 1                   # (a packet too big for us: from anyone but the console)
            return
        if not addr or addr[0] != address:      # only the console we asked speaks to us
            self.ignored += 1
            return
        try:
            packet = parse_packet(data)
        except Exception:                       # (parsers don't raise; a surprise must not stop the listening)
            log.exception("GT7 packet failed")
            packet = None
        if packet is None:
            self.ignored += 1
            return
        self.last = self.clock()
        self.feed(sample(packet, self._peak))

    def serve(self, sock, address: str, stop: threading.Event) -> None:
        try:
            sock.settimeout(READ_WAIT)
        except (AttributeError, OSError):
            pass
        while not stop.is_set():
            try:
                self.step(sock, address)
            except OSError as e:                # closed under us (or broken)
                log.debug("GT7 socket ended: %s", e)
                break

    def start(self, address: str) -> None:
        """Asks the console at `address` (a valid private address) from now on; nothing happens for anything else."""
        self.stop()
        address = valid_address(address)
        if not address:
            return
        self.address = address
        self._stop = stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(address, stop), name="racing-gt7", daemon=True)
        self._thread.start()
        log.info("Game lighting: asking a Gran Turismo 7 console for its telemetry (port %s)", RECV_PORT)

    def stop(self) -> None:
        self._stop.set()
        t, self._thread = self._thread, None
        if t is not None and t is not threading.current_thread():
            t.join(2)
        self.address, self.problem, self.last, self._beat, self._peak = "", "", -1e9, -1e9, Peak()

    def _run(self, address: str, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                sock = self.make_socket(RECV_PORT)
            except OSError as e:
                if not self.problem:
                    log.warning("Racing games: port %s (Gran Turismo 7) isn't free: %s", RECV_PORT, e)
                self.problem = f"Port {RECV_PORT} is busy"
                stop.wait(RETRY)
                continue
            self.problem = ""
            try:
                self.serve(sock, address, stop)
            except Exception:
                log.exception("Gran Turismo 7 listener failed")
            finally:
                try:
                    sock.close()
                except OSError:
                    pass
            stop.wait(RETRY if not stop.is_set() else 0)
