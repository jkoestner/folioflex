"""
Small thread-safe time-to-live cache shared by the dashboard pages.

Keys should start with the page name so pages don't collide, e.g.
`("stocks", "info", "AAPL")`.
"""

import threading
import time
from typing import Callable, Hashable

_cache: dict[Hashable, tuple[float, object]] = {}
_lock = threading.Lock()


def cached(
    key: Hashable, ttl: float, fetch: Callable[[], object], refresh: bool = False
):
    """Return a cached value, fetching it when missing, expired, or refreshed."""
    with _lock:
        hit = _cache.get(key)
    if hit and not refresh and time.monotonic() - hit[0] < ttl:
        return hit[1]
    value = fetch()
    with _lock:
        _cache[key] = (time.monotonic(), value)
    return value
