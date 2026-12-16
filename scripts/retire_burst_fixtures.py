#!/usr/bin/env python3
"""Retire burst-test fixtures by transitioning them to FAILED via the audited path.

This script finds all tickets with service_name='burst-test' in RECEIVED or
CONTEXT_GATHERED status and transitions them to FAILED via the audited path
(UPDATE + log_audit_event), so they don't consume quota when the worker restarts.
"""

import os
import sys
import uuid
import redis

sys.path.insert(0, "/app")

from app.db import get_conn, log_audit_event


def retire_tickets(status_from: str, status_to: str) -> int:
    """Retire tickets from one status to another via audited path."""
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id FROM tickets
                WHERE service_name = 'burst-test' AND status = %s
                """,
                (status_from,),
            )
            tickets = cur.fetchall()
    finally:
        conn.close()

    if not tickets:
        print(f"No burst-test fixtures in {status_from} status found.")
        return 0

    print(f"Found {len(tickets)} burst-test fixtures in {status_from} status.")

    retired = 0
    for ticket in tickets:
        ticket_id = ticket["id"]
        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE tickets
                    SET status = %s
                    WHERE id = %s AND status = %s
                    RETURNING id
                    """,
                    ("FAILED", ticket_id, status_from),
                )
                updated = cur.fetchone()

                if updated is None:
                    cur.execute(
                        "SELECT status FROM tickets WHERE id = %s",
                        (ticket_id,),
                    )
                    row = cur.fetchone()
                    if row is None:
                        print(f"  {ticket_id}: not found (404)")
                    else:
                        print(f"  {ticket_id}: already {row['status']} (skipped)")
                    continue

                log_audit_event(
                    conn,
                    ticket_id,
                    status_from,
                    "FAILED",
                    "load_test_cleanup",
                    {"reason": "burst fixture"},
                )
                conn.commit()
                print(f"  {ticket_id}: {status_from} → FAILED")
                retired += 1
        except Exception as e:
            conn.rollback()
            print(f"  {ticket_id}: ERROR - {e}")
        finally:
            conn.close()
    return retired


def main():
    total_retired = 0

    # Retire RECEIVED fixtures
    print("=== Retiring RECEIVED fixtures ===")
    total_retired += retire_tickets("RECEIVED", "FAILED")

    # Retire CONTEXT_GATHERED fixtures
    print("\n=== Retiring CONTEXT_GATHERED fixtures ===")
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id FROM tickets
                WHERE service_name = 'burst-test' AND status = 'CONTEXT_GATHERED'
                """,
            )
            ctx_tickets = cur.fetchall()
    finally:
        conn.close()

    if ctx_tickets:
        print(f"Found {len(ctx_tickets)} burst-test fixtures in CONTEXT_GATHERED status.")
        # Connect to Redis for delayed queue cleanup
        redis_client = redis.Redis.from_url(
            os.getenv("REDIS_URL", "redis://redis:6379/0")
        )
        for ticket in ctx_tickets:
            ticket_id = ticket["id"]
            conn = get_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE tickets
                        SET status = 'FAILED'
                        WHERE id = %s AND status = 'CONTEXT_GATHERED'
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
                            print(f"  {ticket_id}: not found (404)")
                        else:
                            print(f"  {ticket_id}: already {row['status']} (skipped)")
                        continue

                    log_audit_event(
                        conn,
                        ticket_id,
                        "CONTEXT_GATHERED",
                        "FAILED",
                        "load_test_cleanup",
                        {"reason": "burst fixture"},
                    )
                    # Also remove from delayed queue (Redis sorted set)
                    redis_client.zrem("triage_delayed_queue", str(ticket_id))
                    conn.commit()
                    print(f"  {ticket_id}: CONTEXT_GATHERED → FAILED (and removed from delayed queue)")
            except Exception as e:
                conn.rollback()
                print(f"  {ticket_id}: ERROR - {e}")
            finally:
                conn.close()
    else:
        print("No CONTEXT_GATHERED fixtures found.")

    print("\nDone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())