import asyncio
import json
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import redis
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.auth import get_current_role, require_approver, validate_api_keys
from app.agent import VALID_TRANSITIONS
from app.db import get_conn, init_db, log_audit_event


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


redis_client = redis.Redis.from_url(
    os.getenv("REDIS_URL", "redis://redis:6379/0")
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
_REPORT_SUMMARY_MARKERS = (
    "Schema pass:",
    "Injection block:",
    "HITL routing accuracy:",
    "Citation recall:",
    "Latency p50:",
)


def _load_latest_eval_report():
    reports = sorted(
        (PROJECT_ROOT / "evals").glob("run_report_*.md"),
        key=lambda p: p.stat().st_mtime,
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


def enqueue_ticket(ticket_id: str):
    """Queue a ticket ID without waiting for the background worker to process it."""
    redis_client.lpush("triage_queue", ticket_id)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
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


class TicketCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service_name: str = Field(min_length=2)
    description: str = Field(min_length=10)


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

    return {"status": "ok", "db": "connected", "redis": "connected"}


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
    }
    payload = json.dumps(data).replace("</", "<\\/")
    return HTMLResponse(template.replace("__CONSOLE_BOOTSTRAP__", payload))


@app.post("/v1/tickets", status_code=201)
def create_ticket(
    payload: TicketCreate,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    role: str = Depends(get_current_role),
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
            role,
            {"service": payload.service_name},
        )
        conn.commit()
        enqueue_ticket(str(ticket_id))
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {"ticket_id": str(ticket_id), "status": "RECEIVED"}


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = None


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=1)


def require_actor_id(
    x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
) -> str:
    actor_id = (x_actor_id or "").strip()
    if not actor_id:
        raise HTTPException(
            status_code=422,
            detail="X-Actor-Id header is required",
        )
    if len(actor_id) > 64:
        raise HTTPException(
            status_code=422,
            detail="X-Actor-Id must be at most 64 characters",
        )
    return actor_id


@app.get("/v1/tickets")
def list_tickets(
    status: TicketStatus | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    _role: str = Depends(get_current_role),
):
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, service_name, status, triage_result, created_at
                FROM tickets
                WHERE (%s::text IS NULL OR status = %s::text)
                ORDER BY created_at DESC, id DESC
                LIMIT %s
                """,
                (status, status, limit),
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    tickets = []
    for row in rows:
        triage_result = row["triage_result"]
        if not isinstance(triage_result, dict):
            triage_result = {}
        tickets.append(
            {
                "id": str(row["id"]),
                "service_name": row["service_name"],
                "status": row["status"],
                "created_at": row["created_at"],
                "severity": triage_result.get("severity"),
                "category": triage_result.get("category"),
                "confidence_score": triage_result.get("confidence_score"),
                "in_scope": triage_result.get("in_scope"),
            }
        )

    return {
        "tickets": tickets,
        "count": len(tickets),
        "limit": limit,
        "status": status,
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

    return {"ticket": ticket, "audit_events": audit_events}


@app.post("/v1/tickets/{ticket_id}/approve")
def approve_ticket(
    ticket_id: uuid.UUID,
    payload: ApproveRequest | None = None,
    _role: str = Depends(require_approver),
    actor_id: str = Depends(require_actor_id),
):
    conn = get_conn()
    try:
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

        details = {"actor_id": actor_id}
        if payload and payload.note:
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
    _role: str = Depends(require_approver),
    actor_id: str = Depends(require_actor_id),
):
    conn = get_conn()
    try:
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
    except HTTPException:
        conn.rollback()
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {"ticket_id": str(ticket_id), "status": "REJECTED"}
