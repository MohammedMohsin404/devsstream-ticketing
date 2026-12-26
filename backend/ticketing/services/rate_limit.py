"""Per-account Redis rate limiting for POST /holds (with process-local fallback for unit tests)."""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict, deque

import redis
from django.conf import settings

logger = logging.getLogger(__name__)

_local_lock = threading.Lock()
_local_buckets: dict[str, deque[float]] = defaultdict(deque)


def reset_local_rate_limits() -> None:
    """Clear in-process fallback rate limit buckets (used in test setup)."""
    with _local_lock:
        _local_buckets.clear()


def check_auth_rate_limit(identifier: str, limit_per_minute: int = 15) -> tuple[bool, int]:
    """Rate-limit authentication attempts per client IP/email to prevent credential stuffing."""
    now = time.time()
    window = 60.0
    key = f"rl:auth:{identifier.strip().lower()[:128]}"
    try:
        client = redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=0.5, socket_timeout=0.5)
        pipe = client.pipeline()
        pipe.zremrangebyscore(key, 0, now - window)
        pipe.zcard(key)
        _, current_count = pipe.execute()
        if current_count >= limit_per_minute:
            oldest = client.zrange(key, 0, 0, withscores=True)
            retry_after = max(1, int(window - (now - oldest[0][1])) + 1) if oldest else 60
            return False, retry_after
        member = f"{now:.6f}-{time.monotonic_ns()}"
        pipe = client.pipeline()
        pipe.zadd(key, {member: now})
        pipe.expire(key, int(window) + 5)
        pipe.execute()
        return True, 0
    except Exception:
        with _local_lock:
            bucket = _local_buckets[key]
            cutoff = now - window
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit_per_minute:
                retry_after = max(1, int(window - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0


def check_hold_rate_limit(user_id: int, limit_per_minute: int | None = None) -> tuple[bool, int]:
    """Check whether user_id may perform POST /holds.

    Returns (allowed, retry_after_seconds).
    Uses Redis sliding window (sorted set) when reachable, falling back to thread-safe
    in-memory sliding window when Redis is temporarily unavailable.
    """
    limit = limit_per_minute if limit_per_minute is not None else settings.HOLD_RATE_LIMIT_PER_MINUTE
    if limit <= 0:
        return True, 0

    now = time.time()
    window = 60.0
    key = f"rl:holds:user:{user_id}"

    try:
        client = redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=0.5, socket_timeout=0.5)
        pipe = client.pipeline()
        pipe.zremrangebyscore(key, 0, now - window)
        pipe.zcard(key)
        _, current_count = pipe.execute()
        if current_count >= limit:
            oldest = client.zrange(key, 0, 0, withscores=True)
            retry_after = max(1, int(window - (now - oldest[0][1])) + 1) if oldest else 60
            return False, retry_after
        member = f"{now:.6f}-{time.monotonic_ns()}"
        pipe = client.pipeline()
        pipe.zadd(key, {member: now})
        pipe.expire(key, int(window) + 5)
        pipe.execute()
        return True, 0
    except Exception as exc:
        logger.debug("Redis rate-limiter unavailable (%s); using local fallback.", exc)
        with _local_lock:
            bucket = _local_buckets[key]
            cutoff = now - window
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                retry_after = max(1, int(window - (now - bucket[0])) + 1)
                return False, retry_after
            bucket.append(now)
            return True, 0
