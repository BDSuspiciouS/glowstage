"""Touch actions on Nanoleaf panels (Setup → Lights, on the Nanoleaf's row; off until you switch them on).

Nanoleaf Shapes, Canvas, Lines and Elements panels feel a touch. Glowstage listens for it and does what you chose
for each gesture: a tap, a double tap, or a swipe up, down, left or right on the panels. Each one does one thing from a
short list, or nothing:

  - a preset of your choice, or the next preset (the order of the Presets page);
  - all lights on or off, the light show on or off;
  - brighter or darker by 10%;
  - "I'm busy" or "I'm free" (the busy light, busy.py);
  - a 10-minute countdown (countdown.py).

Until you change it, a double tap switches all lights on or off and the rest do nothing.

How it listens: the panels have a local stream of events (server-sent events) at /api/v1/<token>/events?id=4 (id 4 is
touch; 1 is the state, 2 the layout, 3 the effects). It is one long connection per Nanoleaf, kept only while the setting
is on for that light and the light answers; it reconnects by itself, slowly when something is wrong (1 second, doubling
to a minute), and ends when the setting goes off, the light is removed or goes offline, or Glowstage quits. Nothing is
sent to the panels over it. A touch event looks like  data: {"events": [{"panelId": 7397, "gesture": 1}]}  where the
gesture is 0 single tap, 1 double tap, 2 swipe up, 3 swipe down, 4 swipe left, 5 swipe right (a swipe has no panel:
panelId -1). Lines that are not that, and lines that are huge, are skipped.

A double tap and a single tap: it isn't known whether the panels send the single tap first. When a light has an
action for the double tap, a single tap's action waits a moment (DOUBLE_WAIT) to see whether a second tap makes it a
double tap; if one comes, only the double tap's action runs. Without a double tap action a single tap runs at once.

What a touch does goes through the manager the way a tray click does: one step for Undo, "Touch on <light>" in "Why did
my lights change?", and lights you left alone (locked) stay as they are.
"""

from __future__ import annotations

import json
import logging
import socket
import threading
import time

from .devices.nanoleaf import NanoleafDevice

log = logging.getLogger(__name__)

EVENT_ID = 4                 # the touch events of the panels' stream
GESTURES = {0: "tap", 1: "double", 2: "up", 3: "down", 4: "left", 5: "right"}
GESTURE_NAMES = {"tap": "Tap", "double": "Double tap", "up": "Swipe up", "down": "Swipe down",
                 "left": "Swipe left", "right": "Swipe right"}
DEFAULT_ACTIONS = {"tap": "none", "double": "lights", "up": "none", "down": "none", "left": "none", "right": "none"}
# What a gesture can do (the presets come on top of these as "preset:<name>").
CHOICES = [("none", "Nothing"), ("next_preset", "Next preset"), ("lights", "All lights on or off"),
           ("show", "Light show on or off"), ("brighter", "Brighter by 10%"), ("darker", "Darker by 10%"),
           ("busy", "I'm busy or I'm free"), ("countdown", "Start a 10-minute countdown")]
PRESET = "preset:"
STEP = 10                    # brightness, per touch
COUNTDOWN_MINUTES = 10

MAX_LINE = 4096              # a longer line is skipped, whatever it holds
MAX_HEAD = 16384             # the answer's headers
JOIN_WAIT = 3.0              # seconds Glowstage waits for all the streams together when it quits
DOUBLE_WAIT = 0.4           # seconds a single tap waits when a double tap has an action
READ_TIMEOUT = 2.0           # the stream is read in pieces this long, to look at the setting in between
BACKOFF = (1.0, 60.0)        # wait after a stream ends: from, doubling to
STABLE = 10.0                # a stream that lasted this long starts the waiting from the beginning again


def clean_settings(value, preset_names) -> dict:
    """{"on": bool, "actions": {gesture: action}} from what the window sends; ValueError for anything not offered
    (an unknown gesture or action, a preset that doesn't exist). Missing gestures keep the defaults."""
    if not isinstance(value, dict):
        raise ValueError("That isn't a choice of touch actions")
    on = value.get("on", False)
    if not isinstance(on, bool):
        raise ValueError("Touch actions are on or off")
    given = value.get("actions", {})
    if not isinstance(given, dict):
        raise ValueError("That isn't a choice of touch actions")
    actions = dict(DEFAULT_ACTIONS)
    known = {c[0] for c in CHOICES}
    for gesture, action in given.items():
        if gesture not in GESTURE_NAMES:
            raise ValueError("That isn't a touch the panels know")
        if not isinstance(action, str):
            raise ValueError("That isn't something a touch can do")
        if action.startswith(PRESET):
            if action[len(PRESET):] not in preset_names:
                raise ValueError("There's no such preset")
        elif action not in known:
            raise ValueError("That isn't something a touch can do")
        actions[gesture] = action
    return {"on": on, "actions": actions}


def parse_line(line: bytes) -> list[str]:
    """The gestures named by one line of the stream ("data: {...}"): [] for anything else, however odd."""
    if len(line) > MAX_LINE:
        return []
    line = line.strip()
    if not line.startswith(b"data:"):
        return []
    try:
        data = json.loads(line[5:].decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return []
    events = data.get("events") if isinstance(data, dict) else None
    if not isinstance(events, list):
        return []
    found = []
    for event in events[:20]:
        gesture = event.get("gesture") if isinstance(event, dict) else None
        if isinstance(gesture, int) and not isinstance(gesture, bool) and gesture in GESTURES:
            found.append(GESTURES[gesture])
    return found


class NanoTouch:
    def __init__(self, manager):
        self.manager = manager
        self.double_wait = DOUBLE_WAIT
        self.backoff = BACKOFF
        self.read_timeout = READ_TIMEOUT
        self.join_wait = JOIN_WAIT
        self._lock = threading.Lock()
        self._streams: dict[str, tuple[threading.Thread, threading.Event]] = {}
        self._pending: dict[str, threading.Timer] = {}       # a single tap waiting to see if it is a double tap
        self._closed = False

    # ---- the settings -----------------------------------------------------------------------

    def _table(self) -> dict:
        table = self.manager.config.data.get("nanoleaf_touch")
        if not isinstance(table, dict):
            table = self.manager.config.data["nanoleaf_touch"] = {}
        return table

    def settings(self, dev_id: str) -> dict:
        """What is set for this light: {"on": bool, "actions": {...}} (the defaults when nothing was saved or the file
        holds something odd)."""
        saved = self._table().get(dev_id)
        try:
            return clean_settings(saved, self.manager.preset_names()) if saved else {"on": False, "actions": dict(DEFAULT_ACTIONS)}
        except ValueError:
            # (a preset that was deleted, a hand-edited file: what still fits is kept)
            names, out = self.manager.preset_names(), {"on": False, "actions": dict(DEFAULT_ACTIONS)}
            if isinstance(saved, dict):
                out["on"] = saved.get("on") is True
                for g, a in (saved.get("actions") or {}).items() if isinstance(saved.get("actions"), dict) else ():
                    if g in GESTURE_NAMES and isinstance(a, str) and (
                            a in {c[0] for c in CHOICES} or (a.startswith(PRESET) and a[len(PRESET):] in names)):
                        out["actions"][g] = a
            return out

    def set_settings(self, dev_id: str, value) -> None:
        m = self.manager
        dev = m.devices.get(dev_id)
        if not isinstance(dev, NanoleafDevice):
            raise ValueError("Touch actions are for Nanoleaf panels")
        clean = clean_settings(value, m.preset_names())
        self._table()[dev_id] = clean
        m.config.save_soon()
        m._changed()

    def describe(self, dev_id: str) -> dict:
        out = self.settings(dev_id)
        out["listening"] = dev_id in self._streams
        return out

    def forget(self, dev_id: str) -> None:
        """A light was removed: its choices go with it, and so does its stream."""
        self._table().pop(dev_id, None)
        self._end(dev_id)

    def forget_preset(self, name: str) -> None:
        for entry in self._table().values():
            acts = entry.get("actions") if isinstance(entry, dict) else None
            if isinstance(acts, dict):
                for g, a in list(acts.items()):
                    if a == PRESET + name:
                        acts[g] = "none"

    def rename_preset(self, old: str, new: str) -> None:
        for entry in self._table().values():
            acts = entry.get("actions") if isinstance(entry, dict) else None
            if isinstance(acts, dict):
                for g, a in list(acts.items()):
                    if a == PRESET + old:
                        acts[g] = PRESET + new

    # ---- the streams ------------------------------------------------------------------------

    def _wanted(self, dev_id: str) -> bool:
        dev = self.manager.devices.get(dev_id)
        return (not self._closed and isinstance(dev, NanoleafDevice) and bool(dev.online) and bool(dev.token)
                and bool(self.settings(dev_id)["on"]))

    def sync(self) -> None:
        """Start a stream for every Nanoleaf that wants one and stop the ones that don't (called whenever the lights
        or the settings change; cheap)."""
        if self._closed:
            return
        ids = [i for i, d in list(self.manager.devices.items()) if isinstance(d, NanoleafDevice)]
        with self._lock:
            for dev_id in list(self._streams):
                thread, stop = self._streams[dev_id]
                if not thread.is_alive():
                    del self._streams[dev_id]
                elif dev_id not in ids or not self._wanted(dev_id):
                    stop.set()
                    del self._streams[dev_id]
            for dev_id in ids:
                if dev_id not in self._streams and self._wanted(dev_id):
                    stop = threading.Event()
                    thread = threading.Thread(target=self._run, args=(dev_id, stop), daemon=True,
                                              name=f"nanoleaf-touch:{dev_id}")
                    self._streams[dev_id] = (thread, stop)
                    thread.start()

    def _end(self, dev_id: str) -> None:
        with self._lock:
            entry = self._streams.pop(dev_id, None)
        if entry:
            entry[1].set()
        self._cancel_pending(dev_id)

    def stop(self) -> None:
        self._closed = True
        with self._lock:
            entries = list(self._streams.values())
            self._streams.clear()
        for _, stop in entries:
            stop.set()
        for dev_id in list(self._pending):
            self._cancel_pending(dev_id)
        end = time.monotonic() + self.join_wait       # (one wait for all the streams: a few that are stuck connecting don't add up)
        for thread, _ in entries:
            thread.join(timeout=max(0.0, end - time.monotonic()))

    def _alive(self, dev_id: str, stop: threading.Event) -> bool:
        return not stop.is_set() and self._wanted(dev_id)

    def _run(self, dev_id: str, stop: threading.Event) -> None:
        """One Nanoleaf's stream, again and again until it isn't wanted. Slower after each failure."""
        delay = self.backoff[0]
        while self._alive(dev_id, stop):
            began = _now()
            try:
                self._listen(dev_id, stop)
            except Exception as e:
                if not stop.is_set():
                    log.info("Nanoleaf touch stream of %s ended: %s", dev_id, type(e).__name__)
            if stop.is_set():
                break
            if _now() - began >= STABLE:
                delay = self.backoff[0]      # (it worked for a while: the next wait starts small again)
            if stop.wait(delay):
                break
            delay = min(delay * 2, self.backoff[1])
        with self._lock:
            entry = self._streams.get(dev_id)
            if entry and entry[1] is stop:
                del self._streams[dev_id]

    def _listen(self, dev_id: str, stop: threading.Event) -> None:
        dev = self.manager.devices.get(dev_id)
        if not isinstance(dev, NanoleafDevice) or not dev.token:
            return
        request = (f"GET /api/v1/{dev.token}/events?id={EVENT_ID} HTTP/1.0\r\nHost: {dev.host}:{dev.port}\r\n"
                   "Accept: text/event-stream\r\n\r\n").encode()
        with socket.create_connection((dev.host, dev.port), timeout=4.0) as sock:
            sock.settimeout(self.read_timeout)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            sock.sendall(request)
            buf, head = b"", True
            skipping = False        # inside a line that is too long: ignored up to its end
            while self._alive(dev_id, stop):
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    continue        # (nothing was touched: look at the setting again)
                if not chunk:
                    return
                buf += chunk
                if head:
                    end = buf.find(b"\r\n\r\n")
                    if end < 0:
                        if len(buf) > MAX_HEAD:
                            return
                        continue
                    status = buf.split(b"\r\n", 1)[0].split()
                    if len(status) < 2 or status[1] != b"200":
                        raise ConnectionError("the panels refused the stream")
                    buf, head = buf[end + 4:], False
                while True:
                    cut = buf.find(b"\n")
                    if cut < 0:
                        if len(buf) > MAX_LINE:
                            buf, skipping = b"", True      # (no end in sight: not kept in memory)
                        break
                    line, buf = buf[:cut], buf[cut + 1:]
                    if skipping:
                        skipping = False
                        continue
                    for gesture in parse_line(line):
                        if not self._alive(dev_id, stop):
                            return      # (a stream that was ended, say by the setting going off and on again, does not also act: its replacement hears the same touch)
                        self.gesture(dev_id, gesture)

    # ---- a touch ----------------------------------------------------------------------------

    def gesture(self, dev_id: str, gesture: str) -> None:
        """A touch the panels reported. A single tap waits briefly when the double tap has an action too."""
        actions = self.settings(dev_id)["actions"]
        if gesture == "double":
            self._cancel_pending(dev_id)
        elif gesture == "tap" and actions["double"] != "none" and actions["tap"] != "none":
            self._cancel_pending(dev_id)
            timer = threading.Timer(self.double_wait, self._after_wait, args=(dev_id,))
            timer.daemon = True
            with self._lock:
                self._pending[dev_id] = timer
            timer.start()
            return
        action = actions.get(gesture, "none")
        if action != "none":
            self.run(dev_id, action)

    def _cancel_pending(self, dev_id: str) -> None:
        with self._lock:
            timer = self._pending.pop(dev_id, None)
        if timer:
            timer.cancel()

    def _after_wait(self, dev_id: str) -> None:
        with self._lock:
            if self._pending.pop(dev_id, None) is None:
                return
        if self._wanted(dev_id):
            action = self.settings(dev_id)["actions"]["tap"]
            if action != "none":
                self.run(dev_id, action)

    def run(self, dev_id: str, action: str) -> None:
        """Do one action the way a tray click does: one Undo step, "Touch on <light>" for the log."""
        m = self.manager
        dev = m.devices.get(dev_id)
        name = dev.name if dev else "Nanoleaf"
        try:
            with m.cause(f"Touch on {name}"):
                if action.startswith(PRESET):
                    preset = action[len(PRESET):]
                    if preset in m.preset_names():
                        m.remember(f"Preset {preset}")
                        m.apply_preset(preset)
                elif action == "next_preset":
                    m.step_preset(1)
                elif action == "lights":
                    on = not m.any_on()
                    m.remember("All on" if on else "All off")
                    m.set_power_all(on)
                elif action == "show":
                    m.remember("Light show off" if m.show_running() else "Light show on")
                    m.toggle_show()
                elif action in ("brighter", "darker"):
                    m.remember("Brighter" if action == "brighter" else "Darker")
                    m.nudge_brightness(STEP if action == "brighter" else -STEP)
                elif action == "busy":
                    try:
                        m.busy.toggle()
                    except ValueError:
                        pass            # no light chosen for busy: nothing to show it on
                elif action == "countdown":
                    try:
                        m.countdown.start(COUNTDOWN_MINUTES)
                    except ValueError:
                        pass            # three run already
        except Exception:
            log.exception("Touch action %s failed", action)


def _now() -> float:
    return time.monotonic()
