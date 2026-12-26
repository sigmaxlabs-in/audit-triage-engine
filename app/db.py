import os
import psycopg
from psycopg import sql
import uuid
import json
from psycopg.rows import dict_row


def _db_connect_timeout() -> int:
    try:
        value = int(os.getenv("DB_CONNECT_TIMEOUT_SECONDS", "5").strip() or "5")
        return value if value > 0 else 5
    except ValueError:
        return 5


def _connect(database_url: str):
    return psycopg.connect(
        database_url,
        row_factory=dict_row,
        connect_timeout=_db_connect_timeout(),
    )


def get_conn():
    """Open a dict-row connection so query results stay self-describing."""
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required to connect to the database")
    return _connect(database_url)


def get_mcp_conn():
    """Open the MCP server's SELECT-only connection via MCP_DATABASE_URL."""
    database_url = os.getenv("MCP_DATABASE_URL")
    if not database_url:
        raise RuntimeError("MCP_DATABASE_URL is required for MCP tools")
    return _connect(database_url)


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
                cur.execute("ALTER TABLE audit_events ALTER COLUMN seq SET NOT NULL")
                cur.execute("ALTER TABLE audit_events ALTER COLUMN seq DROP DEFAULT")
                cur.execute(
                    """
                    ALTER TABLE audit_events
                    ALTER COLUMN seq ADD GENERATED ALWAYS AS IDENTITY
                    """
                )
            cur.execute(
                """
                SELECT sequence_namespace.nspname AS schema_name,
                       sequence.relname AS sequence_name
                FROM pg_class AS sequence
                JOIN pg_namespace AS sequence_namespace
                  ON sequence_namespace.oid = sequence.relnamespace
                JOIN pg_depend AS dependency
                  ON dependency.classid = 'pg_class'::regclass
                 AND dependency.objid = sequence.oid
                 AND dependency.refclassid = 'pg_class'::regclass
                 AND dependency.deptype = 'a'
                JOIN pg_class AS table_rel
                  ON table_rel.oid = dependency.refobjid
                JOIN pg_attribute AS column_rel
                  ON column_rel.attrelid = table_rel.oid
                 AND column_rel.attnum = dependency.refobjsubid
                WHERE sequence.relkind = 'S'
                  AND table_rel.oid = 'audit_events'::regclass
                  AND column_rel.attname = 'seq'
                """
            )
            for legacy_sequence in cur.fetchall():
                cur.execute(
                    sql.SQL("DROP SEQUENCE {}.{}").format(
                        sql.Identifier(legacy_sequence["schema_name"]),
                        sql.Identifier(legacy_sequence["sequence_name"]),
                    )
                )
            # Converted databases may name the identity sequence audit_events_seq_seq1
            # while fresh installs use audit_events_seq_seq; dropping leftovers makes
            # resolution unambiguous and leaves both paths behaviorally identical.
            # The unique index intentionally aborts startup if audit seq values duplicate.
            # No current path should trigger the final RuntimeError; it guards future migrations.
            cur.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS audit_events_seq_unique_idx "
                "ON audit_events (seq)"
            )
            cur.execute(
                """
                LOCK TABLE audit_events IN SHARE ROW EXCLUSIVE MODE
                """
            )
            cur.execute(
                """
                SELECT pg_sequence_last_value(
                           pg_get_serial_sequence('audit_events', 'seq')::regclass
                       ) AS sequence_value,
                       MAX(seq) AS max_seq
                FROM audit_events
                """
            )
            sequence_state = cur.fetchone()
            if sequence_state is None:
                raise RuntimeError("could not inspect audit_events identity sequence")
            if sequence_state["max_seq"] is not None and (
                sequence_state["sequence_value"] is None
                or sequence_state["sequence_value"] < sequence_state["max_seq"]
            ):
                cur.execute(
                    """
                    SELECT setval(
                        pg_get_serial_sequence('audit_events', 'seq'),
                        %s,
                        true
                    )
                    """,
                    (sequence_state["max_seq"],),
                )
                cur.execute(
                    """
                    SELECT pg_sequence_last_value(
                               pg_get_serial_sequence('audit_events', 'seq')::regclass
                           ) AS sequence_value,
                           MAX(seq) AS max_seq
                    FROM audit_events
                    """
                )
                sequence_state = cur.fetchone()
            if (
                sequence_state is None
                or (
                    sequence_state["max_seq"] is not None
                    and (
                        sequence_state["sequence_value"] is None
                        or sequence_state["sequence_value"] < sequence_state["max_seq"]
                    )
                )
            ):
                raise RuntimeError("audit_events identity sequence is behind seq values")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS sop_chunks (
                    chunk_id TEXT PRIMARY KEY,
                    sop_id TEXT NOT NULL,
                    section TEXT NOT NULL,
                    content TEXT NOT NULL,
                    embedding VECTOR(384),
                    tsv TSVECTOR,
                    region TEXT NOT NULL DEFAULT 'global',
                    language TEXT NOT NULL DEFAULT 'en',
                    version TEXT NOT NULL DEFAULT 'v1',
                    effective_from DATE NOT NULL DEFAULT '1970-01-01'
                )
                """
            )
            cur.execute("ALTER TABLE sop_chunks ADD COLUMN IF NOT EXISTS region TEXT NOT NULL DEFAULT 'global'")
            cur.execute("ALTER TABLE sop_chunks ADD COLUMN IF NOT EXISTS language TEXT NOT NULL DEFAULT 'en'")
            cur.execute("ALTER TABLE sop_chunks ADD COLUMN IF NOT EXISTS version TEXT NOT NULL DEFAULT 'v1'")
            cur.execute("ALTER TABLE sop_chunks ADD COLUMN IF NOT EXISTS effective_from DATE NOT NULL DEFAULT '1970-01-01'")
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_sop_tsv ON sop_chunks USING GIN(tsv)"
            )
            cur.execute("CREATE INDEX IF NOT EXISTS idx_sop_embedding_hnsw ON sop_chunks USING hnsw (embedding vector_cosine_ops)")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_sop_metadata ON sop_chunks (region, language, version, effective_from)")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS sop_versions (
                    id BIGSERIAL PRIMARY KEY,
                    corpus_hash TEXT NOT NULL,
                    chunk_count INT NOT NULL,
                    embedding_model TEXT NOT NULL,
                    ingested_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            # Create the append-only guard after any legacy seq backfill so
            # migrations can still repair old rows, then keep it idempotent.
            cur.execute(
                """
                CREATE OR REPLACE FUNCTION prevent_audit_events_mutation()
                RETURNS trigger
                LANGUAGE plpgsql
                AS $$
                BEGIN
                    RAISE EXCEPTION
                        'audit_events is append-only; % is not allowed', TG_OP;
                END;
                $$
                """
            )
            cur.execute(
                "DROP TRIGGER IF EXISTS audit_events_append_only ON audit_events"
            )
            cur.execute(
                """
                CREATE TRIGGER audit_events_append_only
                BEFORE UPDATE OR DELETE ON audit_events
                FOR EACH ROW
                EXECUTE FUNCTION prevent_audit_events_mutation()
                """
            )
            mcp_ro_password = os.getenv("MCP_RO_PASSWORD")
            if mcp_ro_password:
                cur.execute(
                    "SELECT 1 FROM pg_roles WHERE rolname = %s",
                    ("mcp_ro",),
                )
                if cur.fetchone() is None:
                    cur.execute(
                        sql.SQL(
                            "CREATE ROLE mcp_ro LOGIN NOSUPERUSER NOCREATEDB "
                            "NOCREATEROLE PASSWORD {}"
                        ).format(sql.Literal(mcp_ro_password))
                    )
                else:
                    cur.execute(
                        sql.SQL(
                            "ALTER ROLE mcp_ro WITH LOGIN NOSUPERUSER NOCREATEDB "
                            "NOCREATEROLE PASSWORD {}"
                        ).format(sql.Literal(mcp_ro_password))
                    )
                cur.execute(
                    "ALTER ROLE mcp_ro SET default_transaction_read_only = on"
                )
                cur.execute("SELECT current_database() AS database_name")
                database_row = cur.fetchone()
                if database_row is None:
                    raise RuntimeError("could not determine current database")
                cur.execute(
                    sql.SQL("GRANT CONNECT ON DATABASE {} TO mcp_ro").format(
                        sql.Identifier(database_row["database_name"])
                    )
                )
                cur.execute(
                    "REVOKE ALL PRIVILEGES ON ALL TABLES IN SCHEMA public FROM mcp_ro"
                )
                cur.execute(
                    "REVOKE ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public FROM mcp_ro"
                )
                cur.execute("REVOKE CREATE ON SCHEMA public FROM mcp_ro")
                cur.execute("GRANT USAGE ON SCHEMA public TO mcp_ro")
                cur.execute(
                    "GRANT SELECT ON TABLE sop_chunks, tickets, sop_versions TO mcp_ro"
                )
        conn.commit()
        if mcp_ro_password:
            # Rotation must terminate sessions authenticated with the old password.
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE usename = 'mcp_ro' AND pid <> pg_backend_pid()"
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