"""Injectable server clock.

Every time-dependent rule in the backend must call get_now() instead of
datetime.now() / timezone.now() / time.time(). Tests can override or freeze
the server clock deterministically using override_now(...).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

DHAKA_TZ = ZoneInfo("Asia/Dhaka")

_thread_local = threading.local()
_global_clock_fn: Callable[[], datetime] | None = None
_global_lock = threading.Lock()


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def get_now() -> datetime:
    """Return the current server timestamp as a timezone-aware UTC datetime."""
    local_fn = getattr(_thread_local, "clock_fn", None)
    if local_fn is not None:
        return _ensure_utc(local_fn())
    if _global_clock_fn is not None:
        return _ensure_utc(_global_clock_fn())
    return datetime.now(timezone.utc)


def get_now_dhaka() -> datetime:
    """Return the current server timestamp converted to Asia/Dhaka."""
    return get_now().astimezone(DHAKA_TZ)


def get_unix_timestamp() -> int:
    """Return current server Unix timestamp in integer seconds."""
    return int(get_now().timestamp())


def set_global_clock(target: datetime | Callable[[], datetime] | None) -> None:
    """Set a process-wide clock override (primarily for tests/CLI scripts)."""
    global _global_clock_fn
    with _global_lock:
        if target is None:
            _global_clock_fn = None
        elif callable(target):
            _global_clock_fn = lambda: _ensure_utc(target())  # noqa: E731
        else:
            fixed = _ensure_utc(target)
            _global_clock_fn = lambda: fixed  # noqa: E731


@contextmanager
def override_now(target: datetime | Callable[[], datetime], *, global_override: bool = False) -> Iterator[None]:
    """Freeze or override get_now() within a context block."""
    if callable(target):
        fn: Callable[[], datetime] = lambda: _ensure_utc(target())  # noqa: E731
    else:
        fixed = _ensure_utc(target)
        fn = lambda: fixed  # noqa: E731

    if global_override:
        global _global_clock_fn
        with _global_lock:
            prev = _global_clock_fn
            _global_clock_fn = fn
        try:
            yield
        finally:
            with _global_lock:
                _global_clock_fn = prev
    else:
        prev_local = getattr(_thread_local, "clock_fn", None)
        _thread_local.clock_fn = fn
        try:
            yield
        finally:
            _thread_local.clock_fn = prev_local
