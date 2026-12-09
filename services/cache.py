"""Short-lived in-process TTL cache for read-only analytics payloads.

Dashboard and intelligence summary rebuild many aggregates on every call. The
numbers only change on a write, so a five second cache removes repeated work
when a user flips between views. Every successful write clears the cache through
the HTTP middleware in ``app.py``, so a stock move is visible at once.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

DEFAULT_TTL_SECONDS = 5.0

_lock = threading.Lock()
_entries: dict[str, tuple[float, Any]] = {}
_hits = 0
_misses = 0


def get(key: str, *, now: float | None = None) -> Any | None:
    """Return a cached value, or None when the key is missing or expired."""
    global _hits, _misses
    current = time.monotonic() if now is None else now
    with _lock:
        entry = _entries.get(key)
        if entry is None or entry[0] <= current:
            _entries.pop(key, None)
            _misses += 1
            return None
        _hits += 1
        return entry[1]


def set(key: str, value: Any, ttl: float = DEFAULT_TTL_SECONDS) -> None:
    """Store a value for ``ttl`` seconds."""
    with _lock:
        _entries[key] = (time.monotonic() + ttl, value)


def cached(key: str, producer: Callable[[], Any], ttl: float = DEFAULT_TTL_SECONDS) -> Any:
    """Return the cached value for ``key``, building it with ``producer`` on a miss."""
    value = get(key)
    if value is not None:
        return value
    value = producer()
    set(key, value, ttl=ttl)
    return value


def clear() -> None:
    """Drop every entry; called after any successful write."""
    with _lock:
        _entries.clear()


def stats() -> dict[str, int]:
    """Return counters for diagnostics and tests."""
    with _lock:
        return {"entries": len(_entries), "hits": _hits, "misses": _misses}
