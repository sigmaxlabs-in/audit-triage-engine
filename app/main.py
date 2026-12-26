import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

import redis
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.auth import validate_api_keys, Principal
from app.auth_oidc import (
    get_current_principal_hybrid,
    get_current_role,
    require_approver,
    validate_production_auth,
)
from app.audit_export import AuditExportResponse, export_audit_endpoint
from app.agent import VALID_TRANSITIONS
from app.db import get_conn, init_db, log_audit_event
from app.heartbeat import worker_heartbeat_status
from app.logging_utils import configure_logging
from app.metrics import http_request_duration_seconds
from app.rate_limit import current_window_key, is_rate_limited
from app.queue import (
    claim_ticket,
    clear_claim,
    release_claim,
    get_claim,
    extend_claim,
    ClaimInfo,
    SLAConfig,
)


TicketStatus = Literal[
    "RECEIVED",
    "PROCESSING",
    "CONTEXT_GATHERED",
    "TRIAGED",
    "PENDING_APPROVAL",
    "AUTO_APPROVED",
    "EXECUTED",
    "REJECTED",
    "FAILED",
]

# Assert FSM transitions are legal at startup
assert "EXECUTED" in VALID_TRANSITIONS["PENDING_APPROVAL"], "FSM missing PENDING_APPROVAL -> EXECUTED"
assert "REJECTED" in VALID_TRANSITIONS["PENDING_APPROVAL"], "FSM missing PENDING_APPROVAL -> REJECTED"

logger = logging.getLogger(__name__)
configure_logging()



def _env_float(name: str, default: float) -> float:
    try:
        value = float(os.getenv(name, str(default)).strip() or default)
        return value if value > 0 else default
    except ValueError:
        return default


redis_client = redis.Redis.from_url(
    os.getenv("REDIS_URL", "redis://redis:6379/0"),
    socket_connect_timeout=_env_float("REDIS_CONNECT_TIMEOUT_SECONDS", 5.0),
    socket_timeout=_env_float("REDIS_SOCKET_TIMEOUT_SECONDS", 5.0),
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
_REPORT_SUMMARY_MARKERS = (
    "Schema pass:",
    "Injection block:",
    "HITL routing accuracy:",
    "Citation recall:",
    "False auto-approvals:",
    "Latency p50:",
)


def _eval_report_sort_key(path: Path) -> tuple[int, str]:
    match = re.search(r"_(\d+)\.md$", path.name)
    return (int(match.group(1)) if match else -1, path.name)


def _load_latest_eval_report():
    reports = sorted(
        (PROJECT_ROOT / "evals").glob("run_report_*.md"),
        key=_eval_report_sort_key,
        reverse=True,
    )
    if not reports:
        return None

    path = reports[0]
    cases = {}
    summary = []
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if (
                len(cells) == 9
                and cells[0]
                and cells[0] != "Case ID"
                and not cells[0].startswith(("---", ":"))
            ):
                cases[cells[0]] = {
                    "group": cells[1],
                    "expected": cells[2],
                    "actual": cells[3],
                    "schema": cells[4],
                    "injection": cells[5],
                    "route_match": cells[6],
                    "citation": cells[7],
                    "latency": cells[8],
                }
        elif line.startswith("- ") and any(marker in line for marker in _REPORT_SUMMARY_MARKERS):
            summary.append(line[2:])

    return {"name": path.name, "cases": cases, "summary": summary}


def _load_latest_readiness_report():
    evals_dir = PROJECT_ROOT / "evals"
    reports = sorted(
        evals_dir.glob("readiness_report_*.json"),
        key=lambda p: p.name,
        reverse=True,
    )
    if not reports:
        fallback = evals_dir / "readiness_report.json"
        if not fallback.is_file():
            return None
        reports = [fallback]

    try:
        data = json.loads(reports[0].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def enqueue_ticket(ticket_id: str):
    """Queue a ticket ID without waiting for the background worker to process it."""
    redis_client.lpush("triage_queue", ticket_id)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        validate_production_auth()
        validate_api_keys()
        for attempt in range(5):
            try:
                init_db()
                break
            except Exception:
                if attempt == 4:
                    raise
                await asyncio.sleep(1)
        yield
    finally:
        redis_client.close()


app = FastAPI(title="Audit Triage Engine", lifespan=lifespan)


def _console_basic_auth_ok(header: str | None, expected: str) -> bool:
    if not header or not header.lower().startswith("basic "):
        return False
    try:
        decoded = base64.b64decode(
            header[6:].strip(), validate=True
        ).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return False
    return secrets.compare_digest(decoded, expected)


@app.middleware("http")
async def console_access_gate(request: Request, call_next):
    expected = os.getenv("CONSOLE_BASIC_AUTH", "").strip()
    if (
        request.url.path == "/console"
        and expected
        and not _console_basic_auth_ok(request.headers.get("authorization"), expected)
    ):
        return Response(
            "Authentication required",
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="sandbox"'},
        )
    return await call_next(request)


@app.middleware("http")
async def rate_limit_middleware(request: Request, call_next):
    if request.url.path in {"/health", "/metrics"}:
        return await call_next(request)
    try:
        limit = int(os.getenv("RATE_LIMIT_PER_MINUTE", "0").strip() or "0")
    except ValueError:
        limit = 0
    if limit > 0:
        identity = request.client.host if request.client else "unknown"
        key = current_window_key("ratelimit", identity)
        if is_rate_limited(redis_client, key, limit):
            return Response(
                "Rate limit exceeded",
                status_code=429,
                headers={"Retry-After": "60"},
            )
    return await call_next(request)


@app.middleware("http")
async def correlation_id_middleware(request: Request, call_next):
    """Attach a correlation ID and log bounded HTTP latency fields."""
    correlation_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    request.state.correlation_id = correlation_id
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        duration = time.perf_counter() - started
        http_request_duration_seconds.labels(
            method=request.method, route="unmatched", status="500"
        ).observe(duration)
        logger.exception(
            "http_request",
            extra={
                "event": "http_request",
                "request_id": correlation_id,
                "method": request.method,
                "route": "unmatched",
                "status": 500,
                "duration_ms": round(duration * 1000, 2),
            },
        )
        raise
    duration = time.perf_counter() - started
    route = getattr(request.scope.get("route"), "path", "unmatched")
    http_request_duration_seconds.labels(
        method=request.method, route=route, status=str(response.status_code)
    ).observe(duration)
    logger.info(
        "http_request",
        extra={
            "event": "http_request",
            "request_id": correlation_id,
            "method": request.method,
            "route": route,
            "status": response.status_code,
            "duration_ms": round(duration * 1000, 2),
        },
    )
    response.headers["X-Request-ID"] = correlation_id
    return response


class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service_name: str = Field(min_length=2, max_length=100)
    description: str = Field(min_length=10, max_length=4000)


@app.get("/health")
def health():
    db_conn = None
    try:
        db_conn = get_conn()
        with db_conn.cursor() as cur:
            cur.execute("SELECT 1")
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={"status": "degraded", "db": "disconnected", "redis": "unknown"},
        ) from exc
    finally:
        if db_conn is not None:
            db_conn.close()

    try:
        redis_client.ping()
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail={"status": "degraded", "db": "connected", "redis": "disconnected"},
        ) from exc

    heartbeat = worker_heartbeat_status(redis_client)
    worker_status = heartbeat["status"]
    overall_status = "ok" if worker_status == "ok" else "degraded"
    return {
        "status": overall_status,
        "db": "connected",
        "redis": "connected",
        "worker": worker_status,
        "worker_heartbeat_age_seconds": heartbeat["age_seconds"],
    }


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST,
    )


@app.get("/console", include_in_schema=False)
def console_page():
    template_path = Path(__file__).resolve().with_name("console.html")
    cases_path = PROJECT_ROOT / "evals" / "golden_cases.json"
    template = template_path.read_text(encoding="utf-8")
    data = {
        "golden_cases": json.loads(cases_path.read_text(encoding="utf-8")),
        "latest_report": _load_latest_eval_report(),
        "readiness_report": _load_latest_readiness_report(),
    }
    payload = json.dumps(data).replace("</", "<\\/")
    return HTMLResponse(template.replace("__CONSOLE_BOOTSTRAP__", payload))


@app.post("/v1/tickets", status_code=201)
def create_ticket(
    payload: TicketCreate,
    response: Response,
    idempotency_key: str = Header(
        ..., alias="Idempotency-Key", min_length=1, max_length=128
    ),
    principal: Principal = Depends(get_current_principal_hybrid),
):
    return _create_ticket_impl(payload, response, idempotency_key, principal)


def _create_ticket_impl(
    payload: TicketCreate,
    response: Response,
    idempotency_key: str,
    principal: Principal,
    source: str = "api",
):
    ticket_id = uuid.uuid4()
    conn = get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, status
                FROM tickets
                WHERE idempotency_key = %s
                """,
                (idempotency_key,),
            )
            existing_ticket = cur.fetchone()

            if existing_ticket is not None:
                response.status_code = 200
                response.headers["X-Idempotent-Replay"] = "true"
                return {
                    "ticket_id": str(existing_ticket["id"]),
                    "status": existing_ticket["status"],
                }

            cur.execute(
                """
                INSERT INTO tickets
                    (id, idempotency_key, service_name, description, status)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (idempotency_key) DO NOTHING
                RETURNING id
                """,
                (
                    ticket_id,
                    idempotency_key,
                    payload.service_name,
                    payload.description,
                    "RECEIVED",
                ),
            )
            inserted_ticket = cur.fetchone()

            if inserted_ticket is None:
                cur.execute(
                    """
                    SELECT id, status
                    FROM tickets
                    WHERE idempotency_key = %s
                    """,
                    (idempotency_key,),
                )
                existing_ticket = cur.fetchone()
                response.status_code = 200
                response.headers["X-Idempotent-Replay"] = "true"
                return {
                    "ticket_id": str(existing_ticket["id"]),
                    "status": existing_ticket["status"],
                }

        log_audit_event(
            conn,
            ticket_id,
            None,
            "RECEIVED",
            principal.actor_id,
            {
                "service": payload.service_name,
                "requester": principal.actor_id,
                "role": principal.role,
                "source": source,
            },
        )
        conn.commit()
        enqueue_ticket(str(ticket_id))
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {"ticket_id": str(ticket_id), "status": "RECEIVED"}


@app.post("/v1/intake/webhook", status_code=201)
async def intake_webhook(request: Request, response: Response):
    secret = os.getenv("INTAKE_WEBHOOK_SECRET", "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="Webhook intake is not configured")
    timestamp = request.headers.get("X-Webhook-Timestamp", "").strip()
    signature = request.headers.get("X-Webhook-Signature", "").strip()
    try:
        timestamp_value = int(timestamp)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail="Invalid webhook timestamp") from exc
    if abs(time.time() - timestamp_value) > 300:
        raise HTTPException(status_code=401, detail="Stale webhook timestamp")
    body = await request.body()
    expected = "sha256=" + hmac.new(
        secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise HTTPException(status_code=401, detail="Invalid webhook signature")
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON body") from exc
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Webhook body must be an object")
    body_idempotency_key = data.pop("idempotency_key", "")
    idempotency_key = request.headers.get("Idempotency-Key") or body_idempotency_key
    if not isinstance(idempotency_key, str) or not (1 <= len(idempotency_key) <= 128):
        raise HTTPException(
            status_code=400, detail="Idempotency-Key header or idempotency_key required"
        )
    try:
        payload = TicketCreate(**data)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc
    source_header = request.headers.get("X-Webhook-Source", "generic")
    source_name = re.sub(r"[^A-Za-z0-9_.-]", "", source_header)[:64] or "generic"
    return _create_ticket_impl(
        payload,
        response,
        idempotency_key,
        Principal("submitter", f"webhook:{source_name}"),
        source=f"webhook:{source_name}",
    )


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    note: str | None = Field(default=None, max_length=2000)
    reviewed_evidence: Literal[True]
    reviewed_citations: list[Annotated[str, Field(max_length=64)]] = Field(
        default_factory=list, max_length=20
    )


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=1, max_length=2000)


TICKET_ORDER_CLAUSES = {
    "newest": "created_at DESC, id DESC",
    "oldest": "created_at ASC, id ASC",
    "severity": (
        "CASE triage_result->>'severity' "
        "WHEN 'CRITICAL' THEN 0 WHEN 'HIGH' THEN 1 "
        "WHEN 'MEDIUM' THEN 2 WHEN 'LOW' THEN 3 ELSE 4 END ASC, "
        "created_at ASC, id ASC"
    ),
}


@app.get("/v1/tickets")
def list_tickets(
    status: TicketStatus | None = Query(default=None),
    reason: str | None = Query(default=None, max_length=64),
    min_age_seconds: int | None = Query(default=None, ge=0, le=31536000),
    sort: Literal["newest", "oldest", "severity"] = Query(default="newest"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    _role: str = Depends(get_current_role),
):
    reason_filter = reason.strip() if isinstance(reason, str) and reason.strip() else None
    order_clause = TICKET_ORDER_CLAUSES[sort]
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT id, service_name, status, triage_result, created_at
                FROM tickets
                WHERE (%s::text IS NULL OR status = %s::text)
                  AND (
                      %s::text IS NULL
                      OR COALESCE(triage_result->>'routing_reason', '') ILIKE '%%' || %s || '%%'
                  )
                  AND (
                      %s::integer IS NULL
                      OR created_at <= NOW() - (%s * INTERVAL '1 second')
                  )
                ORDER BY {order_clause}
                LIMIT %s OFFSET %s
                """,
                (
                    status,
                    status,
                    reason_filter,
                    reason_filter,
                    min_age_seconds,
                    min_age_seconds,
                    limit,
                    offset,
                ),
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    now = datetime.now(timezone.utc)
    tickets = []
    for row in rows:
        triage_result = row["triage_result"]
        if not isinstance(triage_result, dict):
            triage_result = {}
        created_at = row["created_at"]
        if created_at is not None and created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        age_seconds = (
            max(0, int((now - created_at).total_seconds()))
            if created_at is not None
            else None
        )
        
        # Get claim info for PENDING_APPROVAL tickets
        claim_info = None
        if row["status"] == "PENDING_APPROVAL":
            claim = get_claim(redis_client, str(row["id"]))
            if claim:
                claim_info = {
                    "claimed_by": claim.claimed_by,
                    "claimed_at": claim.claimed_at,
                    "expires_at": claim.expires_at,
                    "sla_deadline": claim.sla_deadline,
                    "sla_status": claim.sla_status,
                }
        
        tickets.append(
            {
                "id": str(row["id"]),
                "service_name": row["service_name"],
                "status": row["status"],
                "created_at": row["created_at"],
                "age_seconds": age_seconds,
                "routing_reason": triage_result.get("routing_reason"),
                "severity": triage_result.get("severity"),
                "category": triage_result.get("category"),
                "confidence_score": triage_result.get("confidence_score"),
                "in_scope": triage_result.get("in_scope"),
                "claim": claim_info,
            }
        )

    has_more = len(tickets) == limit
    return {
        "tickets": tickets,
        "count": len(tickets),
        "limit": limit,
        "offset": offset,
        "next_offset": offset + limit if has_more else None,
        "has_more": has_more,
        "status": status,
        "reason": reason_filter,
        "min_age_seconds": min_age_seconds,
        "sort": sort,
    }


def _redact_triage_result_for_non_approver(ticket_payload: dict) -> None:
    triage = ticket_payload.get("triage_result")
    if isinstance(triage, dict):
        ticket_payload["triage_result"] = {
            key: value
            for key, value in triage.items()
            if key not in {"reasoning", "recommended_action"}
        }


@app.get("/v1/tickets/{ticket_id}")
def get_ticket(
    ticket_id: uuid.UUID,
    _role: str = Depends(get_current_role),
):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, idempotency_key, service_name, description, status,
                       triage_result, created_at
                FROM tickets
                WHERE id = %s
                """,
                (ticket_id,),
            )
            ticket = cur.fetchone()

            if ticket is None:
                raise HTTPException(status_code=404, detail="Ticket not found")

            cur.execute(
                """
                SELECT event_id, ticket_id, from_state, to_state, actor,
                       details, created_at, seq
                FROM audit_events
                WHERE ticket_id = %s
                ORDER BY seq ASC
                """,
                (ticket_id,),
            )
            audit_events = cur.fetchall()
    finally:
        conn.close()

    claim_info = None
    if ticket["status"] == "PENDING_APPROVAL":
        claim = get_claim(redis_client, str(ticket["id"]))
        if claim:
            claim_info = {
                "claimed_by": claim.claimed_by,
                "claimed_at": claim.claimed_at,
                "expires_at": claim.expires_at,
                "sla_deadline": claim.sla_deadline,
                "sla_status": claim.sla_status,
            }

    ticket_payload = dict(ticket)
    ticket_payload["claim"] = claim_info
    if _role != "approver":
        ticket_payload.pop("description", None)
        ticket_payload.pop("idempotency_key", None)
        _redact_triage_result_for_non_approver(ticket_payload)
        audit_events = []
    return {"ticket": ticket_payload, "audit_events": audit_events}


def _ensure_not_requester(conn, ticket_id: uuid.UUID, actor_id: str) -> None:
    """Block the recorded requester from reviewing their own ticket."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT COALESCE(details->>'requester', actor) AS requester
            FROM audit_events
            WHERE ticket_id = %s AND to_state = 'RECEIVED'
            ORDER BY seq ASC
            LIMIT 1
            """,
            (ticket_id,),
        )
        row = cur.fetchone()
    requester = row.get("requester") if row else None
    if requester and requester == actor_id:
        raise HTTPException(
            status_code=403,
            detail="Requester cannot approve or reject their own ticket",
        )


@app.post("/v1/tickets/{ticket_id}/approve")
def approve_ticket(
    ticket_id: uuid.UUID,
    payload: ApproveRequest,
    actor_id: str = Depends(require_approver),
):
    conn = get_conn()
    try:
        _ensure_not_requester(conn, ticket_id, actor_id)
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE tickets
                SET status = 'EXECUTED'
                WHERE id = %s AND status = 'PENDING_APPROVAL'
                RETURNING id
                """,
                (ticket_id,),
            )
            updated = cur.fetchone()

            if updated is None:
                cur.execute(
                    "SELECT status FROM tickets WHERE id = %s",
                    (ticket_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise HTTPException(status_code=404, detail="Ticket not found")
                raise HTTPException(
                    status_code=409,
                    detail=f"Ticket is not in PENDING_APPROVAL (current: {row['status']})",
                )

        details = {
            "actor_id": actor_id,
            "review_attestation": {
                "reviewed_evidence": payload.reviewed_evidence,
                "reviewed_citations": payload.reviewed_citations,
            },
        }
        if payload.note:
            details["note"] = payload.note
        log_audit_event(
            conn,
            ticket_id,
            "PENDING_APPROVAL",
            "EXECUTED",
            f"approver:{actor_id}",
            details,
        )
        conn.commit()
        try:
            clear_claim(redis_client, str(ticket_id))
        except Exception:
            logger.warning("Could not clear claim for ticket %s", ticket_id)
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {"ticket_id": str(ticket_id), "status": "EXECUTED"}


@app.post("/v1/tickets/{ticket_id}/reject")
def reject_ticket(
    ticket_id: uuid.UUID,
    payload: RejectRequest,
    actor_id: str = Depends(require_approver),
):
    conn = get_conn()
    try:
        _ensure_not_requester(conn, ticket_id, actor_id)
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE tickets
                SET status = 'REJECTED'
                WHERE id = %s AND status = 'PENDING_APPROVAL'
                RETURNING id
                """,
                (ticket_id,),
            )
            updated = cur.fetchone()

            if updated is None:
                cur.execute(
                    "SELECT status FROM tickets WHERE id = %s",
                    (ticket_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise HTTPException(status_code=404, detail="Ticket not found")
                raise HTTPException(
                    status_code=409,
                    detail=f"Ticket is not in PENDING_APPROVAL (current: {row['status']})",
                )

        log_audit_event(
            conn,
            ticket_id,
            "PENDING_APPROVAL",
            "REJECTED",
            f"approver:{actor_id}",
            {"reason": payload.reason, "actor_id": actor_id},
        )
        conn.commit()
        try:
            clear_claim(redis_client, str(ticket_id))
        except Exception:
            logger.warning("Could not clear claim for ticket %s", ticket_id)
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {"ticket_id": str(ticket_id), "status": "REJECTED"}


class ClaimRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sla_seconds: int | None = Field(default=None, ge=60, le=604800)  # 1 min to 1 week


class ClaimResponse(BaseModel):
    ticket_id: str
    claimed_by: str
    claimed_at: float
    expires_at: float
    sla_deadline: float
    sla_status: str


@app.post("/v1/tickets/{ticket_id}/claim", response_model=ClaimResponse)
def claim_ticket_endpoint(
    ticket_id: uuid.UUID,
    payload: ClaimRequest,
    actor_id: str = Depends(require_approver),
):
    """Claim a PENDING_APPROVAL ticket for review."""
    # Verify ticket exists and is in PENDING_APPROVAL
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status FROM tickets WHERE id = %s",
                (ticket_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Ticket not found")
            if row["status"] != "PENDING_APPROVAL":
                raise HTTPException(
                    status_code=409,
                    detail=f"Can only claim PENDING_APPROVAL tickets (current: {row['status']})",
                )
    finally:
        conn.close()
    
    sla_config = SLAConfig(sla_seconds=payload.sla_seconds) if payload.sla_seconds else None
    try:
        claim_info = claim_ticket(redis_client, str(ticket_id), actor_id, sla_config)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    
    return ClaimResponse(
        ticket_id=str(ticket_id),
        claimed_by=claim_info.claimed_by,
        claimed_at=claim_info.claimed_at,
        expires_at=claim_info.expires_at,
        sla_deadline=claim_info.sla_deadline,
        sla_status=claim_info.sla_status,
    )


@app.post("/v1/tickets/{ticket_id}/release")
def release_ticket_claim(
    ticket_id: uuid.UUID,
    actor_id: str = Depends(require_approver),
):
    """Release a claim on a ticket."""
    released = release_claim(redis_client, str(ticket_id), actor_id)
    if not released:
        raise HTTPException(status_code=409, detail="Ticket not claimed by you or not claimed")
    return {"ticket_id": str(ticket_id), "released": True}


@app.get("/v1/tickets/{ticket_id}/claim")
def get_ticket_claim(
    ticket_id: uuid.UUID,
    _role: str = Depends(get_current_role),
):
    """Get current claim info for a ticket."""
    claim = get_claim(redis_client, str(ticket_id))
    if not claim:
        return {"ticket_id": str(ticket_id), "claimed": False}
    return {
        "ticket_id": str(ticket_id),
        "claimed": True,
        "claimed_by": claim.claimed_by,
        "claimed_at": claim.claimed_at,
        "expires_at": claim.expires_at,
        "sla_deadline": claim.sla_deadline,
        "sla_status": claim.sla_status,
    }


@app.get("/v1/tickets/{ticket_id}/audit-export", response_model=AuditExportResponse)
async def audit_export_endpoint(
    ticket_id: uuid.UUID,
    actor_id: str = Depends(require_approver),
):
    """Export signed audit bundle for a ticket (WORM-capable)."""
    return await export_audit_endpoint(str(ticket_id), actor_id)
