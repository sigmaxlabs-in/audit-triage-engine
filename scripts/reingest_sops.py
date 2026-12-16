#!/usr/bin/env python3
"""Sync docs/sops Markdown into Postgres; plug point for watcher/cron/CI.

Exit codes: 0 ok/fresh, 1 stale (--check only), 2 error.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import get_conn
from app.rag import compute_corpus_hash, ingest_sops, parse_markdown_sops


def check_freshness() -> tuple[dict, int]:
    chunks = parse_markdown_sops()
    if not chunks:
        raise ValueError("No SOP chunks found")
    corpus_hash = compute_corpus_hash(chunks)
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT corpus_hash FROM sop_versions ORDER BY id DESC LIMIT 1"
            )
            row = cur.fetchone()
    finally:
        conn.close()
    previous_hash = row["corpus_hash"] if row else None
    status = "fresh" if previous_hash == corpus_hash else "stale"
    summary = {
        "status": status,
        "corpus_hash": corpus_hash,
        "previous_hash": previous_hash,
        "chunk_count": len(chunks),
        "embedded": False,
    }
    return summary, 0 if status == "fresh" else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="compare files with the latest version row; no writes; exit 1 if stale",
    )
    mode.add_argument(
        "--force",
        action="store_true",
        help="re-embed and record a version row even when the corpus is unchanged",
    )
    args = parser.parse_args()

    try:
        if args.check:
            summary, code = check_freshness()
        else:
            summary = ingest_sops(force=args.force)
            code = 0
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    print(json.dumps(summary))
    return code


if __name__ == "__main__":
    sys.exit(main())
