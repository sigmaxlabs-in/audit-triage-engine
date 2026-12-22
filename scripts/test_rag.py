#!/usr/bin/env python3
"""Recall@3 benchmark for hybrid search plus SOP re-ingest checks."""

import json
import subprocess
import sys

sys.path.insert(0, "/app")

from app.db import get_conn
from app.rag import hybrid_search, ingest_sops, parse_markdown_sops


TEST_CASES = [
    # 5 exact code/term queries
    ("SOP-202", "SOP-202"),
    ("SOP-303", "SOP-303"),
    ("SOP-101", "SOP-101"),
    ("SOP-107", "SOP-107"),
    ("SOP-202 excursion classification", "SOP-202"),
    # 5 natural language symptom queries
    ("freezer unit temperature rose above 8 degrees", "SOP-202"),
    ("vendor security assessment SOC2", "SOP-303"),
    ("deviation management escalation timeline", "SOP-101"),
    ("data integrity audit trail missing", "SOP-107"),
    ("equipment calibration drift two sigma", "SOP-104"),
]


def _run_check_command():
    return subprocess.run(
        [sys.executable, "/app/scripts/reingest_sops.py", "--check"],
        capture_output=True,
        text=True,
    )


def check_stale_chunk_removal():
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO sop_chunks
                    (chunk_id, sop_id, section, content, tsv)
                VALUES
                    ('SOP-STALE-TEST', 'SOP-STALE-TEST', 'stale', 'stale content',
                     to_tsvector('english', 'stale content'))
                ON CONFLICT (chunk_id) DO NOTHING
                """
            )
        conn.commit()
    finally:
        conn.close()

    summary = ingest_sops(force=True)
    if summary["status"] != "ingested":
        raise AssertionError(f"force ingest returned {summary}")

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS count FROM sop_chunks "
                "WHERE chunk_id = 'SOP-STALE-TEST'"
            )
            fake_count = cur.fetchone()["count"]
            cur.execute("SELECT COUNT(*) AS count FROM sop_chunks")
            total_count = cur.fetchone()["count"]
    finally:
        conn.close()

    parsed_count = len(parse_markdown_sops())
    assert fake_count == 0, "stale chunk survived re-ingest"
    assert total_count == parsed_count, (
        f"sop_chunks={total_count}, parsed={parsed_count}"
    )
    return f"stale chunk removed; chunk count matches parsed files ({total_count})"


def check_unchanged_rerun():
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS count FROM sop_versions")
            before = cur.fetchone()["count"]
    finally:
        conn.close()

    summary = ingest_sops()
    if summary["status"] != "unchanged":
        raise AssertionError(f"expected unchanged, got {summary}")
    if summary["embedded"]:
        raise AssertionError("unchanged run reported embedded=True")

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS count FROM sop_versions")
            after = cur.fetchone()["count"]
    finally:
        conn.close()
    assert after == before, f"sop_versions grew from {before} to {after}"
    return "unchanged re-run skips embedding and writes no version row"


def check_freshness_cli():
    fresh = _run_check_command()
    if fresh.returncode != 0:
        raise AssertionError(
            f"--check fresh exited {fresh.returncode}: "
            f"{fresh.stderr or fresh.stdout}"
        )
    if json.loads(fresh.stdout)["status"] != "fresh":
        raise AssertionError(f"--check fresh output: {fresh.stdout}")

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO sop_versions (corpus_hash, chunk_count, embedding_model)
                VALUES ('stale-hash-for-test', 0, 'test')
                """
            )
        conn.commit()
        try:
            stale = _run_check_command()
            if stale.returncode != 1:
                raise AssertionError(
                    f"--check stale exited {stale.returncode}: "
                    f"{stale.stderr or stale.stdout}"
                )
            if json.loads(stale.stdout)["status"] != "stale":
                raise AssertionError(f"--check stale output: {stale.stdout}")
        finally:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM sop_versions "
                    "WHERE corpus_hash = 'stale-hash-for-test'"
                )
            conn.commit()
    finally:
        conn.close()

    fresh_again = _run_check_command()
    if fresh_again.returncode != 0:
        raise AssertionError(
            f"--check after cleanup exited {fresh_again.returncode}"
        )
    return "--check exits 0 fresh, 1 stale"


def main():
    passed = 0
    unique_passed = 0
    total = len(TEST_CASES)

    print(f"Running Recall@3 benchmark ({total} queries)...\n")

    for query, expected_sop in TEST_CASES:
        results = hybrid_search(query, top_k=3)
        found_sops = [result["sop_id"] for result in results]
        unique_sops = len(found_sops) == len(set(found_sops))
        # Relevance floor may return fewer than 3 results; require at least one
        # and never more than top_k.
        within_top_k = 0 < len(found_sops) <= 3

        if expected_sop in found_sops:
            passed += 1
        if unique_sops and within_top_k:
            unique_passed += 1
        status = (
            "PASS"
            if expected_sop in found_sops and unique_sops and within_top_k
            else "FAIL"
        )

        print(f"[{status}] Query: '{query}'")
        print(
            f"       Expected: {expected_sop} | Top-3: {found_sops} "
            f"| unique SOPs: {unique_sops} | within top-3: {within_top_k}"
        )
        if not unique_sops:
            print("       Duplicate SOP evidence wastes a retrieval slot.")
        if expected_sop not in found_sops:
            for index, result in enumerate(results, 1):
                print(
                    f"       {index}. {result['chunk_id']} "
                    f"| score={result['rrf_score']:.4f}"
                )
        print()

    recall = (passed / total) * 100
    print(f"=== Recall@3: {passed}/{total} = {recall:.1f}% ===")
    print(f"=== Unique SOP results: {unique_passed}/{total} ===")

    reingest_checks = [
        ("Stale chunk removal", check_stale_chunk_removal),
        ("Unchanged re-run", check_unchanged_rerun),
        ("Freshness CLI", check_freshness_cli),
    ]
    extra_failures = 0
    print()
    for label, check in reingest_checks:
        try:
            message = check()
            print(f"[PASS] {label}: {message}")
        except Exception as exc:
            extra_failures += 1
            print(f"[FAIL] {label}: {type(exc).__name__}: {exc}")
    print(
        f"=== Re-ingest checks: "
        f"{len(reingest_checks) - extra_failures}/{len(reingest_checks)} passed ==="
    )

    if recall < 100 or unique_passed != total or extra_failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
