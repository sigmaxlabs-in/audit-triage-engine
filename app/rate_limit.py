"""Small Redis fixed-window rate limiter for abusive request bursts."""

import time


def is_rate_limited(
    redis_client, key: str, limit: int, window_seconds: int = 60
) -> bool:
    """Return True when the current window exceeds limit.

    shortcut: fails open on Redis errors so an outage does not take down the API;
    use edge/WAF rate limits for hard protection.
    """
    if limit <= 0:
        return False
    try:
        count = int(redis_client.incr(key))
        if count == 1:
            redis_client.expire(key, window_seconds)
        return count > limit
    except Exception:
        try:
            redis_client.delete(key)
        except Exception:
            pass
        return False


def current_window_key(prefix: str, identity: str, window_seconds: int = 60) -> str:
    return f"{prefix}:{identity}:{int(time.time() // window_seconds)}"
