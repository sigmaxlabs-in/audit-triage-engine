import asyncio
import json
import os
import time
import uuid
from typing import Any

import redis
from redis.retry import Retry
from redis.backoff import ExponentialBackoff

from app.agent import (
    RoutingOutcome,
    TriageOutcome,
    decide_next_state,
    gather_mcp_context,
    record_context_gathered,
    run_triage_with_retries,
    transition_ticket,
)
from app.db import get_conn, log_audit_event

TRIAGE_QUEUE_KEY = "triage_queue"
DELAYED_QUEUE_KEY = "triage_delayed_queue"
RATE_LIMIT_FALLBACK_SECONDS = 60.0
MAX_DUE_TICKETS_PER_PASS = 100

PROMOTE_DUE_TICKETS_SCRIPT = """
local due = redis.call(
    'ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1], 'LIMIT', 0, ARGV[2]
)
for _, ticket_id in ipairs(due) do
    if redis.call('ZREM', KEYS[1], ticket_id) == 1 then
        redis.call('LPUSH', KEYS[2], ticket_id)
    end
end
return #due
"""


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


def triage_and_route(
    ticket: dict[str, Any], context: dict[str, Any]
) -> tuple[TriageOutcome, dict[str, Any], RoutingOutcome]:
    outcome = run_triage_with_retries(ticket, context)
    triage_data = (
        outcome.decision.model_dump(mode="json")
        if outcome.decision is not None
        else {}
    )
    triage_data["triage_reason"] = outcome.reason
    if outcome.retry_after_seconds is not None:
        triage_data["retry_after_seconds"] = outcome.retry_after_seconds
    if context.get("tool_errors"):
        triage_data["tool_errors"] = context["tool_errors"]

    routing = decide_next_state(triage_data, ticket["description"])
    return outcome, triage_data, routing


def _update_triage_result(
    conn: Any,
    ticket_id: uuid.UUID,
    triage_data: dict[str, Any],
    from_state: str,
) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE tickets
            SET triage_result = %s::jsonb
            WHERE id = %s AND status = %s
            RETURNING id
            """,
            (json.dumps(triage_data), ticket_id, from_state),
        )
        if cur.fetchone() is None:
            raise ValueError(
                f"Ticket {ticket_id} is missing or no longer in {from_state}"
            )


def _persist_deferred_result(
    ticket_id: uuid.UUID, triage_data: dict[str, Any], delay_seconds: float
) -> None:
    conn = get_conn()
    try:
        _update_triage_result(conn, ticket_id, triage_data, "CONTEXT_GATHERED")
        log_audit_event(
            conn,
            ticket_id,
            "CONTEXT_GATHERED",
            "CONTEXT_GATHERED",
            "triage_worker",
            {
                "triage_reason": "llm_rate_limited",
                "deferred_seconds": delay_seconds,
            },
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _persist_routed_result(
    ticket_id: uuid.UUID,
    triage_data: dict[str, Any],
    routing_state: str,
    routing_reason: str,
    triage_reason: str,
) -> None:
    conn = get_conn()
    try:
        _update_triage_result(conn, ticket_id, triage_data, "CONTEXT_GATHERED")
        transition_ticket(
            conn,
            ticket_id,
            "CONTEXT_GATHERED",
            "TRIAGED",
            "triage_worker",
            {"triage_reason": triage_reason},
        )
        transition_ticket(
            conn,
            ticket_id,
            "TRIAGED",
            routing_state,
            "triage_worker",
            {
                "routing_reason": routing_reason,
                "triage_reason": triage_reason,
            },
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _mark_failed(
    ticket_id: uuid.UUID, current_state: str, error: Exception
) -> None:
    if current_state not in {"RECEIVED", "PROCESSING", "CONTEXT_GATHERED"}:
        return
    conn = get_conn()
    try:
        transition_ticket(
            conn,
            ticket_id,
            current_state,
            "FAILED",
            "triage_worker",
            {"error": f"{type(error).__name__}: {error}"},
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def promote_due_tickets(
    redis_client: redis.Redis, now: float | None = None
) -> int:
    current_time = time.time() if now is None else now
    return int(
        redis_client.eval(
            PROMOTE_DUE_TICKETS_SCRIPT,
            2,
            DELAYED_QUEUE_KEY,
            TRIAGE_QUEUE_KEY,
            current_time,
            MAX_DUE_TICKETS_PER_PASS,
        )
    )


def process_ticket(ticket_id: uuid.UUID) -> None:
    current_state: str | None = None
    try:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, service_name, description, status
                    FROM tickets
                    WHERE id = %s
                    """,
                    (ticket_id,),
                )
                ticket = cur.fetchone()
        finally:
            conn.close()

        if ticket is None:
            print(f"Skipping missing ticket {ticket_id}", flush=True)
            return

        current_state = ticket["status"]
        if current_state == "RECEIVED":
            conn = get_conn()
            try:
                transition_ticket(
                    conn,
                    ticket_id,
                    "RECEIVED",
                    "PROCESSING",
                    "triage_worker",
                    {},
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            current_state = "PROCESSING"
        elif current_state not in {"PROCESSING", "CONTEXT_GATHERED"}:
            print(
                f"Skipping ticket {ticket_id} in state {current_state}",
                flush=True,
            )
            return

        context = asyncio.run(
            gather_mcp_context(
                str(ticket_id),
                ticket["service_name"],
                ticket["description"],
            )
        )
        if current_state == "PROCESSING":
            record_context_gathered(str(ticket_id), context)
            current_state = "CONTEXT_GATHERED"

        outcome, triage_data, routing = triage_and_route(ticket, context)
        if outcome.reason == "llm_rate_limited":
            delay_seconds = (
                outcome.retry_after_seconds
                if outcome.retry_after_seconds is not None
                else RATE_LIMIT_FALLBACK_SECONDS
            )
            triage_data["retry_after_seconds"] = delay_seconds
            _persist_deferred_result(ticket_id, triage_data, delay_seconds)
            r.zadd(
                DELAYED_QUEUE_KEY,
                {str(ticket_id): time.time() + delay_seconds},
            )
            print(
                f"Deferred ticket {ticket_id} for {delay_seconds:.2f}s "
                "after provider rate limit",
                flush=True,
            )
            return

        triage_data["routing_state"] = routing.state
        triage_data["routing_reason"] = routing.reason
        _persist_routed_result(
            ticket_id,
            triage_data,
            routing.state,
            routing.reason,
            outcome.reason,
        )
        current_state = routing.state
        print(
            f"Ticket {ticket_id} routed to {routing.state}: {routing.reason}",
            flush=True,
        )
    except Exception as exc:
        if current_state is not None:
            try:
                _mark_failed(ticket_id, current_state, exc)
            except Exception as mark_failed_error:
                print(
                    f"Could not mark ticket {ticket_id} FAILED: "
                    f"{type(mark_failed_error).__name__}: {mark_failed_error}",
                    flush=True,
                )
        raise


def run_worker():
    """Consume tickets continuously and replace global r after Redis ConnectionError."""
    global r
    while True:
        try:
            promote_due_tickets(r)
            item = r.brpop(TRIAGE_QUEUE_KEY, timeout=5)
        except redis.exceptions.ConnectionError:
            # Connection dropped — rebuild client and continue
            r = make_redis_client()
            continue

        if item is None:
            continue

        try:
            ticket_id = uuid.UUID(item[1].decode("utf-8"))
        except ValueError as exc:
            print(f"Skipping invalid queue item: {exc}", flush=True)
            continue

        try:
            process_ticket(ticket_id)
        except Exception as exc:
            print(
                f"Ticket {ticket_id} processing failed: "
                f"{type(exc).__name__}: {exc}",
                flush=True,
            )


if __name__ == "__main__":
    run_worker()
