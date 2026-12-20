"""Helpers for timing tests (marked with @pytest.mark.perf)."""

import time
from collections.abc import Callable


def best_of(fn: Callable[[], object], repeats: int = 3) -> float:
    """Run fn several times and return the fastest elapsed time in seconds.

    The fastest run is the least affected by other work on the machine, so limits can
    stay meaningful without failing whenever the machine is busy.
    """
    fastest = float("inf")
    for _ in range(repeats):
        started = time.perf_counter()
        fn()
        fastest = min(fastest, time.perf_counter() - started)
    return fastest
