"""Make one module's time.sleep() return at once, without touching anyone else's.

Patching time.sleep itself (mock.patch.object(updater.time, "sleep", ...)) changes it for every thread of
the process. A thread an earlier test left running (the genre one, the audio one) that waits with
time.sleep() then never waits: it spins on a core while the patch is on, and every file operation of the
test in front gets slow, because each one has to win the interpreter back from that thread. So only the one
module under test gets a stand-in for `time`: the real module in everything but sleep().
"""

import time
from unittest import mock


class _TimeWithoutSleep:
    """The time module, but sleep() does nothing."""

    @staticmethod
    def sleep(seconds) -> None:
        return None

    def __getattr__(self, name):
        return getattr(time, name)


def no_sleep_in(module):
    """A patch (to start and stop, or use with `with`) that makes `module`'s own `time.sleep` do nothing."""
    return mock.patch.object(module, "time", _TimeWithoutSleep())
