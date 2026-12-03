"""Why this copy of Glowstage was started: after its window froze, or after a crash. The copy that starts the new one
says so in one argument, `--restarted=frozen@<unix seconds>` or `--restarted=crash@<unix seconds>` (as one word, so
nothing else on the command line takes it for a value). Home shows it once. Anything else is ignored."""

import time

KINDS = ("frozen", "crash")
OPTION = "--restarted"
FUTURE = 300.0          # a time this far ahead of this PC's clock is not believed (the time is left out)


def argument(kind: str, at: float | None = None) -> str:
    """The argument to start the new copy with."""
    at = time.time() if at is None else at
    return f"{OPTION}={kind}@{int(at)}"


def parse(argv: list[str], now: float | None = None) -> dict | None:
    """{"kind": "frozen" | "crash", "at": unix seconds or None} from an argument list (without the program), or None
    when it holds no usable --restarted. A bad time is left out; an unknown kind, or no value, is not a restart."""
    now = time.time() if now is None else now
    for i, arg in enumerate(argv):
        key, eq, value = str(arg).partition("=")
        if key != OPTION:
            continue
        if not eq:      # (also `--restarted frozen` with a space)
            value = str(argv[i + 1]) if i + 1 < len(argv) and not str(argv[i + 1]).startswith("--") else ""
        kind, _, when = value.partition("@")
        kind = kind.strip().lower()
        if kind not in KINDS:
            continue
        at = None
        if when.isdigit() and len(when) <= 12:
            seconds = int(when)
            if 0 < seconds <= now + FUTURE:
                at = seconds
        return {"kind": kind, "at": at}
    return None
