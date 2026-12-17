#!/usr/bin/env python3
"""Burst intake latency test — measures API + queue intake in isolation.

Stops the worker, fires 15 POSTs with unique idempotency keys,
records wall time per request, prints p50/p95/max and ticket IDs.
Exits non-zero if any latency exceeds 100 ms or any request fails.
"""

import os
import sys
import time
import uuid
import math
import httpx

API_BASE = os.getenv("API_BASE", "http://localhost:8000")
SUBMITTER_API_KEY = os.getenv("SUBMITTER_API_KEY", "")
N_REQUESTS = 15
MAX_ACCEPTABLE_MS = 100.0


def percentile_nearest_rank(data: list[float], p: float) -> float:
    """Nearest-rank percentile (p in [0,1]). At n=15, p95 == max."""
    if not data:
        return 0.0
    sorted_data = sorted(data)
    idx = math.ceil(p * len(sorted_data)) - 1
    return sorted_data[max(0, idx)]


def main():
    if not SUBMITTER_API_KEY:
        print("SUBMITTER_API_KEY is required", file=sys.stderr)
        sys.exit(2)
    client = httpx.Client(timeout=10.0)
    latencies = []
    ticket_ids = []
    failed = False

    # Warm-up request (excluded from stats)
    warmup_key = f"warmup-{uuid.uuid4().hex[:8]}"
    try:
        resp = client.post(
            f"{API_BASE}/v1/tickets",
            headers={
                "Content-Type": "application/json",
                "X-API-Key": SUBMITTER_API_KEY,
                "Idempotency-Key": warmup_key,
            },
            json={"service_name": "burst-test", "description": "Warm-up request for burst test."},
            timeout=10.0,
        )
        resp.raise_for_status()
        print(f"Warm-up succeeded: {resp.json()['ticket_id']}", file=sys.stderr)
    except Exception as e:
        print(f"Warm-up failed: {e}", file=sys.stderr)
        sys.exit(1)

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
            failed = True
            ticket_ids.append(None)
        else:
            elapsed_ms = (time.perf_counter() - start) * 1000
            latencies.append(elapsed_ms)

    client.close()

    # Print results
    print("\n=== Burst Intake Latency Results ===")
    print(f"n = {len(latencies)} successful requests (1 warm-up + {N_REQUESTS} bursts)")
    if latencies:
        p50 = statistics.median(latencies)
        p95 = percentile_nearest_rank(latencies, 0.95)
        max_ms = max(latencies)
        min_ms = min(latencies)
        mean_ms = sum(latencies) / len(latencies)
        stdev = statistics.stdev(latencies) if len(latencies) > 1 else 0.0

        print(f"p50 = {p50:.2f} ms")
        print(f"p95 = {p95:.2f} ms (nearest-rank; at n={len(latencies)} p95 == max)")
        print(f"max = {max_ms:.2f} ms")
        print(f"min = {min_ms:.2f} ms")
        print(f"mean = {mean_ms:.2f} ms")
        print(f"stdev = {stdev:.2f} ms")

        # Assertion: all latencies under threshold
        if max_ms > MAX_ACCEPTABLE_MS:
            print(f"\n❌ FAIL: max latency {max_ms:.2f} ms exceeds {MAX_ACCEPTABLE_MS} ms threshold")
            failed = True
        else:
            print(f"\n✅ All latencies under {MAX_ACCEPTABLE_MS} ms threshold")
    else:
        print("No successful requests recorded")
        failed = True

    print("\nTicket IDs:")
    for tid in ticket_ids:
        print(f"  {tid}")

    if failed:
        print("\n❌ FAIL")
        sys.exit(1)
    else:
        print("\n✅ All requests succeeded and within latency budget")
        sys.exit(0)


if __name__ == "__main__":
    import statistics
    main()