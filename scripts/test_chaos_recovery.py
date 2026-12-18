#!/usr/bin/env python3
"""Chaos test: verify recovery sweep requeues stale PROCESSING tickets."""

import os
import sys
import time
from datetime import datetime, timezone, timedelta
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import redis
from app.db import get_conn
from app.queue import claim_ticket, get_claim
from workers.triage_worker import recover_stale_tickets, RECOVERY_STALE_AFTER_SECONDS


def test_recovery_sweep():
    """Test that recovery sweep requeues stale PROCESSING tickets."""
    redis_url = os.getenv("REDIS_URL", "redis://redis:6379/0")
    r = redis.Redis.from_url(redis_url, decode_responses=True)
    
    # Clean up test keys
    for key in r.scan_iter("ticket:claim:*"):
        r.delete(key)
    for key in r.scan_iter("ticket:sla:*"):
        r.delete(key)
    for key in r.scan_iter("triage_queue*"):
        r.delete(key)
    for key in r.scan_iter("triage_processing*"):
        r.delete(key)
    for key in r.scan_iter("triage_delayed*"):
        r.delete(key)
    
    # Create a test ticket in RECEIVED state
    conn = get_conn()
    ticket_id = None
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO tickets (id, idempotency_key, service_name, description, status)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (uuid.uuid4(), f"chaos-test-{uuid.uuid4()}", "quality", 
                 "Test ticket for recovery sweep", "RECEIVED")
            )
            row = cur.fetchone()
            ticket_id = row["id"] if row else uuid.uuid4()
            conn.commit()
    finally:
        conn.close()
    
    print(f"Created test ticket: {ticket_id}")
    
    # Manually put ticket in PROCESSING (simulate mid-processing crash)
    r.lpush("triage_processing", str(ticket_id))
    r.lpush("triage_queue", str(ticket_id))  # Also in queue for idempotency
    
    print(f"Ticket in processing: {r.lrange('triage_processing', 0, -1)}")
    print(f"Ticket in queue: {r.lrange('triage_queue', 0, -1)}")
    
    # Update ticket status to PROCESSING in DB, and set created_at to old date
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE tickets SET status = %s, created_at = %s WHERE id = %s",
                ("PROCESSING", datetime.now(timezone.utc) - timedelta(seconds=RECOVERY_STALE_AFTER_SECONDS + 60), str(ticket_id))
            )
            # Add an audit event for the ticket so recovery sweep has last_activity
            cur.execute(
                """
                INSERT INTO audit_events (event_id, ticket_id, from_state, to_state, actor, details, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (uuid.uuid4(), str(ticket_id), "RECEIVED", "PROCESSING", "worker", 
                 '{"test": true}', datetime.now(timezone.utc) - timedelta(seconds=RECOVERY_STALE_AFTER_SECONDS + 60))
            )
            conn.commit()
    finally:
        conn.close()
    
    print(f"Ticket status set to PROCESSING in DB with audit event")
    
    # Run recovery sweep with mocked time (far in future to make ticket "stale")
    future_time = datetime.now(timezone.utc) + timedelta(seconds=RECOVERY_STALE_AFTER_SECONDS + 60)
    recovered = recover_stale_tickets(r, now=future_time)
    print(f"Recovered {recovered} tickets")
    
    # Check queue state
    queue_tickets = r.lrange("triage_queue", 0, -1)
    processing_tickets = r.lrange("triage_processing", 0, -1)
    
    print(f"Queue after recovery: {queue_tickets}")
    print(f"Processing after recovery: {processing_tickets}")
    
    # Verify ticket was requeued
    if str(ticket_id) in queue_tickets:
        print("✅ Ticket requeued by recovery sweep")
    else:
        print("❌ Ticket NOT requeued")
        return False
    
    # Cleanup
    for key in r.scan_iter("triage_queue*"):
        r.delete(key)
    for key in r.scan_iter("triage_processing*"):
        r.delete(key)
    for key in r.scan_iter("triage_delayed*"):
        r.delete(key)
    
    return True


if __name__ == "__main__":
    try:
        success = test_recovery_sweep()
        sys.exit(0 if success else 1)
    except Exception as e:
        print(f"❌ Recovery sweep test failed: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)