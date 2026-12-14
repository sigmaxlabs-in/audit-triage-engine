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
                    seq BIGINT GENERATED ALWAYS AS IDENTITY,
                    ticket_id UUID REFERENCES tickets(id),
                    from_state TEXT,
                    to_state TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    details JSONB,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                )
                """
            )
            cur.execute("ALTER TABLE audit_events ADD COLUMN IF NOT EXISTS seq BIGINT")
            cur.execute(
                """
                SELECT is_identity, column_default
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'audit_events'
                  AND column_name = 'seq'
                """
            )
            seq_column = cur.fetchone()
            if seq_column is None:
                raise RuntimeError("audit_events.seq column was not created")
            if seq_column["is_identity"] != "YES":
                if seq_column["column_default"] is None:
                    # Disposable dev history permits a best-effort created_at/event_id backfill.
                    cur.execute(
                        """
                        WITH numbered AS (
                            SELECT event_id,
                                   ROW_NUMBER() OVER (ORDER BY created_at, event_id) AS seq
                            FROM audit_events
                        )
                        UPDATE audit_events AS events
                        SET seq = numbered.seq
                        FROM numbered
                        WHERE events.event_id = numbered.event_id
                        """
                    )
                    cur.execute("CREATE SEQUENCE IF NOT EXISTS audit_events_seq_seq")
                    cur.execute(
                        """
                        ALTER TABLE audit_events
                        ALTER COLUMN seq SET DEFAULT nextval('audit_events_seq_seq')
                        """
                    )
                    cur.execute(
                        "ALTER SEQUENCE audit_events_seq_seq OWNED BY audit_events.seq"
                    )
                cur.execute("ALTER TABLE audit_events ALTER COLUMN seq SET NOT NULL")
                cur.execute("ALTER TABLE audit_events ALTER COLUMN seq DROP DEFAULT")
                cur.execute("ALTER SEQUENCE audit_events_seq_seq OWNED BY NONE")
                cur.execute("DROP SEQUENCE audit_events_seq_seq")
                cur.execute(
                    """
                    ALTER TABLE audit_events
                    ALTER COLUMN seq ADD GENERATED ALWAYS AS IDENTITY
                    """
                )
                cur.execute(
                    """
                    SELECT setval(
                        pg_get_serial_sequence('audit_events', 'seq'),
                        COALESCE(MAX(seq), 1),
                        MAX(seq) IS NOT NULL
                    )
                    FROM audit_events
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
    """Insert an event without committing; callers own transactions and seq orders events."""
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