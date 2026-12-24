#!/usr/bin/env python3
"""Chaos tests: crash recovery, sweep boundaries, duplicate delivery, dependency failures."""

import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import redis
from app.db import get_conn
from workers.triage_worker import (
    DELAYED_QUEUE_KEY,
    PROCESSING_QUEUE_KEY,
    RECOVERY_STALE_AFTER_SECONDS,
    TRIAGE_QUEUE_KEY,
    _update_triage_result,
    process_ticket,
    recover_stale_tickets,
)

# Isolated Redis DB so tests never touch the live worker's queue (db 0)
CHAOS_REDIS_DB = 15


def _chaos_redis_url() -> str:
    url = os.getenv("REDIS_URL", "redis://redis:6379/0")
    return url[: url.rfind("/") + 1] + str(CHAOS_REDIS_DB)


def get_chaos_redis() -> redis.Redis:
    return redis.Redis.from_url(_chaos_redis_url(), decode_responses=True)


def _clean_queues(r: redis.Redis) -> None:
    for key in (TRIAGE_QUEUE_KEY, PROCESSING_QUEUE_KEY, DELAYED_QUEUE_KEY):
        r.delete(key)


def _create_ticket(status: str = "RECEIVED") -> str:
    ticket_id = uuid.uuid4()
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO tickets (id, idempotency_key, service_name, description, status)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (ticket_id, f"chaos-{uuid.uuid4()}", "quality",
                 "Chaos test ticket", status),
            )
        conn.commit()
    finally:
        conn.close()
    return str(ticket_id)


def _add_event(ticket_id: str, from_state, to_state: str, created_at: datetime) -> None:
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO audit_events (event_id, ticket_id, from_state, to_state, actor, details, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (uuid.uuid4(), ticket_id, from_state, to_state, "chaos_test",
                 '{"chaos": true}', created_at),
            )
        conn.commit()
    finally:
        conn.close()


def _set_status(ticket_id: str, status: str) -> None:
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE tickets SET status = %s WHERE id = %s", (status, ticket_id))
        conn.commit()
    finally:
        conn.close()


def _queue_items(r: redis.Redis, key: str, ticket_id: str) -> list:
    return [t for t in r.lrange(key, 0, -1) if t == ticket_id]


def test_crash_mid_dequeue():
    """A worker process killed after moving a ticket to processing loses nothing."""
    r = get_chaos_redis()
    _clean_queues(r)
    ticket_id = _create_ticket("RECEIVED")
    _add_event(ticket_id, "RECEIVED", "RECEIVED", datetime.now(timezone.utc))
    r.lpush(TRIAGE_QUEUE_KEY, ticket_id)

    # Subprocess performs the real worker blmove, then dies without cleanup (SIGKILL-like)
    crash_code = (
        "import os, redis\n"
        "url = os.environ['CHAOS_REDIS_URL']\n"
        "r = redis.Redis.from_url(url, decode_responses=True)\n"
        "item = r.blmove('triage_queue', 'triage_processing', timeout=5, src='RIGHT', dest='LEFT')\n"
        "os._exit(137 if item else 2)\n"
    )
    env = dict(os.environ, CHAOS_REDIS_URL=_chaos_redis_url())
    result = subprocess.run([sys.executable, "-c", crash_code], env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 137, f"expected crash exit 137, got {result.returncode}: {result.stderr}"
    assert _queue_items(r, PROCESSING_QUEUE_KEY, ticket_id) == [ticket_id], "ticket not left in processing after crash"
    assert _queue_items(r, TRIAGE_QUEUE_KEY, ticket_id) == []

    # Recovery sweep at a future time must requeue the orphaned processing ticket
    future = datetime.now(timezone.utc) + timedelta(seconds=RECOVERY_STALE_AFTER_SECONDS + 60)
    recover_stale_tickets(r, now=future)
    assert _queue_items(r, TRIAGE_QUEUE_KEY, ticket_id) == [ticket_id], "crashed ticket not requeued"
    assert _queue_items(r, PROCESSING_QUEUE_KEY, ticket_id) == [], "crashed ticket still in processing"

    # Repeated sweep is idempotent: no duplicate queue entry
    before = len(_queue_items(r, TRIAGE_QUEUE_KEY, ticket_id))
    recover_stale_tickets(r, now=future + timedelta(seconds=60))
    assert len(_queue_items(r, TRIAGE_QUEUE_KEY, ticket_id)) == before == 1, "duplicate queue entry"

    _set_status(ticket_id, "FAILED")
    _clean_queues(r)
    print("✅ Crash mid-dequeue recovered, no duplicate queue entry")
    return True


def test_sweep_boundaries():
    """Fresh, terminal, and not-yet-due tickets are not requeued; stale ones are."""
    r = get_chaos_redis()
    _clean_queues(r)
    now = datetime.now(timezone.utc)
    old = now - timedelta(seconds=RECOVERY_STALE_AFTER_SECONDS + 60)

    fresh_id = _create_ticket("PROCESSING")
    _add_event(fresh_id, "RECEIVED", "PROCESSING", now)

    stale_id = _create_ticket("PROCESSING")
    _add_event(stale_id, "RECEIVED", "PROCESSING", old)

    terminal_id = _create_ticket("PENDING_APPROVAL")
    _add_event(terminal_id, "PROCESSING", "PENDING_APPROVAL", old)

    delayed_id = _create_ticket("CONTEXT_GATHERED")
    retry_at = (now + timedelta(seconds=600)).timestamp()
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE tickets SET triage_result = %s::jsonb WHERE id = %s",
                ('{"triage_reason": "llm_rate_limited", "retry_at_epoch": %s}' % retry_at, delayed_id),
            )
        conn.commit()
    finally:
        conn.close()
    _add_event(delayed_id, "PROCESSING", "CONTEXT_GATHERED", old)

    recover_stale_tickets(r, now=now)
    assert _queue_items(r, TRIAGE_QUEUE_KEY, fresh_id) == [], "fresh PROCESSING ticket was requeued"
    assert _queue_items(r, TRIAGE_QUEUE_KEY, stale_id) == [stale_id], "stale PROCESSING ticket was not requeued"
    assert _queue_items(r, TRIAGE_QUEUE_KEY, terminal_id) == [], "terminal ticket was resurrected"
    assert _queue_items(r, TRIAGE_QUEUE_KEY, delayed_id) == [], "not-yet-due rate-limited ticket was requeued"

    # Once retry time passes, the deferred ticket becomes eligible
    recover_stale_tickets(r, now=now + timedelta(seconds=601))
    assert _queue_items(r, TRIAGE_QUEUE_KEY, delayed_id) == [delayed_id], "due rate-limited ticket not requeued"

    for tid in (fresh_id, stale_id, terminal_id, delayed_id):
        _set_status(tid, "FAILED")
    _clean_queues(r)
    print("✅ Sweep boundaries: fresh/terminal/delayed skipped, stale/due recovered")
    return True


def test_duplicate_delivery_idempotent():
    """Duplicate delivery of a terminal ticket does not write again; stale writes are rejected."""
    r = get_chaos_redis()
    _clean_queues(r)
    ticket_id = _create_ticket("PENDING_APPROVAL")
    _add_event(ticket_id, "PROCESSING", "PENDING_APPROVAL", datetime.now(timezone.utc))

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM audit_events WHERE ticket_id = %s", (ticket_id,))
            before = cur.fetchone()["n"]
    finally:
        conn.close()

    # Deliver twice: both must be no-ops for a terminal ticket
    r.lpush(TRIAGE_QUEUE_KEY, ticket_id, ticket_id)
    process_ticket(uuid.UUID(ticket_id))
    process_ticket(uuid.UUID(ticket_id))

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM tickets WHERE id = %s", (ticket_id,))
            assert cur.fetchone()["status"] == "PENDING_APPROVAL", "terminal state changed"
            cur.execute("SELECT COUNT(*) AS n FROM audit_events WHERE ticket_id = %s", (ticket_id,))
            after = cur.fetchone()["n"]
        assert after == before, f"duplicate delivery wrote audit events: {before} -> {after}"

        # A stale worker trying to update after state changed must fail, not overwrite
        try:
            _update_triage_result(conn, uuid.UUID(ticket_id), {"x": 1}, "CONTEXT_GATHERED")
            conn.rollback()
            raise AssertionError("stale update overwrote a non-matching state")
        except ValueError:
            conn.rollback()
    finally:
        conn.close()

    _set_status(ticket_id, "FAILED")
    _clean_queues(r)
    print("✅ Duplicate delivery no-op; stale state update rejected")
    return True


def test_dependency_failures_surface():
    """Redis/DB failures at intake or claim raise and leave the ticket recoverable."""
    from types import SimpleNamespace
    from unittest.mock import patch
    import psycopg
    from app.main import create_ticket
    from app.queue import claim_ticket
    from app.db import get_conn
    from app.auth import Principal

    submitter = Principal("submitter", "chaos-test")

    r = get_chaos_redis()
    _clean_queues(r)
    idem = f"chaos-intake-{uuid.uuid4()}"
    response = SimpleNamespace(status_code=201, headers={})
    payload = SimpleNamespace(service_name="quality", description="Chaos intake failure test ticket")

    # Redis down during enqueue: error surfaces, but committed ticket is not lost
    with patch("app.main.enqueue_ticket", side_effect=redis.exceptions.ConnectionError("redis down")):
        try:
            create_ticket(payload, response, idempotency_key=idem, principal=submitter)
            raise AssertionError("intake silently succeeded with Redis down")
        except redis.exceptions.ConnectionError:
            pass

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, status FROM tickets WHERE idempotency_key = %s", (idem,))
            row = cur.fetchone()
            assert row is not None, "ticket lost after enqueue failure"
            assert row["status"] == "RECEIVED", row["status"]
            ticket_id = str(row["id"])
    finally:
        conn.close()

    # Sweep in the future so the just-created audit event is stale
    future = datetime.now(timezone.utc) + timedelta(seconds=RECOVERY_STALE_AFTER_SECONDS + 120)
    recover_stale_tickets(r, now=future)
    assert _queue_items(r, TRIAGE_QUEUE_KEY, ticket_id) == [ticket_id], "un-enqueued ticket not recovered"

    # DB down during intake: error surfaces (no silent success)
    with patch("app.main.get_conn", side_effect=psycopg.OperationalError("db down")):
        try:
            create_ticket(payload, response, idempotency_key=idem + "-db", principal=submitter)
            raise AssertionError("intake silently succeeded with DB down")
        except psycopg.OperationalError:
            pass

    # Redis down during claim: raises instead of reporting a false claim
    class DownRedis:
        def set(self, *args, **kwargs):
            raise redis.exceptions.ConnectionError("redis down")

    try:
        claim_ticket(DownRedis(), ticket_id, "Priya")
        raise AssertionError("claim silently succeeded with Redis down")
    except redis.exceptions.ConnectionError:
        pass

    _set_status(ticket_id, "FAILED")
    _clean_queues(r)
    print("✅ Dependency failures surface; committed ticket recoverable; no false claim")
    return True


TESTS = [
    test_crash_mid_dequeue,
    test_sweep_boundaries,
    test_duplicate_delivery_idempotent,
    test_dependency_failures_surface,
]


if __name__ == "__main__":
    try:
        for test in TESTS:
            test()
        print("✅ All chaos tests passed!")
        sys.exit(0)
    except Exception as e:
        print(f"❌ Chaos test failed: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
