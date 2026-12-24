import asyncio
import hashlib
import hmac
import json
import logging
import math
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import psycopg
import redis
from prometheus_client import start_http_server
from redis.retry import Retry
from redis.backoff import ExponentialBackoff

from app.agent import (
    MAX_RETRY_AFTER_SECONDS,
    RoutingOutcome,
    TriageOutcome,
    decide_next_state,
    gather_mcp_context,
    record_context_gathered,
    run_triage_with_retries,
    transition_ticket,
)
from app.db import get_conn, log_audit_event
from app.heartbeat import WORKER_HEARTBEAT_KEY
from app.rag import current_sop_version
from app.metrics import (
    llm_validation_retries_total,
    tickets_total,
    triage_abandoned_total,
    triage_duration_seconds,
    worker_heartbeat_timestamp_seconds,
    worker_processing_depth,
    worker_queue_depth,
)

logger = logging.getLogger(__name__)

TRIAGE_QUEUE_KEY = "triage_queue"
PROCESSING_QUEUE_KEY = "triage_processing"
DELAYED_QUEUE_KEY = "triage_delayed_queue"
RATE_LIMIT_FALLBACK_SECONDS = 60.0
MAX_RATE_LIMIT_DEFERRALS = 3
RECOVERY_STALE_AFTER_SECONDS = 300
RECOVERY_SWEEP_INTERVAL_SECONDS = 60
MAX_DUE_TICKETS_PER_PASS = 100
NOTIFY_QUEUE_KEY = "notify_queue"
NOTIFY_DLQ_KEY = "notify_dlq"
NOTIFY_MAX_ATTEMPTS = 3
NOTIFY_TIMEOUT_SECONDS = 5.0
MAX_EVIDENCE_MATCHES = 5
MAX_EVIDENCE_SNIPPET_CHARS = 240
MAX_EVIDENCE_ERROR_CHARS = 200
WORKER_HEARTBEAT_TTL_SECONDS = 180

PROMOTE_DUE_TICKETS_SCRIPT = """
local due = redis.call(
    'ZRANGEBYSCORE', KEYS[1], '-inf', ARGV[1], 'LIMIT', 0, ARGV[2]
)
local promoted = 0
for _, ticket_id in ipairs(due) do
    if redis.call('LPOS', KEYS[2], ticket_id) or
       redis.call('LPOS', KEYS[3], ticket_id) then
        redis.call('ZREM', KEYS[1], ticket_id)
    elseif redis.call('ZREM', KEYS[1], ticket_id) == 1 then
        redis.call('LPUSH', KEYS[2], ticket_id)
        promoted = promoted + 1
    end
end
return promoted
"""

REQUEUE_STALE_TICKET_SCRIPT = """
local ticket_id = ARGV[1]
if redis.call('LPOS', KEYS[1], ticket_id) then
    return 0
end
local in_processing = redis.call('LPOS', KEYS[2], ticket_id)
if in_processing and ARGV[2] ~= '1' then
    return 0
end
redis.call('ZREM', KEYS[3], ticket_id)
if in_processing then
    redis.call('LREM', KEYS[2], 1, ticket_id)
end
redis.call('LPUSH', KEYS[1], ticket_id)
return 1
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


def _bounded_text(value: Any, limit: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    normalized = " ".join(value.split())
    if len(normalized) <= limit:
        return normalized
    return normalized[:limit].rstrip() + "…"


def _bounded_count(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def build_evidence_snapshot(context: dict[str, Any]) -> dict[str, Any]:
    """Keep only bounded SOP metadata/snippets and counts, never raw ticket text."""
    raw_matches = context.get("sop_matches")
    matches: list[dict[str, Any]] = []
    if isinstance(raw_matches, list):
        for match in raw_matches[:MAX_EVIDENCE_MATCHES]:
            if not isinstance(match, dict):
                continue
            item: dict[str, Any] = {
                "chunk_id": _bounded_text(match.get("chunk_id"), 120),
                "sop_id": _bounded_text(match.get("sop_id"), 64),
                "section": _bounded_text(match.get("section"), 160),
                "snippet": _bounded_text(
                    match.get("content"), MAX_EVIDENCE_SNIPPET_CHARS
                ),
            }
            score = match.get("rrf_score")
            if (
                isinstance(score, (int, float))
                and not isinstance(score, bool)
                and math.isfinite(score)
            ):
                item["rrf_score"] = round(float(score), 6)
            matches.append(item)

    raw_duplicates = context.get("duplicates")
    duplicate_sample_size = (
        min(len(raw_duplicates), 3) if isinstance(raw_duplicates, list) else 0
    )

    raw_tool_errors = context.get("tool_errors")
    tool_errors: dict[str, str] = {}
    if isinstance(raw_tool_errors, dict):
        for name, detail in list(raw_tool_errors.items())[:5]:
            tool_errors[_bounded_text(name, 64)] = _bounded_text(
                detail, MAX_EVIDENCE_ERROR_CHARS
            )

    raw_sla = context.get("sla")
    sla_counts: dict[str, int | None] = {}
    if isinstance(raw_sla, dict):
        for key in ("total_tickets", "high_critical_count"):
            if key in raw_sla:
                sla_counts[key] = _bounded_count(raw_sla.get(key))

    return {
        "sop_matches": matches,
        "duplicate_total": _bounded_count(context.get("duplicate_total")),
        "duplicate_sample_size": duplicate_sample_size,
        "sla_counts": sla_counts,
        "tool_errors": tool_errors,
    }


def triage_and_route(
    ticket: dict[str, Any], context: dict[str, Any]
) -> tuple[TriageOutcome, dict[str, Any], RoutingOutcome]:
    outcome = run_triage_with_retries(ticket, context)
    triage_data = (
        outcome.decision.model_dump(mode="json")
        if outcome.decision is not None
        else {}
    )
    if isinstance(context.get("sop_version"), str) and context["sop_version"].strip():
        triage_data["sop_version"] = context["sop_version"].strip()[:12]
    triage_data["pii_masked"] = outcome.masked
    triage_data["context_injection"] = list(outcome.context_injection)
    triage_data["evidence"] = build_evidence_snapshot(context)
    triage_data["triage_reason"] = outcome.reason
    if outcome.retry_after_seconds is not None:
        triage_data["retry_after_seconds"] = outcome.retry_after_seconds
    if context.get("tool_errors"):
        triage_data["tool_errors"] = context["tool_errors"]

    routing = decide_next_state(
        triage_data, ticket["description"], ticket["service_name"]
    )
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
        if not triage_data.get("sop_version"):
            triage_data["sop_version"] = current_sop_version(conn)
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
                "rate_limit_deferrals": triage_data["rate_limit_deferrals"],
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
    service_name: str | None = None,
) -> None:
    conn = get_conn()
    try:
        if not triage_data.get("sop_version"):
            triage_data["sop_version"] = current_sop_version(conn)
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
        if routing_state == "PENDING_APPROVAL":
            try:
                enqueue_pending_notification(
                    r, str(ticket_id), service_name, routing_reason
                )
            except Exception as exc:
                logger.warning(
                    "Could not enqueue pending-approval notification ticket_id=%s error_type=%s",
                    ticket_id,
                    type(exc).__name__,
                )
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


def record_worker_heartbeat(
    redis_client: redis.Redis, now: float | None = None
) -> float:
    """Publish worker liveness to Redis and Prometheus gauges."""
    current_time = time.time() if now is None else float(now)
    redis_client.set(
        WORKER_HEARTBEAT_KEY,
        f"{current_time:.6f}",
        ex=WORKER_HEARTBEAT_TTL_SECONDS,
    )
    worker_heartbeat_timestamp_seconds.set(current_time)
    waiting = redis_client.llen(TRIAGE_QUEUE_KEY)
    processing = redis_client.llen(PROCESSING_QUEUE_KEY)
    if isinstance(waiting, int) and not isinstance(waiting, bool):
        worker_queue_depth.set(waiting)
    if isinstance(processing, int) and not isinstance(processing, bool):
        worker_processing_depth.set(processing)
    return current_time


def promote_due_tickets(
    redis_client: redis.Redis, now: float | None = None
) -> int:
    current_time = time.time() if now is None else now
    return int(
        redis_client.eval(
            PROMOTE_DUE_TICKETS_SCRIPT,
            3,
            DELAYED_QUEUE_KEY,
            TRIAGE_QUEUE_KEY,
            PROCESSING_QUEUE_KEY,
            current_time,
            MAX_DUE_TICKETS_PER_PASS,
        )
    )


def enqueue_pending_notification(
    redis_client: redis.Redis,
    ticket_id: str,
    service_name: str | None,
    routing_reason: str,
) -> bool:
    if not os.getenv("NOTIFY_WEBHOOK_URL", "").strip():
        return False
    payload = {
        "ticket_id": str(ticket_id),
        "service_name": service_name or "",
        "routing_reason": routing_reason,
        "attempts": 0,
    }
    redis_client.rpush(NOTIFY_QUEUE_KEY, json.dumps(payload, sort_keys=True))
    return True


def send_pending_notifications(
    redis_client: redis.Redis, max_items: int = 10
) -> int:
    url = os.getenv("NOTIFY_WEBHOOK_URL", "").strip()
    if not url:
        return 0
    secret = os.getenv("NOTIFY_WEBHOOK_SECRET", "").strip()
    sent = 0
    for _ in range(max_items):
        raw = redis_client.lpop(NOTIFY_QUEUE_KEY)
        if not raw:
            break
        try:
            item = json.loads(raw)
            if not isinstance(item, dict):
                raise ValueError("notification item is not an object")
        except (ValueError, TypeError):
            redis_client.rpush(NOTIFY_DLQ_KEY, raw)
            continue
        attempts = int(item.get("attempts", 0)) + 1
        body = json.dumps(
            {
                "ticket_id": item.get("ticket_id"),
                "service_name": item.get("service_name"),
                "routing_reason": item.get("routing_reason"),
            },
            sort_keys=True,
        )
        headers = {"Content-Type": "application/json"}
        if secret:
            headers["X-Notification-Signature"] = "sha256=" + hmac.new(
                secret.encode(), body.encode(), hashlib.sha256
            ).hexdigest()
        try:
            response = httpx.post(
                url, content=body.encode(), headers=headers, timeout=NOTIFY_TIMEOUT_SECONDS
            )
            response.raise_for_status()
        except Exception as exc:
            item["attempts"] = attempts
            if attempts >= NOTIFY_MAX_ATTEMPTS:
                item["error"] = str(exc)[:200]
                redis_client.rpush(NOTIFY_DLQ_KEY, json.dumps(item, sort_keys=True))
            else:
                redis_client.rpush(NOTIFY_QUEUE_KEY, json.dumps(item, sort_keys=True))
        else:
            sent += 1
    return sent


def _rate_limit_deferral_count(triage_result: Any) -> int:
    if triage_result is None:
        return 0
    if not isinstance(triage_result, dict):
        return MAX_RATE_LIMIT_DEFERRALS
    count = triage_result.get("rate_limit_deferrals", 0)
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        return MAX_RATE_LIMIT_DEFERRALS
    return count


def recover_stale_tickets(
    redis_client: redis.Redis, now: datetime | None = None
) -> int:
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    stale_before = current_time - timedelta(
        seconds=RECOVERY_STALE_AFTER_SECONDS
    )

    processing_entries = redis_client.lrange(
        PROCESSING_QUEUE_KEY,
        0,
        -1,
    )
    valid_processing_entries = []
    for raw_entry in processing_entries:
        try:
            ticket_id = uuid.UUID(
                raw_entry.decode("utf-8")
                if isinstance(raw_entry, bytes)
                else raw_entry
            )
        except (AttributeError, TypeError, UnicodeDecodeError, ValueError):
            redis_client.lrem(PROCESSING_QUEUE_KEY, 1, raw_entry)
        else:
            valid_processing_entries.append((raw_entry, ticket_id))

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            if valid_processing_entries:
                ticket_ids = list(
                    {ticket_id for _, ticket_id in valid_processing_entries}
                )
                cur.execute(
                    "SELECT id, status FROM tickets WHERE id = ANY(%s)",
                    (ticket_ids,),
                )
                statuses = {
                    row["id"]: row["status"] for row in cur.fetchall()
                }
                active_states = {
                    "RECEIVED",
                    "PROCESSING",
                    "CONTEXT_GATHERED",
                }
                for raw_entry, ticket_id in valid_processing_entries:
                    if statuses.get(ticket_id) not in active_states:
                        redis_client.lrem(
                            PROCESSING_QUEUE_KEY,
                            1,
                            raw_entry,
                        )

            cur.execute(
                """
                SELECT tickets.id,
                       tickets.status,
                       tickets.triage_result,
                       COALESCE(last_event.created_at, tickets.created_at)
                           AS last_activity
                FROM tickets
                LEFT JOIN LATERAL (
                    SELECT created_at
                    FROM audit_events
                    WHERE ticket_id = tickets.id
                    ORDER BY seq DESC
                    LIMIT 1
                ) AS last_event ON TRUE
                WHERE tickets.status IN (
                    'RECEIVED', 'PROCESSING', 'CONTEXT_GATHERED'
                )
                """
            )
            tickets = cur.fetchall()
    finally:
        conn.close()

    recovered = 0
    for ticket in tickets:
        last_activity = ticket["last_activity"]
        if last_activity is None:
            continue
        if last_activity.tzinfo is None:
            last_activity = last_activity.replace(tzinfo=timezone.utc)

        triage_result = ticket["triage_result"]
        if (
            ticket["status"] == "CONTEXT_GATHERED"
            and isinstance(triage_result, dict)
            and triage_result.get("triage_reason") == "llm_rate_limited"
        ):
            retry_at_epoch = triage_result.get("retry_at_epoch")
            if (
                isinstance(retry_at_epoch, bool)
                or not isinstance(retry_at_epoch, (int, float))
                or not math.isfinite(retry_at_epoch)
            ):
                retry_after = triage_result.get("retry_after_seconds")
                if (
                    isinstance(retry_after, bool)
                    or not isinstance(retry_after, (int, float))
                    or not math.isfinite(retry_after)
                    or retry_after < 0
                ):
                    retry_after = RATE_LIMIT_FALLBACK_SECONDS
                retry_after = min(retry_after, MAX_RETRY_AFTER_SECONDS)
                retry_at_epoch = last_activity.timestamp() + retry_after
            if retry_at_epoch > current_time.timestamp():
                continue
            allow_processing = last_activity <= stale_before
        elif last_activity > stale_before:
            continue
        else:
            allow_processing = True

        ticket_id = str(ticket["id"])
        promoted = redis_client.eval(
            REQUEUE_STALE_TICKET_SCRIPT,
            3,
            TRIAGE_QUEUE_KEY,
            PROCESSING_QUEUE_KEY,
            DELAYED_QUEUE_KEY,
            ticket_id,
            "1" if allow_processing else "0",
        )
        recovered += int(promoted)

    return recovered


def process_ticket(ticket_id: uuid.UUID) -> None:
    current_state: str | None = None
    deferred_result_persisted = False
    try:
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, service_name, description, status, triage_result
                    FROM tickets
                    WHERE id = %s
                    """,
                    (ticket_id,),
                )
                ticket = cur.fetchone()
        finally:
            conn.close()

        if ticket is None:
            logger.warning(f"Skipping missing ticket ticket_id={ticket_id}")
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
            logger.warning(
                f"Skipping ticket in non-processable state ticket_id={ticket_id} current_state={current_state}"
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

        # Start timing from context-ready to validated decision
        triage_start = time.perf_counter()

        outcome, triage_data, routing = triage_and_route(ticket, context)
        elapsed = time.perf_counter() - triage_start
        if outcome.decision is not None:
            triage_duration_seconds.observe(elapsed)

        if outcome.reason == "llm_rate_limited":
            deferral_count = _rate_limit_deferral_count(
                ticket["triage_result"]
            )
            if deferral_count >= MAX_RATE_LIMIT_DEFERRALS:
                triage_data["triage_reason"] = (
                    "provider_rate_limited_exhausted"
                )
                triage_data["rate_limit_deferrals"] = deferral_count
                triage_data["routing_state"] = "PENDING_APPROVAL"
                triage_data["routing_reason"] = (
                    "provider_rate_limited_exhausted"
                )
                _persist_routed_result(
                    ticket_id,
                    triage_data,
                    "PENDING_APPROVAL",
                    "provider_rate_limited_exhausted",
                    "provider_rate_limited_exhausted",
                    service_name=ticket.get("service_name"),
                )
                # Record metrics for exhausted rate limit
                severity = triage_data.get("severity", "UNKNOWN")
                tickets_total.labels(
                    final_status="PENDING_APPROVAL", severity=severity
                ).inc()
                triage_abandoned_total.labels(
                    reason="provider_rate_limited_exhausted"
                ).inc()
                current_state = "PENDING_APPROVAL"
                logger.warning(
                    f"Ticket routed to PENDING_APPROVAL: provider rate limited exhausted ticket_id={ticket_id}"
                )
                return

            delay_seconds = min(
                outcome.retry_after_seconds
                if outcome.retry_after_seconds is not None
                else RATE_LIMIT_FALLBACK_SECONDS,
                MAX_RETRY_AFTER_SECONDS,
            )
            retry_at_epoch = time.time() + delay_seconds
            triage_data["rate_limit_deferrals"] = deferral_count + 1
            triage_data["retry_at_epoch"] = retry_at_epoch
            triage_data["retry_after_seconds"] = delay_seconds
            triage_abandoned_total.labels(reason=outcome.reason).inc()
            _persist_deferred_result(ticket_id, triage_data, delay_seconds)
            deferred_result_persisted = True
            r.zadd(
                DELAYED_QUEUE_KEY,
                {str(ticket_id): retry_at_epoch},
            )
            logger.info(
                f"Deferred ticket after provider rate limit ticket_id={ticket_id} delay_seconds={delay_seconds}"
            )
            return

        # Record abandoned tickets (no validated decision, not rate-limited)
        if outcome.decision is None:
            triage_abandoned_total.labels(reason=outcome.reason).inc()

        triage_data["routing_state"] = routing.state
        triage_data["routing_reason"] = routing.reason
        _persist_routed_result(
            ticket_id,
            triage_data,
            routing.state,
            routing.reason,
            outcome.reason,
            service_name=ticket.get("service_name"),
        )
        # Record successful routing metrics
        severity = triage_data.get("severity", "UNKNOWN")
        tickets_total.labels(final_status=routing.state, severity=severity).inc()
        current_state = routing.state
        logger.info(
            f"Ticket routed ticket_id={ticket_id} state={routing.state} reason={routing.reason}"
        )
    except Exception as exc:
        if deferred_result_persisted:
            logger.warning(
                f"Ticket remains recoverable after deferred scheduling failed ticket_id={ticket_id} current_state={current_state} error_type={type(exc).__name__} error={exc}"
            )
        elif current_state is not None:
            try:
                _mark_failed(ticket_id, current_state, exc)
            except Exception as mark_failed_error:
                logger.error(
                    f"Could not mark ticket FAILED ticket_id={ticket_id} error_type={type(mark_failed_error).__name__} error={mark_failed_error}"
                )
        raise


def run_worker():
    """Consume tickets continuously and replace global r after Redis ConnectionError."""
    global r
    logging.basicConfig(
        level=logging.INFO,
        format='{"timestamp": "%(asctime)s", "level": "%(levelname)s", "logger": "%(name)s", "message": %(message)s}',
    )
    # Start Prometheus metrics HTTP server on port 9100
    start_http_server(9100)
    last_recovery_sweep = 0.0
    while True:
        try:
            record_worker_heartbeat(r)
            now = time.time()
            if now - last_recovery_sweep >= RECOVERY_SWEEP_INTERVAL_SECONDS:
                recovered = recover_stale_tickets(r)
                last_recovery_sweep = now
                if recovered:
                    logger.info(f"Recovery sweep re-enqueued stale tickets recovered_count={recovered}")
            promote_due_tickets(r)
            send_pending_notifications(r)
            item = r.blmove(
                TRIAGE_QUEUE_KEY,
                PROCESSING_QUEUE_KEY,
                timeout=5,
                src="RIGHT",
                dest="LEFT",
            )
        except redis.exceptions.ConnectionError:
            # Connection dropped — rebuild client and continue
            logger.warning("Redis connection dropped, rebuilding client")
            r = make_redis_client()
            continue
        except psycopg.OperationalError as exc:
            logger.error(
                f"Recovery sweep could not reach Postgres, retrying error_type={type(exc).__name__} error={exc}"
            )
            time.sleep(5)
            continue

        if item is None:
            continue

        try:
            ticket_id = uuid.UUID(item.decode("utf-8"))
        except ValueError as exc:
            logger.warning(f"Skipping invalid queue item error={exc}")
            continue

        try:
            process_ticket(ticket_id)
            r.lrem(PROCESSING_QUEUE_KEY, 1, item)
        except Exception as exc:
            logger.error(
                f"Ticket processing failed ticket_id={ticket_id} error_type={type(exc).__name__} error={exc}"
            )


if __name__ == "__main__":
    run_worker()
