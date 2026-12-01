"""Spread a test's pure calculations over the other cores of this PC.

A few tests render every look for tens of seconds of simulated time, on many lights, at many speeds, and
check what comes out. Each of those renders is its own small calculation that touches nothing else, but
done one after the other in the one test process they take most of a minute, because Python runs one
thread of calculation at a time. `pmap(function, jobs)` hands each job to a helper process and gives back
the answers in the order of the jobs, so a test can ask the same questions and check the same answers
sooner. Only for work that reads nothing but its job (no server, no clock, no file, no patch of the test):
what a job needs set up (a seed, say) goes in the job itself.

The function has to be one defined at the top of a module (the helpers import it by name), and a job and an
answer have to be plain values. The helpers start the first time they are asked for and stop when the test
run ends; if they can not be had (no room to start them), the jobs are done here, one by one, as before.
"""

import atexit
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

WORKERS = max(1, min(8, (os.cpu_count() or 2) - 1))

_pool = None


def _helpers():
    global _pool
    if _pool is None:
        _pool = ProcessPoolExecutor(max_workers=WORKERS, mp_context=multiprocessing.get_context("spawn"))
        atexit.register(close)
    return _pool


def close() -> None:
    """Stop the helpers (they start again, if asked for again)."""
    global _pool
    pool, _pool = _pool, None
    if pool is not None:
        pool.shutdown(wait=True, cancel_futures=True)


def pmap(function, jobs) -> list:
    """[function(job) for job in jobs], worked out by the helper processes."""
    jobs = list(jobs)
    if len(jobs) < 2:
        return [function(job) for job in jobs]
    try:
        return list(_helpers().map(function, jobs, chunksize=1))
    except (BrokenProcessPool, OSError):
        close()
        return [function(job) for job in jobs]
