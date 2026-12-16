#!/usr/bin/env python3
"""Burst intake latency test — measures API + queue intake in isolation.

Stops the worker, fires 15 POSTs with unique idempotency keys,
records wall time per request, prints p50/p95/max and ticket IDs.
"""

import os
import sys
import time
import uuid
import statistics
import httpx

API_BASE = os.getenv("API_BASE", "http://localhost:8000")
SUBMITTER_API_KEY = os.getenv("SUBMITTER_API_KEY", "sub-key-123")
N_REQUESTS = 15


def main():
    client = httpx.Client(timeout=10.0)
    latencies = []
    ticket_ids = []

    # Warm-up request (excluded from stats)
    warmup_key = f"warmup-{uuid.uuid4().hex[:8]}"
    try:
        client.post(
            f"{API_BASE}/v1/tickets",
            headers={
                "Content-Type": "application/json",
                "X-API-Key": SUBMITTER_API_KEY,
                "Idempotency-Key": warmup_key,
            },
            json={"service_name": "burst-test", "description": "Warm-up request for burst test."},
            timeout=10.0,
        )
    except Exception:
        pass  # warm-up failure is non-fatal

    print(f"Firing {N_REQUESTS} burst requests...", file=sys.stderr)

    for i in range(N_REQUESTS):
        idempotency_key = f"burst-{i:02d}-{uuid.uuid4().hex[:8]}"
        start = time.perf_counter()
        try:
            resp = client.post(
                f"{API_BASE}/v1/tickets",
                headers={
                    "Content-Type": "application/json",
                    "X-API-Key": SUBMITTER_API_KEY,
                    "Idempotency-Key": idempotency_key,
                },
                json={
                    "service_name": "burst-test",
                    "description": f"Burst test request {i+1}/{N_REQUESTS}.",
                },
                timeout=10.0,
            )
            resp.raise_for_status()
            data = resp.json()
            ticket_ids.append(data["ticket_id"])
        except Exception as e:
            print(f"Request {i+1} failed: {e}", file=sys.stderr)
            ticket_ids.append(None)
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000
            latencies.append(elapsed_ms)

    client.close()

    # Print results
    print("\n=== Burst Intake Latency Results ===")
    print(f"n = {N_REQUESTS}")
    print(f"p50 = {statistics.median(latencies):.2f} ms")
    print(f"p95 = {statistics.quantiles(latencies, n=20)[18]:.2f} ms")  # 95th percentile
    print(f"max = {max(latencies):.2f} ms")
    print(f"min = {min(latencies):.2f} ms")
    print(f"mean = {statistics.mean(latencies):.2f} ms")
    print(f"stdev = {statistics.stdev(latencies):.2f} ms" if len(latencies) > 1 else "stdev = N/A")

    print("\nTicket IDs:")
    for tid in ticket_ids:
        print(f"  {tid}")

    # Verify all succeeded
    if all(tid is not None for tid in ticket_ids):
        print("\n✅ All requests succeeded")
        sys.exit(0)
    else:
        print("\n❌ Some requests failed")
        sys.exit(1)


if __name__ == "__main__":
    main()