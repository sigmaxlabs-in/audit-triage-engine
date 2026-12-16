import asyncio
import os
import uuid
from contextlib import asynccontextmanager

import redis
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from app.auth import get_current_role, require_approver, validate_api_keys
from app.agent import VALID_TRANSITIONS
from app.db import get_conn, init_db, log_audit_event

# Assert FSM transitions are legal at startup
assert "EXECUTED" in VALID_TRANSITIONS["PENDING_APPROVAL"], "FSM missing PENDING_APPROVAL -> EXECUTED"
assert "REJECTED" in VALID_TRANSITIONS["PENDING_APPROVAL"], "FSM missing PENDING_APPROVAL -> REJECTED"


redis_client = redis.Redis.from_url(
    os.getenv("REDIS_URL", "redis://redis:6379/0")
)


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


from pydantic import BaseModel, ConfigDict, Field


class ApproveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = None


class RejectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(min_length=1)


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

        log_audit_event(
            conn,
            ticket_id,
            "PENDING_APPROVAL",
            "EXECUTED",
            "approver",
            {"note": payload.note} if payload and payload.note else {},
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
            "approver",
            {"reason": payload.reason},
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
