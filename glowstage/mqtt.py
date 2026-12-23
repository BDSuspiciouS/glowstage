"""Your lights in Home Assistant, through MQTT (Setup → Home Assistant (MQTT)).

Many Home Assistant setups run an MQTT broker (the Mosquitto add-on). With MQTT discovery Glowstage
shows up there as a device whose lights are ordinary lights: on and off, brightness, color, and
Glowstage's looks as "effects". The RGB inside the PC then works in automations, dashboards and
voice assistants. (The other direction, Glowstage driving Home Assistant's lights, is
devices/homeassistant.py; plain links Home Assistant can call are in remote.py.)

Off until you switch it on. There is no MQTT package in Glowstage, so the small part of MQTT 3.1.1
that is needed is written out here with the standard library: CONNECT with a last will, CONNACK,
PUBLISH (QoS 0 and 1), SUBSCRIBE, PINGREQ and DISCONNECT, plain TCP or TLS. A packet that can't be
right (or is too big) ends the connection, never the app, and the client connects again with a
growing wait.

What is published (<base> is "glowstage/<PC name>" unless you choose another):
  <base>/status                       "online" / "offline" (retained; "offline" is also the last will)
  homeassistant/light/<id>/config     the discovery of one light (retained; emptied when the light goes)
  <base>/light/<id>/state             that light's state as JSON (retained, a few times a second at most)
  <base>/light/<id>/set               where Home Assistant's commands arrive (<id> is "all" for all lights)
  homeassistant/select/.../config     the Preset entity (retained; emptied when there are no presets)
  homeassistant/switch/.../config     the Light show entity (retained)
  homeassistant/button/.../config     the All off and All on buttons (retained)
  homeassistant/binary_sensor/.../config, homeassistant/sensor/.../config
                                      the signals below (retained; emptied when their setting goes off)
  <base>/control/busy/state           "ON" while you are busy (said, or on a call), else "OFF" (retained)
  <base>/control/busy/set             "ON" or "OFF" (busy.py: busy until you say you're free, or free)
  <base>/signal/<key>/state           what a signal says (retained, sent only when it changes; "None": not known)
  <base>/control/preset/state         the preset the lights show now, or "None" (retained)
  <base>/control/preset/set           a preset's name, from Home Assistant's Preset entity
  <base>/control/show/state           "ON" while the light show runs, else "OFF" (retained)
  <base>/control/show/set             "ON" or "OFF"
  <base>/control/all_off/set          "PRESS" (the All off button)
  <base>/control/all_on/set           "PRESS" (the All on button)
  <base>/control/focus/state|set      "ON" while the focus timer runs, else "OFF" / "ON" or "OFF" (starts it with your last choice, or stops it)
  <base>/control/countdown_start/set  a whole number of minutes, 1 to 180 (the "Start a countdown" number: starts one)
  <base>/control/countdown_done/set   "PRESS" (the Countdown done button)
  <base>/control/sleep_start/set      a whole number of minutes, 1 to 240 (the "Start the sleep timer" number)
  <base>/control/sleep_cancel/set     "PRESS" (the Cancel the sleep timer button)
  <base>/timer/<key>/state            when a timer ends, as a timestamp (retained, sent only when it changes; "None": no timer)

A command that names one light is a change by hand on that light, like its row on the phone: it
reaches the light even when you leave it alone. The "All lights" entity goes the way of the tray's
"all on": the lights you leave alone stay as they are.

Next to the lights the same device has a Preset entity (pick one of your presets, in the order the app
shows them: it is applied the way picking it on Home does, and the list follows when you add, rename,
reorder or delete presets), a Light show switch (on and off start and stop the light show like its
button in the window) and the buttons All off and All on, which do what the tray's "All lights off" and
"All lights on" do: the lights you leave alone stay as they are. A preset name that isn't one of yours,
or anything else that isn't a command, does nothing.

The same device also tells Home Assistant what Glowstage sees, for its automations. Each one exists only while
its setting is on and is removed again when it goes off: "Glowstage busy" (a switch: on is busy until you say
you're free, a busy because of a call shows too; with no light or key chosen for busy it can't be set: the
log says why and the switch stays off), "Internet down" (netwatch.py), "Rain on the way" and "Rain expected
at" (rainwatch.py), "Plugged in", "Battery" and "Battery low" (battery.py, only on a PC with a battery),
"Microphone muted" (micmute.py) and "Idle dimmed" (idledim.py). The modules that know these know nothing of
MQTT: they say "my state changed" through the manager (signals.announce), and this file reads them and
publishes what is different. What a signal can't tell right now (still checking, no forecast) shows as unknown.

The timers are on the device too, always (they have no setting to switch on). Countdown (countdown.py): "Countdown
ends at" (a timestamp: the soonest one that runs, unknown when none), "Countdown ringing" (on until you press Done),
a "Countdown done" button and a "Start a countdown (minutes)" number from 1 to 180: setting it starts a countdown,
which is what an automation does with number.set_value (a button per length would only give the few lengths
someone thought of). Focus timer (focus.py): a "Focus timer" sensor (work, break or idle), "Focus phase ends at"
and a "Focus timer" switch (on starts it the way the tray does, with your last choice; off stops it). Sleep timer
(timer.py): "Lights off at", a "Cancel the sleep timer" button and a "Start the sleep timer (minutes)" number from
1 to 240. Home Assistant gets the moment a timer ends, not a ticking time that is left: it can count down by
itself, and nothing is sent each second. The timers say "something changed" the way they always did (the
manager's _changed) and know nothing of MQTT either.

The password is kept protected for this Windows user (obs.py's DPAPI helpers), never as text in
config.json, never shown back and never in the log or the problem report."""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import re
import socket
import ssl
import threading
import time

from . import effects
from .colors import hex_to_rgb
from .obs import PASSWORD_MAX, protect, unprotect
from .remote import LOOKS

log = logging.getLogger(__name__)

DEFAULT_PORT = 1883
KEEPALIVE = 30                   # seconds: the broker hears from us at least this often
CONNECT_TIMEOUT = 5.0
READ_TIMEOUT = 0.5               # how often a quiet connection looks whether it should end
DRAIN = 0.5                      # seconds a closing connection reads what the broker still says, so it isn't reset
MAX_PACKET = 64 << 10            # what the broker may send us: commands are tiny, anything bigger isn't one
RETRY, RETRY_MAX = 2.0, 60.0     # seconds before the next try, doubling up to the maximum
REFUSED_RETRY = 30.0             # after "wrong password": the same one won't suddenly work (a new one wakes us)
STATE_GAP = 0.4                  # seconds between two states of one light (a look must not be sent every frame)
COALESCE = 0.1                   # changes that follow each other this fast are sent as one
DISCOVERY = "homeassistant"
BIRTH = DISCOVERY + "/status"    # Home Assistant says "online" here when it starts: then discovery is sent again
LOOK_IDS = tuple(i for i, _ in LOOKS)
COMMAND_MAX = 256                # bytes: a command on the control topics is a preset's name, ON, OFF or PRESS
LIGHT_COMMAND_MAX = 1024         # bytes: a light's command is a short JSON object (state, brightness, color, effect)
SEGMENT_MAX = 60                 # the longest topic level a light's id may make
CONTROLS = ("preset", "show", "busy", "all_off", "all_on", "focus", "countdown_start", "countdown_done", "sleep_start",
            "sleep_cancel")      # the entities next to the lights, as topic levels
CONTROL_DOMAIN = {"preset": "select", "show": "switch", "busy": "switch", "all_off": "button", "all_on": "button",
                  "focus": "switch", "countdown_start": "number", "countdown_done": "button", "sleep_start": "number",
                  "sleep_cancel": "button"}
TIMERS = ("countdown_end", "countdown_ringing", "focus_phase", "focus_end", "sleep_end")     # what the timers tell Home Assistant (read only)
TIMER_DOMAIN = {"countdown_end": "sensor", "countdown_ringing": "binary_sensor", "focus_phase": "sensor",
                "focus_end": "sensor", "sleep_end": "sensor"}
TIMER_MINUTES = {"countdown_start": (1, 180), "sleep_start": (1, 240)}      # what the two number entities take
STAMP_SLACK = 2.0                # seconds: a countdown's end that moves less than this is the same end, only measured again
SIGNALS = ("net_down", "rain", "rain_at", "plugged", "battery_level", "battery_low", "mic_muted", "idle_dimmed")   # what Glowstage tells Home Assistant (read only)
SIGNAL_DOMAIN = {"net_down": "binary_sensor", "rain": "binary_sensor", "rain_at": "sensor", "plugged": "binary_sensor",
                 "battery_level": "sensor", "battery_low": "binary_sensor", "mic_muted": "binary_sensor",
                 "idle_dimmed": "binary_sensor"}
UNKNOWN = "None"                 # what a state topic says when Glowstage doesn't know (Home Assistant shows "unknown")

CONNECT, CONNACK, PUBLISH, PUBACK, SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT = 1, 2, 3, 4, 8, 9, 12, 13, 14


class MqttError(Exception):
    """The broker (or whatever sits on the port) didn't talk MQTT the way it should."""


class Refused(MqttError):
    def __init__(self, code: int):
        super().__init__(f"the broker refused the connection ({code})")
        self.code = code


# ---- the packets --------------------------------------------------------------------------------

def encode_length(n: int) -> bytes:
    """The "remaining length" of a packet: 7 bits at a time, the top bit says another byte follows."""
    if not 0 <= n <= 268435455:
        raise ValueError("A packet can't be that long")
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def decode_length(buf, at: int = 0):
    """(length, bytes used) for the remaining length that starts at `at`, None while it isn't all
    there yet. More than four bytes can't be right (MqttError)."""
    value, mult = 0, 1
    for i in range(4):
        if at + i >= len(buf):
            return None
        byte = buf[at + i]
        value += (byte & 0x7F) * mult
        if not byte & 0x80:
            return value, i + 1
        mult *= 128
    raise MqttError("A packet length that can't be right")


def encode_string(text: str) -> bytes:
    data = text.encode("utf-8")
    if len(data) > 65535:
        raise ValueError("That text is too long for MQTT")
    return len(data).to_bytes(2, "big") + data


def decode_string(buf, at: int = 0):
    """(text, bytes used) for the length-prefixed string at `at`. MqttError when it doesn't fit."""
    if len(buf) < at + 2:
        raise MqttError("A string that stops short")
    n = int.from_bytes(buf[at:at + 2], "big")
    if len(buf) < at + 2 + n:
        raise MqttError("A string that stops short")
    try:
        return bytes(buf[at + 2:at + 2 + n]).decode("utf-8"), 2 + n
    except UnicodeDecodeError:
        raise MqttError("A string that isn't text") from None


def packet(kind: int, flags: int, body: bytes = b"") -> bytes:
    return bytes([(kind << 4) | flags]) + encode_length(len(body)) + body


def parse_packet(buf, max_size: int = MAX_PACKET):
    """(kind, flags, body, bytes used) for the first packet in `buf`, None while it isn't all there
    yet. A packet that is too big raises MqttError."""
    if len(buf) < 2:
        return None
    got = decode_length(buf, 1)
    if got is None:
        return None
    n, used = got
    if n > max_size:
        raise MqttError("A packet that is too big")
    end = 1 + used + n
    if len(buf) < end:
        return None
    return buf[0] >> 4, buf[0] & 0x0F, bytes(buf[1 + used:end]), end


def connect_packet(client_id: str, keepalive: int = KEEPALIVE, user: str = "", password: str = "",
                   will: tuple[str, bytes, bool] | None = None) -> bytes:
    """CONNECT (protocol level 4 = MQTT 3.1.1). `will`: (topic, payload, retain), sent with QoS 1."""
    flags = 0x02                                  # (a clean session)
    body = encode_string("MQTT") + bytes([4]) + b""
    payload = encode_string(client_id)
    if will:
        flags |= 0x04 | 0x08 | (0x20 if will[2] else 0)
        payload += encode_string(will[0]) + len(will[1]).to_bytes(2, "big") + will[1]
    if user:
        flags |= 0x80
        payload += encode_string(user)
        if password:
            flags |= 0x40
            payload += encode_string(password)
    return packet(CONNECT, 0, body + bytes([flags]) + keepalive.to_bytes(2, "big") + payload)


def publish_packet(topic: str, payload: bytes, qos: int = 0, retain: bool = False, pid: int = 0) -> bytes:
    if qos not in (0, 1):
        raise ValueError("QoS is 0 or 1")
    body = encode_string(topic) + (pid.to_bytes(2, "big") if qos else b"") + payload
    return packet(PUBLISH, (qos << 1) | int(retain), body)


def parse_publish(flags: int, body: bytes):
    """(topic, payload, qos, retain, packet id) of a PUBLISH. QoS 2 or a missing id raises MqttError."""
    qos = (flags >> 1) & 3
    if qos == 3 or qos == 2:
        raise MqttError("QoS 2 isn't used here")
    topic, at = decode_string(body)
    pid = 0
    if qos:
        if len(body) < at + 2:
            raise MqttError("A PUBLISH without its id")
        pid, at = int.from_bytes(body[at:at + 2], "big"), at + 2
    return topic, body[at:], qos, bool(flags & 1), pid


def puback_packet(pid: int) -> bytes:
    return packet(PUBACK, 0, pid.to_bytes(2, "big"))


def subscribe_packet(pid: int, topics: list[tuple[str, int]]) -> bytes:
    return packet(SUBSCRIBE, 2, pid.to_bytes(2, "big") + b"".join(encode_string(t) + bytes([q]) for t, q in topics))


def pingreq_packet() -> bytes:
    return packet(PINGREQ, 0)


def disconnect_packet() -> bytes:
    return packet(DISCONNECT, 0)


# ---- the client ---------------------------------------------------------------------------------

def _connect(host: str, port: int, tls: bool):
    sock = socket.create_connection((host, port), timeout=CONNECT_TIMEOUT)
    if tls:
        try:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        except Exception:
            sock.close()
            raise
    return sock


def _handshake(sock, params: dict) -> bytes:
    """CONNECT and CONNACK. Refused when the broker says no. What came in together with its answer (the
    first messages can share a network packet with it): the session reads that first."""
    sock.settimeout(CONNECT_TIMEOUT)
    sock.sendall(connect_packet(params["client_id"], params.get("keepalive", KEEPALIVE), params.get("user", ""),
                                params.get("password", ""), params.get("will")))
    buf = bytearray()
    while True:
        got = parse_packet(buf, 64)
        if got:
            kind, _, body, used = got
            if kind != CONNACK or len(body) != 2:
                raise MqttError("The broker didn't answer the way MQTT does")
            if body[1] != 0:
                raise Refused(body[1])
            return bytes(buf[used:])
        chunk = sock.recv(4096)
        if not chunk:
            raise MqttError("The connection ended before the broker answered")
        buf += chunk


def _drain(sock, limit: float | None = None) -> None:
    """Read what the broker still sends (acks) until it closes its side, for at most DRAIN seconds. On
    Windows a socket closed with unread data in it is reset, and a reset can make the broker drop the
    last things we sent (the emptied configs, "offline") before it reads them."""
    end = time.monotonic() + (DRAIN if limit is None else limit)
    try:
        while time.monotonic() < end:
            sock.settimeout(max(0.01, min(0.2, end - time.monotonic())))
            try:
                if not sock.recv(65536):
                    return
            except (TimeoutError, socket.timeout):
                continue
    except OSError:
        pass


class MqttClient:
    """One broker, one thread: connects, says hello (with a last will), calls `on_connect()`, hands
    every PUBLISH it hears to `on_message(topic, payload)`, keeps the connection alive, and connects
    again when it drops. `connect(host, port, tls)` makes the socket: tests give it their own.

    `on_status(status)` hears "connecting", "connected", "refused", "unreachable" or "tls" (the
    broker's certificate isn't trusted)."""

    def __init__(self, params: dict, on_connect=None, on_message=None, on_status=None, connect=None,
                 retry: float = RETRY, retry_max: float = RETRY_MAX, refused_retry: float = REFUSED_RETRY,
                 retained=None):
        self.params = params            # host, port, tls, client_id, user, password, will, keepalive
        self.on_connect = on_connect or (lambda: None)
        self.on_message = on_message or (lambda topic, payload: None)
        self.retained = retained or (lambda topic: True)    # which topics a retained message may come in on
        self.on_status = on_status or (lambda status: None)
        self._connect = connect or _connect
        self._retry, self._retry_max, self._refused_retry = retry, retry_max, refused_retry
        self._send_lock = threading.Lock()
        self._sock = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._next_id = 0
        self.connected = False
        self.unacked: set[int] = set()  # the QoS 1 ids the broker hasn't answered yet

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="mqtt", daemon=True)
            self._thread.start()

    def stop(self, wait: float = 2.0) -> None:
        self._stop.set()
        with self._send_lock:
            sock = self._sock
            if sock is not None:
                try:
                    sock.sendall(disconnect_packet())
                except OSError:
                    pass
        t = self._thread
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_WR)       # (what we sent still arrives: a plain close with unread data can reset it)
            except OSError:
                pass
            if t is not None and t is not threading.current_thread() and t.is_alive():
                t.join(DRAIN + READ_TIMEOUT + 0.5)  # (the thread reads what the broker still says, then closes: no reset)
            try:
                sock.close()            # (if the thread didn't get to it: wakes it out of its read at once)
            except OSError:
                pass
        if t is not None and t is not threading.current_thread():
            t.join(wait)

    def _id(self) -> int:
        self._next_id = self._next_id % 65535 + 1
        return self._next_id

    def _send(self, data: bytes) -> bool:
        with self._send_lock:
            if self._sock is None or not self.connected:
                return False
            try:
                self._sock.sendall(data)
                self._last_send = time.monotonic()
                return True
            except OSError:
                return False

    def publish(self, topic: str, payload, qos: int = 0, retain: bool = False) -> bool:
        """False when there's no connection (nothing is kept for later: what matters is sent again
        when the connection is back)."""
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        pid = self._id() if qos else 0
        ok = self._send(publish_packet(topic, payload, qos, retain, pid))
        if ok and qos:
            self.unacked.add(pid)
        return ok

    def subscribe(self, topics: list[str], qos: int = 0) -> bool:
        return self._send(subscribe_packet(self._id(), [(t, qos) for t in topics]))

    def _run(self) -> None:
        wait = self._retry
        while not self._stop.is_set():
            status = "unreachable"
            started = time.monotonic()
            try:
                self.on_status("connecting")
                self._session()
                wait = self._retry                    # (it worked for a while: start the waits over)
                status = "unreachable"
            except Refused as e:
                log.debug("MQTT: %s", e)
                status, wait = "refused", self._refused_retry
            except ssl.SSLError as e:
                log.debug("MQTT: %s", e)
                status = "tls"
            except (OSError, MqttError, ValueError) as e:
                log.debug("MQTT: %s", e)
            except Exception:
                log.exception("MQTT client failed")
            self.connected = False
            self.unacked.clear()
            if self._stop.is_set():
                break
            self.on_status(status)
            if time.monotonic() - started > 30:
                wait = self._retry
            self._stop.wait(wait)
            if status != "refused":
                wait = min(self._retry_max, wait * 2)
        self.on_status("stopped")

    def _session(self) -> None:
        p = self.params
        sock = self._connect(p["host"], p["port"], bool(p.get("tls")))
        try:
            buf = bytearray(_handshake(sock, p))
            sock.settimeout(READ_TIMEOUT)
            keepalive = p.get("keepalive", KEEPALIVE)
            with self._send_lock:
                self._sock, self.connected = sock, True
                self._last_send = time.monotonic()
            self.on_status("connected")
            self.on_connect()
            last_heard, pinged = time.monotonic(), 0.0
            self._take(buf)
            while not self._stop.is_set():
                now = time.monotonic()
                if now - last_heard > keepalive * 1.5:
                    raise MqttError("The broker went quiet")
                if now - self._last_send >= keepalive / 2 and now - pinged >= keepalive / 2:
                    pinged = now
                    self._send(pingreq_packet())
                try:
                    chunk = sock.recv(65536)
                except (TimeoutError, socket.timeout):
                    continue
                if not chunk:
                    raise MqttError("The connection ended")
                buf += chunk
                last_heard = time.monotonic()
                self._take(buf)
        finally:
            with self._send_lock:
                self._sock, self.connected = None, False
            if self._stop.is_set():
                _drain(sock)
            try:
                sock.close()
            except OSError:
                pass

    def _take(self, buf: bytearray) -> None:
        """Handle every whole packet in `buf`; the start of the next one stays in it."""
        while (got := parse_packet(buf)) is not None:
            kind, flags, body, used = got
            del buf[:used]
            self._handle(kind, flags, body)

    def _handle(self, kind: int, flags: int, body: bytes) -> None:
        if kind == PUBLISH:
            topic, payload, qos, retain, pid = parse_publish(flags, body)
            if qos:
                self._send(puback_packet(pid))
            if retain and not self.retained(topic):
                return              # (an old message the broker kept: not a command made now)
            try:
                self.on_message(topic, payload)
            except Exception:
                log.exception("MQTT: a message couldn't be handled")      # (a bad message never ends the connection)
        elif kind == PUBACK and len(body) == 2:
            self.unacked.discard(int.from_bytes(body, "big"))
        elif kind in (SUBACK, PINGRESP):
            pass
        elif kind in (CONNACK, CONNECT, SUBSCRIBE, PINGREQ, DISCONNECT):
            raise MqttError("A packet a broker doesn't send")
        # (anything else, like UNSUBACK or the QoS 2 steps, is not for us and not worth ending the connection)


def check(connect, host: str, port: int, tls: bool, params: dict) -> tuple[bool, str]:
    """One try at a connection, for the Test button: (worked, what to tell you). Publishes nothing."""
    try:
        sock = connect(host, port, tls)
    except ssl.SSLError:
        return False, STATUS_TEXT["tls"]
    except (OSError, ValueError):
        return False, STATUS_TEXT["unreachable"]
    try:
        _handshake(sock, params)
        try:
            sock.sendall(disconnect_packet())
        except OSError:
            pass
        return True, "The broker answered and accepted Glowstage"
    except Refused:
        return False, STATUS_TEXT["refused"]
    except ssl.SSLError:
        return False, STATUS_TEXT["tls"]
    except (OSError, MqttError):
        return False, "That isn't an MQTT broker"
    finally:
        try:
            sock.close()
        except OSError:
            pass


STATUS_TEXT = {
    "connected": "Connected to the broker",
    "connecting": "Connecting to the broker…",
    "refused": "The broker didn't accept the username or password",
    "unreachable": "Can't reach the broker",
    "tls": "The broker's certificate isn't trusted",
    "nohost": "Type the broker's address first",
    "off": "",
    "stopped": "",
}


# ---- names and topics -----------------------------------------------------------------------------

def pc_name() -> str:
    return socket.gethostname() or "pc"


def clean(text: str) -> str:
    """Letters, digits, "_" and "-" only (what a discovery topic allows)."""
    return re.sub(r"[^a-z0-9_-]+", "_", text.lower()).strip("_")


def short(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


def safe_id(dev_id: str) -> str:
    """A light's id as one topic level: cleaned up, with a short hash when that changed something (two
    different ids must stay different) and always for "all", which is the All lights entity. An id too long
    for a topic level gets the hash too: cut off at the end alone, two long ids that start alike would meet."""
    base = clean(dev_id)
    if not base or base != dev_id or base == "all" or base in ("control_" + k for k in CONTROLS) or len(base) > SEGMENT_MAX:
        base = (base or "light")[:40] + "_" + short(dev_id)[:6]
    return base[:SEGMENT_MAX]


def default_base(pc: str) -> str:
    return "glowstage/" + (re.sub(r"[/+#\s]+", "-", pc).strip("-") or "pc")


def effect_names() -> dict[str, str]:
    """The looks Home Assistant gets, by name (what the phone offers: remote.LOOKS), name -> id."""
    return {effects.EFFECTS[i].name: i for i in LOOK_IDS if i in effects.EFFECTS}


def find_effect(text) -> str | None:
    """The look called `text` (its name or its id, in any case), as an id; None when it isn't one of them."""
    if not isinstance(text, str):
        return None
    want = text.strip().casefold()
    for name, i in effect_names().items():
        if want in (name.casefold(), i):
            return i
    return None


def has_color(dev) -> bool:
    """False for a light that only dims (a white Hue bulb, a Home Assistant light without color): Home
    Assistant must not offer it a color picker or looks. A light that doesn't say is taken as colored."""
    return getattr(dev, "has_color", True) is not False and getattr(dev, "color", True) is not False


def _int(value, low: int, high: int):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or abs(value) == float("inf"):
        return None
    return max(low, min(high, int(round(value))))


def whole(text: str, low: int, high: int):
    """A whole number from `low` to `high` written the way Home Assistant's number sends it ("12", or "12.0"):
    digits only, no sign, no spaces, no exponent. None for anything else."""
    m = re.fullmatch(r"([0-9]{1,3})(?:\.0)?", text)
    if m is None:
        return None
    value = int(m.group(1))
    return value if low <= value <= high else None


def stamp(epoch: float) -> str:
    """A moment as Home Assistant's timestamp sensors want it: ISO 8601 in UTC, to the second."""
    return datetime.datetime.fromtimestamp(round(epoch), datetime.timezone.utc).isoformat()


# ---- the bridge to Home Assistant -------------------------------------------------------------------

class HomeAssistant:
    """Owned by the device manager next to the other integrations. While it's switched on (Setup) it keeps a
    connection to the broker, announces each visible light to Home Assistant, publishes their state when it
    changes, and carries out Home Assistant's commands.

    `connect(host, port, tls)` makes the socket: tests give it a fake, so no test opens a real connection."""

    def __init__(self, manager, config, on_change=None, connect=None, retry: float = RETRY,
                 gap: float = STATE_GAP, coalesce: float = COALESCE, pc: str | None = None):
        self.manager = manager
        self.config = config
        self.on_change = on_change or (lambda: None)
        self._connect = connect or _connect
        self._retry = retry
        self._gap = gap
        self._coalesce = coalesce
        self._pc = pc
        self._lock = threading.RLock()          # status and the client
        self._sync = threading.RLock()          # what is published (the pump and a switch-off both touch it)
        self._client: MqttClient | None = None
        self._status = "off"
        self._kick = threading.Event()
        self._stop = threading.Event()
        self._pump: threading.Thread | None = None
        self._ready = False                     # connected and the topics are subscribed
        self._stamps: dict[str, tuple[float, str]] = {}     # timer key -> (the end we measured, the text we sent for it)
        self._configs: dict[str, str] = {}      # config topic -> payload text, as published
        self._sent: dict[str, tuple[str, float]] = {}   # state topic -> (payload text, when)
        self._segments: dict[str, str | None] = {}      # topic level -> light id (None: all lights)
        self._opened: tuple[str, str] = ("", "")
        self._listening = False

    @property
    def settings(self) -> dict:
        return self.config.data.setdefault("mqtt", {"on": False, "host": "", "port": DEFAULT_PORT, "user": "",
                                                    "password": "", "tls": False, "base": "", "known": []})

    # ---- names ----------------------------------------------------------------------------------

    def pc(self) -> str:
        return self._pc or pc_name()

    def base(self) -> str:
        return self.settings.get("base") or default_base(self.pc())

    def _node(self) -> str:
        return short(self.pc())

    # ---- the settings ---------------------------------------------------------------------------

    def set_options(self, on, host, port, user, tls, base) -> None:
        host = host.strip() if isinstance(host, str) else ""
        if on and not host:
            raise ValueError("Type the broker's address first")
        if len(host) > 253 or re.search(r"[\s/]", host):
            raise ValueError("The broker's address looks like 192.168.1.20 or homeassistant.local")
        try:
            port = int(port)
        except (TypeError, ValueError):
            port = 0
        if not 1 <= port <= 65535:
            raise ValueError("The port is a number from 1 to 65535")
        user = user.strip() if isinstance(user, str) else ""
        if len(user) > PASSWORD_MAX:
            raise ValueError("That username is too long")
        base = base.strip().strip("/") if isinstance(base, str) else ""
        if len(base) > 128 or re.search(r"[+#\x00\s]|//", base):
            raise ValueError("The base topic can't have spaces, + or # in it")
        s = self.settings
        again = (bool(s.get("on")), s.get("host"), s.get("port"), s.get("user"), bool(s.get("tls")), s.get("base")) \
            != (bool(on), host, port, user, bool(tls), base)
        s.update(on=bool(on), host=host, port=port, user=user, tls=bool(tls), base=base)
        self.config.save_soon()
        if again:
            self._restart()
        self.on_change()

    def set_password(self, password) -> None:
        """The broker's password, kept protected for this Windows user. Never shown back."""
        if not isinstance(password, str) or not password or len(password) > PASSWORD_MAX:
            raise ValueError("Type the password the broker has")
        try:
            self.settings["password"] = protect(password)
        except OSError:
            raise ValueError("Windows couldn't keep the password safely, so it wasn't saved") from None
        self.config.save_soon()
        self._restart()
        self.on_change()

    def clear_password(self) -> None:
        self.settings["password"] = ""
        self.config.save_soon()
        self._restart()
        self.on_change()

    def _password(self) -> str:
        blob = self.settings.get("password") or ""
        if not blob:
            return ""
        if self._opened[0] != blob:
            self._opened = (blob, unprotect(blob) or "")
        return self._opened[1]

    def _params(self) -> dict:
        s = self.settings
        return {"host": s.get("host", ""), "port": int(s.get("port") or DEFAULT_PORT), "tls": bool(s.get("tls")),
                "client_id": "glowstage_" + self._node(), "user": s.get("user", ""), "password": self._password(),
                "keepalive": KEEPALIVE, "will": (self.base() + "/status", b"offline", True)}

    def test(self) -> dict:
        """The Test button: one connection with what's typed in Setup, whether or not it's switched on."""
        s = self.settings
        if not s.get("host"):
            return {"ok": False, "text": STATUS_TEXT["nohost"]}
        params = self._params()
        params["client_id"] = params["client_id"] + "_test"
        params["will"] = None
        ok, text = check(self._connect, params["host"], params["port"], params["tls"], params)
        return {"ok": ok, "text": text}

    # ---- what it knows --------------------------------------------------------------------------

    def status_text(self) -> str:
        with self._lock:
            return STATUS_TEXT.get(self._status, "")

    def describe(self) -> dict:
        s = self.settings
        with self._lock:
            status = self._status
        return {"on": bool(s.get("on")), "host": s.get("host", ""), "port": int(s.get("port") or DEFAULT_PORT),
                "user": s.get("user", ""), "tls": bool(s.get("tls")), "base": s.get("base", ""),
                "defaultBase": default_base(self.pc()), "hasPassword": bool(s.get("password")),
                "status": status, "text": STATUS_TEXT.get(status, ""), "lights": len(self._segments)}

    def summary(self) -> str:
        """One word or two for the problem report: never the password."""
        if not self.settings.get("on"):
            return "off"
        with self._lock:
            return {"connected": "connected", "unreachable": "not reachable", "refused": "wrong username or password",
                    "tls": "certificate not trusted", "connecting": "connecting"}.get(self._status, self._status)

    def _set_status(self, status: str) -> None:
        with self._lock:
            before, self._status = self._status, status
        if before != status:
            log.info("MQTT: %s", self.summary())
            self.on_change()

    # ---- the connection -------------------------------------------------------------------------

    def start(self) -> None:
        if not self._listening:
            self._listening = True
            self.manager.listeners.append(self._changed)
            self.manager.signal_listeners.append(self._changed)     # (a signal changed: busy, internet, rain, the microphone, the battery)
        if self._pump is None:
            self._pump = threading.Thread(target=self._pump_run, name="mqtt-state", daemon=True)
            self._pump.start()
        if self.settings.get("on") and self._client is None:
            self._open()

    def stop(self) -> None:
        self._stop.set()
        self._kick.set()
        if self._listening:
            self._listening = False
            try:
                self.manager.listeners.remove(self._changed)
            except ValueError:
                pass
            try:
                self.manager.signal_listeners.remove(self._changed)
            except ValueError:
                pass
        self._close(clear=False)       # (quitting: the last will says "offline"; the lights stay announced for next time)

    def _restart(self) -> None:
        self._close(clear=True)
        if self.settings.get("on"):
            self._open()
        else:
            self._set_status("off")

    def _open(self) -> None:
        if not self.settings.get("host"):
            self._set_status("nohost")
            return
        with self._lock:
            if self._client is not None:
                return
            self._client = MqttClient(self._params(), self._connected, self._message, self._on_client_status,
                                      self._connect, retry=self._retry,
                                      retained=lambda topic: topic == BIRTH)   # (a kept "set" is no command: after a reconnect it would switch lights again)
            client = self._client
        self._set_status("connecting")
        client.start()

    def _close(self, clear: bool) -> None:
        """Stop talking. With `clear`: take the lights out of Home Assistant first (an empty retained
        config removes an entity) and say "offline"."""
        with self._lock:
            client, self._client = self._client, None
        if client is None:
            return
        with self._sync:
            self._ready = False
            if clear and client.connected:
                self._clear_published(client)
            if client.connected:
                client.publish(self.base() + "/status", "offline", qos=1, retain=True)
            self._configs, self._sent, self._segments, self._stamps = {}, {}, {}, {}
        client.stop()

    def _on_client_status(self, status: str) -> None:
        if status == "stopped":
            return
        if status != "connected":
            with self._sync:
                self._ready = False
        with self._lock:
            if self._client is None:
                return              # (a client we've let go of: its last words aren't news)
        self._set_status(status)

    def _connected(self) -> None:
        """On every (re)connect: say we're online, listen for commands, and have everything sent again."""
        client = self._client
        if client is None:
            return
        with self._sync:
            self._configs, self._sent = {}, {}
            client.publish(self.base() + "/status", "online", qos=1, retain=True)
            client.subscribe([self.base() + "/light/+/set", self.base() + "/control/+/set", BIRTH], 0)
            self._ready = True
        self._kick.set()

    def _clear_published(self, client) -> None:
        known = set(self._configs) | set(self.settings.get("known") or [])
        for topic in sorted(known):
            client.publish(topic, b"", qos=1, retain=True)
        for topic in list(self._sent):
            client.publish(topic, b"", qos=1, retain=True)
        self.settings["known"] = []
        self.config.save_soon()

    # ---- Home Assistant's commands --------------------------------------------------------------

    def _message(self, topic: str, payload: bytes) -> None:
        if topic == BIRTH:
            if payload.strip().lower() == b"online":
                with self._sync:
                    self._configs, self._sent = {}, {}      # (Home Assistant just started: tell it about us again)
                self._kick.set()
            return
        control = self.base() + "/control/"
        if topic.startswith(control) and topic.endswith("/set"):
            self._control(topic[len(control):-len("/set")], payload)
            return
        prefix, suffix = self.base() + "/light/", "/set"
        if not (topic.startswith(prefix) and topic.endswith(suffix)):
            return
        segment = topic[len(prefix):-len(suffix)]
        with self._sync:
            if segment not in self._segments:
                log.debug("MQTT: a command for a light that isn't there (%s)", segment)
                return
            dev_id = self._segments[segment]
        if len(payload) > LIGHT_COMMAND_MAX:
            log.debug("MQTT: a command for a light that is too long (%d bytes)", len(payload))
            return
        text = payload.decode("utf-8", "replace").strip()
        if text.upper() in ("ON", "OFF"):
            data = {"state": text.upper()}
        else:
            try:
                data = json.loads(text)
            except (ValueError, RecursionError):        # (not JSON, or nested too deep: not a command)
                return
        if isinstance(data, dict):
            self.command(dev_id, data)

    def _control(self, key: str, payload: bytes) -> bool:
        """A command for the Preset, Light show, All off or All on entity, checked before anything
        changes. True when something was done; what isn't a command does nothing."""
        m = self.manager
        if key not in CONTROLS or len(payload) > COMMAND_MAX:
            log.debug("MQTT: not a control command (%r)", key[:30])
            return False
        text = payload.decode("utf-8", "replace")
        try:
            with m.cause("Home Assistant"):
                if key == "preset":
                    if text not in m.preset_names():
                        log.debug("MQTT: no preset called %r", text[:60])
                        return False
                    m.remember(f"Preset {text}")
                    m.apply_preset(text)
                elif key == "busy":
                    if text not in ("ON", "OFF"):               # (exactly what the switch sends: a busy light is not guessed at)
                        log.debug("MQTT: busy can't do %r", text[:20])
                        return False
                    if (text == "ON") == m.busy.signal():
                        return False        # (already so: a busy for 30 minutes isn't turned into one without an end)
                    try:
                        m.busy.busy() if text == "ON" else m.busy.free()
                    except ValueError as e:
                        log.info("MQTT: busy was not changed: %s", e)   # (no light or key chosen: the switch stays as it is)
                        return False
                elif key == "show":
                    word = text.strip().upper()
                    if word not in ("ON", "OFF"):
                        log.debug("MQTT: the light show can't do %r", text[:20])
                        return False
                    if (word == "ON") == m.show_running():
                        return False        # (already so)
                    m.remember("Light show on" if word == "ON" else "Light show off")
                    m.start_show() if word == "ON" else m.stop_show()
                elif key == "focus":
                    if text not in ("ON", "OFF"):               # (exactly what the switch sends)
                        log.debug("MQTT: the focus timer can't do %r", text[:20])
                        return False
                    if (text == "ON") == m.focus.active:
                        return False        # (already so: a running timer isn't started over)
                    if text == "OFF":
                        m.focus.cancel()
                    else:
                        try:
                            with m.remembered("Focus timer"):   # (its work light is a change by hand: Undo goes back to before it)
                                m.focus.start_last()
                        except ValueError as e:
                            log.info("MQTT: the focus timer was not started: %s", e)     # (no light is on: the switch stays off)
                            return False
                elif key in TIMER_MINUTES:
                    minutes = whole(text, *TIMER_MINUTES[key])
                    if minutes is None:
                        log.debug("MQTT: %s can't do %r", key, text[:20])
                        return False
                    try:
                        m.countdown.start(minutes) if key == "countdown_start" else m.sleep.start(minutes)
                    except ValueError as e:
                        log.info("MQTT: the timer was not started: %s", e)           # (three countdowns already, no light on)
                        return False
                elif key in ("countdown_done", "sleep_cancel"):
                    if text != "PRESS":
                        log.debug("MQTT: a button can't do %r", text[:20])
                        return False
                    if key == "countdown_done":
                        return m.countdown.done() > 0
                    if not m.sleep.active:
                        return False
                    m.sleep.cancel()
                else:
                    if text.strip().upper() != "PRESS":
                        log.debug("MQTT: a button can't do %r", text[:20])
                        return False
                    on = key == "all_on"
                    m.remember("All on" if on else "All off")
                    m.set_power_all(on)
        except Exception:
            log.debug("MQTT: the %s command failed", key, exc_info=True)
            return False
        return True

    def command(self, dev_id: str | None, data: dict) -> bool:
        """One command from Home Assistant: state ON/OFF, brightness 0-255, color {r,g,b}, effect (a
        look's name), transition (not used: lights glide as the Glide setting says). `dev_id` None: all
        lights, as the tray's "all on" does, so lights you leave alone stay as they are. A light named
        here is changed by hand, like its row on the phone, locked or not. Everything is checked before
        anything changes; True when something was done."""
        m = self.manager
        patch: dict = {}
        state = data.get("state")
        if state not in (None, "ON", "OFF"):
            return False
        if state == "OFF":
            patch["on"] = False
        else:
            bri = data.get("brightness")
            if bri is not None:
                level = _int(bri, 0, 255)
                if level is None:
                    return False
                patch["brightness"] = max(1, min(100, round(level * 100 / 255)))
            color = data.get("color")
            if color is not None:
                if not isinstance(color, dict):
                    return False
                rgb = [_int(color.get(k), 0, 255) for k in "rgb"]
                if None in rgb:
                    return False
                patch.update(mode="color", color="#%02x%02x%02x" % tuple(rgb))
            if data.get("effect") not in (None, ""):
                look = find_effect(data["effect"])
                if look is None:
                    log.debug("MQTT: no look called %r", str(data["effect"])[:60])
                    return False
                patch.update(mode="effect", effect=look)        # (a look wins over a color sent with it)
            if state == "ON" or patch:
                patch["on"] = True
        if not patch:
            return False
        with m.lock:
            if dev_id is not None:
                if dev_id not in m.visible_ids() or dev_id not in m.states or not m.devices[dev_id].online:
                    return False
                ids = [dev_id]
            else:
                ids = [i for i in m.targets() if i in m.states and m.devices[i].online]
                if not ids:
                    return False
            was_on = any(m.states[i].on for i in ids)
        with m.cause("Home Assistant"):      # (remembered in here too: the log entry then knows its Undo step)
            if "mode" in patch or patch.get("on") != was_on and "on" in patch:
                m.remember("From Home Assistant: " + m.describe_change(ids if dev_id is not None else None, patch))   # (Undo covers a color, a look or a switch; a brightness slider isn't a step)
            m.update(ids, patch, by_hand=dev_id is not None)
        return True

    # ---- what Home Assistant hears --------------------------------------------------------------

    def _changed(self) -> None:
        self._kick.set()

    def _pump_run(self) -> None:
        wait: float | None = None     # (switched off or not connected yet: nothing to publish, so sleep until a change or the connection kicks it)
        while not self._stop.is_set():
            self._kick.wait(wait)
            if self._stop.is_set():
                return
            self._stop.wait(self._coalesce)         # (changes that come in a burst go out as one)
            self._kick.clear()
            try:
                wait = self._flush() or (5.0 if self._ready else None)
            except Exception:
                log.exception("MQTT: publishing failed")
                wait = 5.0

    def _lights(self) -> list[tuple[str | None, str, str, dict]]:
        """(light id or None for all, topic level, name, state payload) for every visible light and the
        All lights entity."""
        m = self.manager
        out = []
        with m.lock:
            ids = [i for i in m.visible_ids() if i in m.states]
            used = {"all"}
            for i in ids:
                segment = safe_id(i)
                while segment in used:          # (two ids made the same topic level: the second gets its own)
                    segment = segment[:SEGMENT_MAX - 9] + "_" + short(i + segment)[:8]
                used.add(segment)
                out.append((i, segment, m.devices[i].name, self._payload([m.states[i]], color=has_color(m.devices[i]))))
            free = [m.states[i] for i in m.targets() if i in m.states and m.devices[i].online]
            if len(ids) > 1:
                out.append((None, "all", "All lights", self._payload(free, group=True, color=self._colored(None))))
        return out

    def _colored(self, dev_id) -> bool:
        """Can this light (None: any of the lights) show a color?"""
        m = self.manager
        with m.lock:
            ids = [dev_id] if dev_id is not None else [i for i in m.visible_ids() if i in m.states]
            return any(has_color(m.devices[i]) for i in ids if i in m.devices)

    @staticmethod
    def _payload(states: list, group: bool = False, color: bool = True) -> dict:
        lit = [st for st in states if st.on]
        st = lit[0] if lit else (states[0] if states else None)
        if st is None:
            return ({"state": "OFF", "color_mode": "rgb", "brightness": 0, "color": {"r": 0, "g": 0, "b": 0}, "effect": None}
                    if color else {"state": "OFF", "color_mode": "brightness", "brightness": 0})
        r, g, b = hex_to_rgb(st.color)
        look = None
        if st.mode == "effect" and st.effect in LOOK_IDS and all(s.mode == "effect" and s.effect == st.effect for s in lit):
            look = effects.EFFECTS[st.effect].name
        level = sum(s.brightness for s in lit) / len(lit) if lit else st.brightness
        if not color:
            return {"state": "ON" if lit else "OFF", "color_mode": "brightness", "brightness": round(level * 255 / 100)}
        return {"state": "ON" if lit else "OFF", "color_mode": "rgb", "brightness": round(level * 255 / 100),
                "color": {"r": r, "g": g, "b": b}, "effect": look}

    def _config(self, dev_id, segment: str, name: str) -> dict:
        base, node = self.base(), self._node()
        slug = f"glowstage_{segment}"
        color = self._colored(dev_id)
        out = {"name": name, "unique_id": f"glowstage_{node}_{segment}", "object_id": slug,
                "device": {"identifiers": [f"glowstage_{node}"], "name": f"Glowstage on {self.pc()}",
                           "manufacturer": "Glowstage", "sw_version": _version()},
                "availability_topic": base + "/status", "payload_available": "online", "payload_not_available": "offline",
                "schema": "json", "command_topic": f"{base}/light/{segment}/set", "state_topic": f"{base}/light/{segment}/state",
                "supported_color_modes": ["rgb"] if color else ["brightness"], "brightness": True,
                "brightness_scale": 255, "effect": color}
        if color:
            out["effect_list"] = list(effect_names())
        return out

    def _control_topics(self, key: str) -> tuple[str, str]:
        """(discovery topic, state topic) of one of the entities next to the lights."""
        return (f"{DISCOVERY}/{CONTROL_DOMAIN[key]}/glowstage_{self._node()}_control_{key}/config",
                f"{self.base()}/control/{key}/state")

    def _controls(self) -> list[tuple[str, dict, str | None]]:
        """(discovery topic, discovery payload, state text or None for a button) of the Preset, Light
        show, All off and All on entities. No Preset entity while there are no presets."""
        m, base, node = self.manager, self.base(), self._node()
        device = {"identifiers": [f"glowstage_{node}"], "name": f"Glowstage on {self.pc()}",
                  "manufacturer": "Glowstage", "sw_version": _version()}

        def entity(key: str, name: str, slug: str, **extra) -> dict:
            return {"name": name, "unique_id": f"glowstage_{node}_control_{key}", "object_id": f"glowstage_{slug}",
                    "device": device, "availability_topic": base + "/status", "payload_available": "online",
                    "payload_not_available": "offline", "command_topic": f"{base}/control/{key}/set", **extra}

        out = []
        names = m.preset_names()
        if names:
            active = m.config["settings"].get("active_preset", "")
            out.append(("preset", entity("preset", "Preset", "preset", options=names, optimistic=False,
                                         state_topic=self._control_topics("preset")[1]),
                        active if active in names else "None"))      # ("None": Home Assistant shows it as unknown)
        out.append(("show", entity("show", "Light show", "light_show", state_topic=self._control_topics("show")[1],
                                   payload_on="ON", payload_off="OFF", state_on="ON", state_off="OFF", optimistic=False),
                    "ON" if m.show_running() else "OFF"))
        out.append(("busy", entity("busy", "Glowstage busy", "busy", state_topic=self._control_topics("busy")[1],
                                   payload_on="ON", payload_off="OFF", state_on="ON", state_off="OFF", optimistic=False,
                                   icon="mdi:account-voice-off"),
                    "ON" if m.busy.signal() else "OFF"))
        out.append(("all_off", entity("all_off", "All off", "all_off", payload_press="PRESS"), None))
        out.append(("all_on", entity("all_on", "All on", "all_on", payload_press="PRESS"), None))
        out.append(("focus", entity("focus", "Focus timer", "focus_timer", state_topic=self._control_topics("focus")[1],
                                    payload_on="ON", payload_off="OFF", state_on="ON", state_off="OFF", optimistic=False,
                                    icon="mdi:timer-sand"),
                    "ON" if m.focus.active else "OFF"))
        # (no state topic on the numbers: one that starts something has nothing to show, so Home Assistant keeps what was typed)
        out.append(("countdown_start", entity("countdown_start", "Start a countdown (minutes)", "countdown_start",
                                              min=1, max=180, step=1, mode="box", unit_of_measurement="min",
                                              optimistic=True, icon="mdi:timer-play-outline"), None))
        out.append(("countdown_done", entity("countdown_done", "Countdown done", "countdown_done", payload_press="PRESS",
                                             icon="mdi:bell-check-outline"), None))
        out.append(("sleep_start", entity("sleep_start", "Start the sleep timer (minutes)", "sleep_start",
                                          min=1, max=240, step=1, mode="box", unit_of_measurement="min",
                                          optimistic=True, icon="mdi:power-sleep"), None))
        out.append(("sleep_cancel", entity("sleep_cancel", "Cancel the sleep timer", "sleep_cancel", payload_press="PRESS",
                                           icon="mdi:timer-off-outline"), None))
        return [(self._control_topics(k)[0], cfg, state) for k, cfg, state in out]

    def _signal_topics(self, key: str) -> tuple[str, str]:
        """(discovery topic, state topic) of one of the read-only signal entities."""
        return (f"{DISCOVERY}/{SIGNAL_DOMAIN[key]}/glowstage_{self._node()}_signal_{key}/config",
                f"{self.base()}/signal/{safe_id(key)}/state")

    def _signals(self) -> list[tuple[str, dict, str]]:
        """(discovery topic, discovery payload, state text) of every signal whose setting is on now. A signal that
        is on but can't tell right now is there with the state "None" (unknown); one whose setting is off isn't
        here at all, which removes it from Home Assistant. Each one is read on its own: one that fails is left
        out, the others still go."""
        m, base, node = self.manager, self.base(), self._node()
        device = {"identifiers": [f"glowstage_{node}"], "name": f"Glowstage on {self.pc()}",
                  "manufacturer": "Glowstage", "sw_version": _version()}

        def entity(key: str, name: str, state: str, **extra) -> tuple[str, dict, str]:
            topics = self._signal_topics(key)
            cfg = {"name": name, "unique_id": f"glowstage_{node}_signal_{key}", "object_id": f"glowstage_{key}",
                   "device": device, "availability_topic": base + "/status", "payload_available": "online",
                   "payload_not_available": "offline", "state_topic": topics[1], **extra}
            if SIGNAL_DOMAIN[key] == "binary_sensor":
                cfg.update(payload_on="ON", payload_off="OFF")
            return topics[0], cfg, state

        out = []
        try:
            net = m.netwatch
            if net.enabled():
                # "problem" and not "connectivity": connectivity is on when connected, but this is "Internet down" and
                # on has to mean down (Home Assistant shows Problem / OK, and "turn on when it turns on" is the alarm).
                out.append(entity("net_down", "Internet down", {"down": "ON", "up": "OFF"}.get(net.signal(), UNKNOWN),
                                  device_class="problem"))
        except Exception:
            log.debug("MQTT: the internet signal couldn't be read", exc_info=True)
        try:
            rain = m.rainwatch
            if rain.enabled():
                state, when = rain.signal()
                # No device class: "moisture" would say Wet while the rain has only been forecast.
                out.append(entity("rain", "Rain on the way", {"soon": "ON", "now": "ON", "dry": "OFF"}.get(state, UNKNOWN),
                                  icon="mdi:weather-pouring"))
                at = (datetime.datetime.fromtimestamp(when, datetime.timezone.utc).replace(microsecond=0).isoformat()
                      if when is not None else UNKNOWN)
                out.append(entity("rain_at", "Rain expected at", at, device_class="timestamp"))
        except Exception:
            log.debug("MQTT: the rain signal couldn't be read", exc_info=True)
        try:
            power = m.battery.signal()
            if power is not None:
                # "plug" is on when plugged in: so this one is "Plugged in", not "On battery" (that would read the wrong way round).
                out.append(entity("plugged", "Plugged in", "ON" if power["plugged"] else "OFF", device_class="plug"))
                out.append(entity("battery_level", "Battery", str(power["percent"]) if power["percent"] is not None else UNKNOWN,
                                  device_class="battery", unit_of_measurement="%", state_class="measurement"))
                if m.battery.low_at():
                    out.append(entity("battery_low", "Battery low", "ON" if power["low"] else "OFF", device_class="battery"))
        except Exception:
            log.debug("MQTT: the battery signal couldn't be read", exc_info=True)
        try:
            if m.micmute.wanted():
                out.append(entity("mic_muted", "Microphone muted", "ON" if m.micmute.muted else "OFF", icon="mdi:microphone-off"))
        except Exception:
            log.debug("MQTT: the microphone signal couldn't be read", exc_info=True)
        try:
            if m.idledim.settings["after"]:
                out.append(entity("idle_dimmed", "Idle dimmed", "ON" if m.idledim.active else "OFF", icon="mdi:brightness-4"))
        except Exception:
            log.debug("MQTT: the idle dim signal couldn't be read", exc_info=True)
        return out

    def _timer_topics(self, key: str) -> tuple[str, str]:
        """(discovery topic, state topic) of one of the read-only timer entities."""
        return (f"{DISCOVERY}/{TIMER_DOMAIN[key]}/glowstage_{self._node()}_timer_{key}/config",
                f"{self.base()}/timer/{key}/state")

    def _countdown_end(self, items: list) -> str:
        """When the soonest running countdown ends. The countdown works its end out from two clocks, so it moves by a
        few milliseconds from one look to the next: an end within STAMP_SLACK of the one sent last time is the same
        end and keeps its text, or it would be sent again whenever anything else changes."""
        ends = [i["at"] for i in items if i["state"] == "running"]
        if not ends:
            self._stamps.pop("countdown_end", None)
            return UNKNOWN
        end = min(ends)
        before = self._stamps.get("countdown_end")
        if before and abs(before[0] - end) < STAMP_SLACK:
            return before[1]
        self._stamps["countdown_end"] = (end, stamp(end))
        return self._stamps["countdown_end"][1]

    def _timers(self) -> list[tuple[str, dict, str]]:
        """(discovery topic, discovery payload, state text) of the timers' sensors. They are always there: a timer that
        doesn't run is "unknown" (or "idle"), not gone. Each one is read on its own, like the signals."""
        m, base, node = self.manager, self.base(), self._node()
        device = {"identifiers": [f"glowstage_{node}"], "name": f"Glowstage on {self.pc()}",
                  "manufacturer": "Glowstage", "sw_version": _version()}

        def entity(key: str, name: str, state: str, **extra) -> tuple[str, dict, str]:
            topics = self._timer_topics(key)
            cfg = {"name": name, "unique_id": f"glowstage_{node}_timer_{key}", "object_id": f"glowstage_{key}",
                   "device": device, "availability_topic": base + "/status", "payload_available": "online",
                   "payload_not_available": "offline", "state_topic": topics[1], **extra}
            if TIMER_DOMAIN[key] == "binary_sensor":
                cfg.update(payload_on="ON", payload_off="OFF")
            return topics[0], cfg, state

        out = []
        try:
            running = m.countdown.describe()
            items = running["items"] if running else []
            out.append(entity("countdown_end", "Countdown ends at", self._countdown_end(items), device_class="timestamp",
                              icon="mdi:timer-outline"))
            out.append(entity("countdown_ringing", "Countdown ringing",
                              "ON" if any(i["state"] == "ringing" for i in items) else "OFF", icon="mdi:bell-ring"))
        except Exception:
            log.debug("MQTT: the countdown couldn't be read", exc_info=True)
        try:
            focus = m.focus.describe()
            out.append(entity("focus_phase", "Focus timer", focus["phase"] if focus else "idle", device_class="enum",
                              options=["work", "break", "idle"], icon="mdi:timer-sand"))
            out.append(entity("focus_end", "Focus phase ends at", stamp(focus["at"]) if focus else UNKNOWN,
                              device_class="timestamp"))
        except Exception:
            log.debug("MQTT: the focus timer couldn't be read", exc_info=True)
        try:
            sleep = m.sleep.describe()
            out.append(entity("sleep_end", "Lights off at", stamp(sleep["until"]) if sleep else UNKNOWN,
                              device_class="timestamp", icon="mdi:power-sleep"))
        except Exception:
            log.debug("MQTT: the sleep timer couldn't be read", exc_info=True)
        return out

    def _flush(self) -> float | None:
        """Make what Home Assistant knows match what is true now: announce new lights, remove gone ones,
        send the states that changed (a light at most once per STATE_GAP). Seconds until it has to look
        again, or None."""
        with self._sync:
            client = self._client
            if client is None or not self._ready or not client.connected:
                return None
            lights = self._lights()
            segments = {seg: dev for dev, seg, _n, _p in lights}
            want = {}
            for dev, seg, name, _p in lights:
                want[f"{DISCOVERY}/light/glowstage_{self._node()}_{seg}/config"] = json.dumps(self._config(dev, seg, name), sort_keys=True)
            self._segments = segments
            controls = self._controls()
            signals = self._signals() + self._timers()      # (the timers go the way of the signals: one state topic each, sent when it changes)
            for topic, cfg, _state in controls + signals:
                want[topic] = json.dumps(cfg, sort_keys=True)
            prefix = f"{DISCOVERY}/light/glowstage_{self._node()}_"
            # (a light that's gone, also one that went while Glowstage wasn't running: the kept list knows it)
            for topic in sorted((set(self._configs) | set(self.settings.get("known") or [])) - set(want)):
                client.publish(topic, b"", qos=1, retain=True)
                self._configs.pop(topic, None)
                if topic.startswith(prefix) and topic.endswith("/config"):
                    state_topic = f"{self.base()}/light/{topic[len(prefix):-len('/config')]}/state"
                    client.publish(state_topic, b"", qos=1, retain=True)
                    self._sent.pop(state_topic, None)
                for key in CONTROLS:
                    config_topic, state_topic = self._control_topics(key)
                    if topic == config_topic and CONTROL_DOMAIN[key] in ("select", "switch"):
                        client.publish(state_topic, b"", qos=1, retain=True)       # (the Preset entity with no presets left)
                        self._sent.pop(state_topic, None)
                for key in SIGNALS:
                    config_topic, state_topic = self._signal_topics(key)
                    if topic == config_topic:
                        client.publish(state_topic, b"", qos=1, retain=True)       # (a signal whose setting went off)
                        self._sent.pop(state_topic, None)
                for key in TIMERS:
                    config_topic, state_topic = self._timer_topics(key)
                    if topic == config_topic:
                        client.publish(state_topic, b"", qos=1, retain=True)
                        self._sent.pop(state_topic, None)
            for topic, text in want.items():
                if self._configs.get(topic) != text:
                    client.publish(topic, text, qos=1, retain=True)
                    self._configs[topic] = text
            known = sorted(self._configs)
            if known != (self.settings.get("known") or []):
                self.settings["known"] = known
                self.config.save_soon()
            now, soonest = time.monotonic(), None
            states = [(f"{self.base()}/light/{seg}/state", json.dumps(payload, sort_keys=True))
                      for _dev, seg, _name, payload in lights]
            states += [(cfg["state_topic"], state) for _t, cfg, state in controls + signals if state is not None]
            for topic, text in states:
                before = self._sent.get(topic)
                if before and before[0] == text:
                    continue
                if before and now - before[1] < self._gap:
                    due = self._gap - (now - before[1])
                    soonest = due if soonest is None else min(soonest, due)
                    continue
                client.publish(topic, text, qos=1, retain=True)
                self._sent[topic] = (text, now)
            return soonest


def _version() -> str:
    from .paths import VERSION
    return VERSION
