"""Byte-budgeted caches + a process memory guard (Render free tier: 512 MB hard limit).

Every in-process cache must be a ``ByteBudgetCache``: LRU eviction by bytes (and optionally entries/TTL),
one oversized item is refused instead of evicting everything, and all caches are registered so the
``MemoryGuard`` can shrink them together when the process nears its limit.
"""
from __future__ import annotations

import gc
import logging
import os
import sys
import threading
import time
import weakref
from collections import OrderedDict
from typing import Any, Callable, Iterator

logger = logging.getLogger("aria")
_MISSING = object()
_REGISTRY: "weakref.WeakSet[ByteBudgetCache]" = weakref.WeakSet()


def sizeof(obj: Any, _depth: int = 0) -> int:
    """Cheap, deterministic size estimate in bytes (good enough for budgeting)."""
    if isinstance(obj, str):
        return 49 + len(obj)
    if isinstance(obj, (bytes, bytearray)):
        return 33 + len(obj)
    if _depth > 4:
        return sys.getsizeof(obj)
    if isinstance(obj, dict):
        return 64 + sum(sizeof(k, _depth + 1) + sizeof(v, _depth + 1) for k, v in obj.items())
    if isinstance(obj, (list, tuple, set, frozenset)):
        return 56 + sum(sizeof(i, _depth + 1) for i in obj)
    return sys.getsizeof(obj)


class ByteBudgetCache:
    """Thread-safe LRU cache with a hard byte budget. Dict-like for easy drop-in use."""

    def __init__(self, name: str, max_bytes: int, max_entries: int | None = None, ttl: float | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        self.name, self.max_bytes, self.max_entries, self.ttl, self._clock = name, int(max_bytes), max_entries, ttl, clock
        self._data: "OrderedDict[Any, tuple[Any, int, float]]" = OrderedDict()
        self._bytes = 0
        self._lock = threading.RLock()
        self.hits = self.misses = self.evictions = self.rejected = 0
        _REGISTRY.add(self)

    # -- internals
    def _drop(self, key: Any) -> None:
        _v, size, _t = self._data.pop(key)
        self._bytes -= size

    def _expired(self, stamp: float) -> bool:
        return self.ttl is not None and (self._clock() - stamp) > self.ttl

    def _evict_to(self, limit_bytes: int, limit_entries: int | None) -> None:
        while self._data and (self._bytes > limit_bytes or (limit_entries is not None and len(self._data) > limit_entries)):
            self._drop(next(iter(self._data)))
            self.evictions += 1

    # -- public API
    def get(self, key: Any, default: Any = None) -> Any:
        with self._lock:
            item = self._data.get(key, _MISSING)
            if item is _MISSING or self._expired(item[2]):
                if item is not _MISSING:
                    self._drop(key)
                self.misses += 1
                return default
            self._data.move_to_end(key)
            self.hits += 1
            return item[0]

    def put(self, key: Any, value: Any) -> bool:
        """Store a value; returns False (and stores nothing) if it alone exceeds the whole budget."""
        size = sizeof(key) + sizeof(value) + 96
        with self._lock:
            if size > self.max_bytes:
                self.rejected += 1
                logger.warning("[Cache:%s] item of %d bytes exceeds budget %d; not cached", self.name, size, self.max_bytes)
                return False
            if key in self._data:
                self._drop(key)
            self._data[key] = (value, size, self._clock())
            self._bytes += size
            self._evict_to(self.max_bytes, self.max_entries)
            return True

    def shrink(self, fraction: float) -> int:
        """Evict oldest entries until usage <= fraction * budget. Returns bytes freed."""
        with self._lock:
            before = self._bytes
            self._evict_to(int(self.max_bytes * max(0.0, min(1.0, fraction))), None)
            return before - self._bytes

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self._bytes = 0

    def stats(self) -> dict:
        with self._lock:
            return {"name": self.name, "entries": len(self._data), "bytes": self._bytes, "max_bytes": self.max_bytes,
                    "hits": self.hits, "misses": self.misses, "evictions": self.evictions, "rejected": self.rejected}

    # -- dict-like helpers
    def __contains__(self, key: Any) -> bool:
        with self._lock:
            item = self._data.get(key, _MISSING)
            if item is _MISSING:
                return False
            if self._expired(item[2]):
                self._drop(key)
                return False
            return True

    def __getitem__(self, key: Any) -> Any:
        v = self.get(key, _MISSING)
        if v is _MISSING:
            raise KeyError(key)
        return v

    def __setitem__(self, key: Any, value: Any) -> None:
        self.put(key, value)

    def __delitem__(self, key: Any) -> None:
        with self._lock:
            if key not in self._data:
                raise KeyError(key)
            self._drop(key)

    def pop(self, key: Any, default: Any = None) -> Any:
        with self._lock:
            if key in self._data:
                v = self._data[key][0]
                self._drop(key)
                return v
            return default

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def __iter__(self) -> Iterator[Any]:
        with self._lock:
            return iter(list(self._data))


def all_caches() -> list[ByteBudgetCache]:
    return list(_REGISTRY)


def total_cache_bytes() -> int:
    return sum(c.stats()["bytes"] for c in all_caches())


def shrink_all(fraction: float = 0.5) -> int:
    return sum(c.shrink(fraction) for c in all_caches())


def budget_from_env(name: str, default_kb: int) -> int:
    """Cache budget in bytes from JARVIS_CACHE_<NAME>_KB (bad values fall back to the default)."""
    raw = os.getenv(f"JARVIS_CACHE_{name.upper()}_KB", "").strip()
    try:
        kb = int(raw) if raw else default_kb
    except ValueError:
        logger.warning("[Cache] JARVIS_CACHE_%s_KB is not an integer; using %d", name.upper(), default_kb)
        kb = default_kb
    return max(16, kb) * 1024


def rss_mb() -> float:
    try:
        with open("/proc/self/status") as fh:
            for line in fh:
                if line.startswith("VmRSS"):
                    return int(line.split()[1]) / 1024
    except OSError:
        pass
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    except Exception:
        return 0.0


class MemoryGuard:
    """Shrinks every cache when RSS passes the soft limit; reports critical past the hard limit.

    Render free tier = 512 MB. Defaults keep peak under 400 MB (soft 380) with headroom (hard 450).
    """

    def __init__(self, rss_fn: Callable[[], float] = rss_mb, clock: Callable[[], float] = time.monotonic,
                 min_interval: float = 5.0) -> None:
        self._rss, self._clock, self.min_interval = rss_fn, clock, min_interval
        self._last = -1e9
        self.last_state = "ok"
        self.shrinks = 0

    @property
    def soft_mb(self) -> float:
        return float(os.getenv("JARVIS_MEMORY_SOFT_MB", "380") or 380)

    @property
    def hard_mb(self) -> float:
        return float(os.getenv("JARVIS_MEMORY_HARD_MB", "450") or 450)

    def check(self, force: bool = False) -> str:
        now = self._clock()
        if not force and now - self._last < self.min_interval:
            return self.last_state
        self._last = now
        rss = self._rss()
        if rss >= self.hard_mb:
            freed = shrink_all(0.0)
            gc.collect()
            self.shrinks += 1
            self.last_state = "critical"
            logger.error("[MemoryGuard] CRITICAL rss=%.0f MB >= %.0f MB; all caches dropped (%d bytes)", rss, self.hard_mb, freed)
        elif rss >= self.soft_mb:
            freed = shrink_all(0.25)
            gc.collect()
            self.shrinks += 1
            self.last_state = "shrunk"
            logger.warning("[MemoryGuard] rss=%.0f MB >= %.0f MB; caches shrunk (%d bytes freed)", rss, self.soft_mb, freed)
        else:
            self.last_state = "ok"
        return self.last_state

    def status(self) -> dict:
        return {"rss_mb": round(self._rss(), 1), "soft_mb": self.soft_mb, "hard_mb": self.hard_mb,
                "state": self.last_state, "cache_bytes": total_cache_bytes(), "shrinks": self.shrinks}


MEMORY_GUARD = MemoryGuard()
