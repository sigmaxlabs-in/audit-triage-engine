#!/usr/bin/env python3
"""Retire burst-test fixtures by transitioning them to FAILED via the audited path.

This script finds all tickets with service_name='burst-test' in RECEIVED status
and transitions them to FAILED via the audited path (UPDATE + log_audit_event),
so they don't consume quota when the worker restarts.
"""

import os
import sys
import uuid

sys.path.insert(0, "/app")

from app.db import get_conn, log_audit_event


def main():
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            # Find all burst-test tickets in RECEIVED status
            cur.execute(
                """
                SELECT id FROM tickets
                WHERE service_name = 'burst-test' AND status = 'RECEIVED'
                """,
            )
            tickets = cur.fetchall()

        if not tickets:
            print("No burst-test fixtures in RECEIVED status found.")
            return 0

        print(f"Found {len(tickets)} burst-test fixtures in RECEIVED status.")

        retired = 0
        for ticket in tickets:
            ticket_id = ticket["id"]
            conn = get_conn()
            try:
                with conn.cursor() as cur:
                    # Attempt to transition to FAILED
                    cur.execute(
                        """
                        UPDATE tickets
                        SET status = 'FAILED'
                        WHERE id = %s AND status = 'RECEIVED'
                        RETURNING id
                        """,
                        (ticket_id,),
                    )
                    updated = cur.fetchone()

                    if updated is None:
                        # Check current status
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

                    # Log audit event
                    log_audit_event(
                        conn,
                        ticket_id,
                        "RECEIVED",
                        "FAILED",
                        "load_test_cleanup",
                        {"reason": "burst fixture"},
                    )
                    conn.commit()
                    retired += 1
                    print(f"  {ticket_id}: RECEIVED → FAILED")
            except Exception as e:
                conn.rollback()
                print(f"  {ticket_id}: ERROR - {e}")
            finally:
                conn.close()

        print(f"\nRetired {retired} burst-test fixtures to FAILED.")
        return 0 if retired > 0 else 1

    except Exception as e:
        print(f"Error: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())