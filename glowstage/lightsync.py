"""The app's side of the lights plan (lightsplan.py): hand Glowstage Service the plan, so it can switch the PC's
lights off when Windows shuts down and put them on again before anybody signs in.

  changed()   something the plan depends on may have changed (a setting, the lights you leave alone, the lights
              there are): when the plan did, it goes to the service from a thread of its own, without colors.
  final()     the app quits or Windows shuts down: the plan with the colors the lights are on now, on its own
              thread (wait for it with a limit). From then on nothing is sent: the lights go off next, and
              those colors must not become what the PC starts with.

It does nothing without Glowstage Service, never waits for it on the caller's thread and never shows an error
(a failure is a line in the log, and a try again after half a minute).
"""

from __future__ import annotations

import logging
import threading
import time

from . import lightsplan, servicelink
from .paths import FROZEN

log = logging.getLogger(__name__)

RETRY_AFTER = 30.0      # seconds before a plan that couldn't be sent is tried again


class LightsSync:
    def __init__(self, manager, *, enabled=None, available=None, send=None, clock=time.monotonic):
        # (looked up when used, not here: a patch of servicelink.available or of FROZEN, in a test, is then seen)
        self.manager, self.clock = manager, clock
        self.enabled = enabled or (lambda: FROZEN)
        self.available = available or (lambda: servicelink.available())
        self.send = send or (lambda plan: servicelink.lights_plan(plan))
        self._lock = threading.Lock()
        self._sent: str | None = None       # the signature of the last plan the service took
        self._retry_at = 0.0
        self._worker: threading.Thread | None = None
        self._again = False
        self._frozen = False

    def freeze(self) -> None:
        with self._lock:
            self._frozen = True

    def thaw(self) -> None:
        """Windows didn't shut down after all: plans go to the service again (the next change sends one)."""
        with self._lock:
            self._frozen = False
            self._sent = None

    def changed(self) -> None:
        """Cheap: compares what the plan holds with what was last sent, and sends from a thread when it is another."""
        try:
            if self._frozen or not self.enabled():
                return
            sig = lightsplan.signature(self.manager)
            with self._lock:
                if sig == self._sent or self.clock() < self._retry_at:
                    return
                if self._worker is not None:        # (one is at it: it looks again before it ends)
                    self._again = True
                    return
                worker = self._worker = threading.Thread(target=self._work, name="lights-plan", daemon=True)
            worker.start()
        except Exception:
            log.exception("The lights plan couldn't be prepared")

    def _work(self) -> None:
        while True:
            sig, ok = None, False
            try:
                if not self._frozen and self.available():
                    sig, plan = lightsplan.signature(self.manager), lightsplan.build(self.manager)
                    ok = bool(self.send(plan))
            except Exception:
                log.exception("The lights plan couldn't be sent")
            with self._lock:
                if ok:
                    self._sent = sig
                else:
                    self._retry_at = self.clock() + RETRY_AFTER
                    self._again = False
                if not self._again or self._frozen:
                    self._again = False
                    self._worker = None
                    return
                self._again = False

    def final(self) -> threading.Thread | None:
        """The plan with colors, sent on a thread that this returns (None when there is nothing to do), and no more
        plans after it. The plan is made here, on the caller's thread, before the lights change."""
        try:
            if not self.enabled() or self._frozen:
                return None
            plan = lightsplan.build(self.manager, final=True)
        except Exception:
            log.exception("The lights plan couldn't be prepared")
            return None
        finally:
            self.freeze()
        if not plan:
            return None

        def run() -> None:
            try:
                if self.available():
                    self.send(plan)
            except Exception:
                log.exception("The lights plan couldn't be sent")

        t = threading.Thread(target=run, name="lights-plan-final", daemon=True)
        t.start()
        return t
