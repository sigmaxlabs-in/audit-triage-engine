import os
import psycopg
import uuid
import json
from psycopg.rows import dict_row


def get_conn():
    """Open a dict-row connection so query results stay self-describing."""
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required to connect to the database")
    return psycopg.connect(database_url, row_factory=dict_row)


def init_db():
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS tickets (
                    id UUID PRIMARY KEY,
                    idempotency_key TEXT UNIQUE NOT NULL,
                    service_name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL,
                    triage_result JSONB,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_events (
                    event_id UUID PRIMARY KEY,
                    ticket_id UUID REFERENCES tickets(id),
                    from_state TEXT,
                    to_state TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    details JSONB,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS sop_chunks (
                    chunk_id TEXT PRIMARY KEY,
                    sop_id TEXT NOT NULL,
                    section TEXT NOT NULL,
                    content TEXT NOT NULL,
                    embedding VECTOR(384),
                    tsv TSVECTOR
                )
                """
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_sop_tsv ON sop_chunks USING GIN(tsv)"
            )
        conn.commit()
    finally:
        conn.close()


def log_audit_event(conn, ticket_id, from_state, to_state, actor, details=None):
    """Insert an audit event without committing; the caller owns transaction boundaries."""
    event_id = uuid.uuid4()
    serialized_details = json.dumps(details or {})

    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO audit_events
                (event_id, ticket_id, from_state, to_state, actor, details)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                event_id,
                ticket_id,
                from_state,
                to_state,
                actor,
                serialized_details,
            ),
        )