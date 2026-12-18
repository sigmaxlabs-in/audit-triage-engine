import math
import time
from typing import Any


WORKER_HEARTBEAT_KEY = "worker:heartbeat"
WORKER_HEARTBEAT_STALE_AFTER_SECONDS = 120


def _parse_heartbeat_timestamp(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, bytes):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
    try:
        timestamp = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(timestamp) or timestamp <= 0:
        return None
    return timestamp


def worker_heartbeat_status(
    redis_client: Any, now: float | None = None
) -> dict[str, Any]:
    """Return worker liveness based on the Redis heartbeat timestamp."""
    current_time = time.time() if now is None else float(now)
    try:
        raw = redis_client.get(WORKER_HEARTBEAT_KEY)
    except Exception as exc:
        return {
            "status": "unknown",
            "age_seconds": None,
            "detail": f"{type(exc).__name__}: {exc}",
        }
    timestamp = _parse_heartbeat_timestamp(raw)
    if timestamp is None:
        return {
            "status": "stale",
            "age_seconds": None,
            "detail": "worker heartbeat missing",
        }
    age_seconds = max(0, int(current_time - timestamp))
    if age_seconds > WORKER_HEARTBEAT_STALE_AFTER_SECONDS:
        return {
            "status": "stale",
            "age_seconds": age_seconds,
            "detail": "worker heartbeat older than threshold",
        }
    return {"status": "ok", "age_seconds": age_seconds, "detail": None}
