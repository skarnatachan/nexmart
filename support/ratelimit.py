"""Per-user fixed-window rate limiting on top of Django's cache.

Each chat POST can trigger several paid Claude calls (support -> manager -> risk agent), so
limits are applied per authenticated user before any model call is made.
"""
import time

from django.conf import settings
from django.core.cache import cache


def _hit(key, window):
    """Count one hit in the current window. Returns (count, seconds_until_window_resets)."""
    now = int(time.time())
    bucket = now // window
    cache_key = f"rl:{key}:{window}:{bucket}"
    # add() is a no-op when the key exists, so the TTL is only set by the first hit.
    cache.add(cache_key, 0, timeout=window)
    try:
        count = cache.incr(cache_key)
    except ValueError:  # key expired between add() and incr()
        cache.add(cache_key, 1, timeout=window)
        count = 1
    return count, (bucket + 1) * window - now


def check_chat_limit(user_id):
    """Returns None if the request is allowed, else the number of seconds to wait."""
    for window, limit in settings.SUPPORT_CHAT_RATE_LIMITS:
        count, retry_after = _hit(f"chat:{user_id}", window)
        if count > limit:
            return retry_after
    return None
