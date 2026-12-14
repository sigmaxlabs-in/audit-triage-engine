import os
import uuid

import redis
from redis.retry import Retry
from redis.backoff import ExponentialBackoff

from app.agent import transition_ticket
from app.db import get_conn


def make_redis_client():
    """Create Redis client with connection pool tuned for BRPOP long waits."""
    return redis.Redis.from_url(
        os.getenv("REDIS_URL", "redis://redis:6379/0"),
        max_connections=10,
        socket_keepalive=True,
        socket_connect_timeout=5,
        socket_timeout=None,
        retry=Retry(ExponentialBackoff(base=0.1, cap=1.0), 3),
        retry_on_timeout=True,
        health_check_interval=30,
    )


r = make_redis_client()


def run_worker():
    """Consume tickets continuously and replace global r after Redis ConnectionError."""
    global r
    while True:
        try:
            item = r.brpop("triage_queue", timeout=5)
        except redis.exceptions.ConnectionError:
            # Connection dropped — rebuild client and continue
            r = make_redis_client()
            continue

        if item is None:
            continue

        ticket_id = None
        conn = None
        try:
            ticket_id = uuid.UUID(item[1].decode("utf-8"))
            conn = get_conn()
            transition_ticket(
                conn,
                ticket_id,
                "RECEIVED",
                "PROCESSING",
                "triage_worker",
                {},
            )
            conn.commit()
            print(f"Moved ticket {ticket_id} to PROCESSING", flush=True)
        except ValueError as exc:
            if conn is not None:
                conn.rollback()
            print(f"Skipping stale or invalid ticket {ticket_id}: {exc}", flush=True)
        except Exception as exc:
            if conn is not None:
                conn.rollback()
            print(
                f"Ticket {ticket_id} failed and was removed from the at-most-once "
                f"queue: {type(exc).__name__}: {exc}",
                flush=True,
            )
        finally:
            if conn is not None:
                conn.close()


if __name__ == "__main__":
    run_worker()
