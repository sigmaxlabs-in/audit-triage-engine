#!/usr/bin/env python3
"""Synthetic retrieval scale/metadata benchmark.

The benchmark exercises the real app.rag.hybrid_search path against an isolated
temporary Postgres schema named bench_<uuid>. Local N docs are synthetic; this
is a schema/filter/index seam check, not a 10M-document throughput measurement.
"""

import argparse
import json
import os
import random
import sys
import time
import uuid
from datetime import date, timedelta
from pathlib import Path

import psycopg
from pgvector.psycopg import register_vector
from psycopg import sql
from psycopg.rows import dict_row

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import rag

REGIONS = ("us", "eu", "apac")
LANGUAGES = ("en", "de", "ja")
VERSIONS = ("v1", "v2")
DOMAIN_TOPICS = (
    ("Deviation triage", "deviation triage batch record review escalation containment"),
    ("Calibration drift", "calibration drift equipment qualification measurement tolerance"),
    ("Cold storage excursion", "cold storage temperature excursion freezer monitoring alarm"),
    ("Supplier qualification", "supplier qualification vendor audit quality agreement"),
    ("Cleaning validation", "cleaning validation swab sampling aseptic processing rinse"),
    ("Data integrity", "data integrity audit trail access control retention"),
    ("CAPA investigation", "capa investigation root cause corrective action verification"),
    ("Change control", "change control document approval impact assessment rollback"),
)
UNRELATED_QUERIES = (
    "sourdough bread starter feeding ratio",
    "mountain hiking weather forecast summit elevation",
    "guitar chord progression practice routine",
    "ocean tide chart surf fishing",
    "basketball playoff scores player statistics",
    "poetry contest haiku submission",
    "dog grooming nail trimming appointment",
    "orchestra concert ticket seating chart",
    "camping tent waterproofing sleeping bag care",
    "vegetarian pasta recipe basil tomatoes",
)
DEFAULT_THRESHOLDS = {
    "min_recall_3": 0.95,
    "min_recall_10": 0.95,
    "max_p95_ms": 500.0,
    "max_ingest_seconds": 300.0,
    "require_unrelated_zero_result": True,
}
LOCAL_NOTE = (
    "Synthetic local corpus benchmark; extrapolation from this N is not a "
    "10M-document throughput measurement."
)


def generate_synthetic_corpus(docs: int, seed: int = 42) -> list[dict]:
    """Generate deterministic synthetic SOP chunks with metadata and unique tokens."""
    rng = random.Random(seed)
    start_day = date(2018, 1, 1)
    day_span = (date(2026, 12, 31) - start_day).days
    corpus = []
    for index in range(docs):
        token = f"synthtoken{index:06d}"
        region = REGIONS[index % len(REGIONS)]
        language = LANGUAGES[(index // len(REGIONS)) % len(LANGUAGES)]
        version = VERSIONS[
            (index // (len(REGIONS) * len(LANGUAGES))) % len(VERSIONS)
        ]
        topic_section, topic_phrase = DOMAIN_TOPICS[
            rng.randrange(len(DOMAIN_TOPICS))
        ]
        effective_from = start_day + timedelta(days=rng.randrange(day_span + 1))
        sop_id = f"SYN-{index:06d}"
        corpus.append(
            {
                "chunk_id": f"{sop_id}-S1",
                "sop_id": sop_id,
                "section": f"{topic_section} {token}",
                "content": (
                    f"{token} {topic_section} controlled procedure. {topic_phrase}. "
                    f"Region {region} language {language} version {version}."
                ),
                "region": region,
                "language": language,
                "version": version,
                "effective_from": effective_from.isoformat(),
            }
        )
    return corpus


def build_labeled_queries(
    corpus: list[dict], limit: int = 100, seed: int = 42
) -> list[dict]:
    """Pick deterministic labeled target-doc queries with matching metadata filters."""
    count = min(limit, len(corpus))
    if count == 0:
        return []
    chosen = random.Random(seed + 1).sample(corpus, count)
    chosen.sort(key=lambda chunk: chunk["chunk_id"])
    return [
        {
            "query": chunk["content"],
            "expected_sop_id": chunk["sop_id"],
            "filters": {
                "region": chunk["region"],
                "language": chunk["language"],
                "version": chunk["version"],
                "effective_before": chunk["effective_from"],
            },
        }
        for chunk in chosen
    ]


def percentile(values: list[float], percentile_value: float) -> float:
    if not values:
        raise ValueError("percentile requires at least one value")
    if not 0 <= percentile_value <= 100:
        raise ValueError("percentile must be between 0 and 100")
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile_value / 100
    lower_index = int(position)
    upper_index = min(lower_index + 1, len(ordered) - 1)
    fraction = position - lower_index
    return ordered[lower_index] + (
        ordered[upper_index] - ordered[lower_index]
    ) * fraction


def recall_at(
    ranked_sop_ids: list[list[str]], expected_sop_ids: list[str], k: int
) -> float:
    if len(ranked_sop_ids) != len(expected_sop_ids):
        raise ValueError("ranked and expected result lists must have equal length")
    if not expected_sop_ids:
        return 0.0
    hits = sum(
        expected in ranked[:k]
        for ranked, expected in zip(ranked_sop_ids, expected_sop_ids, strict=True)
    )
    return hits / len(expected_sop_ids)


def evaluate_thresholds(metrics: dict, thresholds: dict) -> dict:
    failures = []
    min_recall_3 = thresholds.get("min_recall_3", DEFAULT_THRESHOLDS["min_recall_3"])
    min_recall_10 = thresholds.get("min_recall_10", DEFAULT_THRESHOLDS["min_recall_10"])
    max_p95_ms = thresholds.get("max_p95_ms", DEFAULT_THRESHOLDS["max_p95_ms"])
    max_ingest_seconds = thresholds.get(
        "max_ingest_seconds", DEFAULT_THRESHOLDS["max_ingest_seconds"]
    )
    require_zero = thresholds.get(
        "require_unrelated_zero_result",
        DEFAULT_THRESHOLDS["require_unrelated_zero_result"],
    )
    if metrics["recall_at_3"] < min_recall_3:
        failures.append(
            f"recall_at_3 {metrics['recall_at_3']:.4f} < {min_recall_3:.4f}"
        )
    if metrics["recall_at_10"] < min_recall_10:
        failures.append(
            f"recall_at_10 {metrics['recall_at_10']:.4f} < {min_recall_10:.4f}"
        )
    if metrics["query_p95_ms"] > max_p95_ms:
        failures.append(
            f"query_p95_ms {metrics['query_p95_ms']:.3f} > {max_p95_ms:.3f}"
        )
    if (
        max_ingest_seconds is not None
        and metrics["ingest_seconds"] > max_ingest_seconds
    ):
        failures.append(
            f"ingest_seconds {metrics['ingest_seconds']:.4f} > {max_ingest_seconds:.4f}"
        )
    if require_zero and not metrics["unrelated_zero_result"]:
        failures.append(
            "unrelated_zero_result is False; unrelated queries returned results"
        )
    return {
        "status": "pass" if not failures else "fail",
        "failures": failures,
        "details": "all thresholds met" if not failures else "; ".join(failures),
    }


def format_summary(section: dict) -> str:
    lines = [
        "Synthetic Retrieval Scale Benchmark",
        f"NOTE: {LOCAL_NOTE}",
        f"status: {section['status']}",
        f"docs: {section['docs']}",
        "metrics:",
    ]
    for key, value in section["metrics"].items():
        lines.append(f"  {key}: {value}")
    lines.append(f"details: {section['details']}")
    return "\n".join(lines)


def _connect(database_url: str, schema: str | None = None):
    kwargs = {"row_factory": dict_row}
    if schema:
        kwargs["options"] = f"-c search_path={schema},public"
    return psycopg.connect(database_url, **kwargs)


def _create_benchmark_schema(conn, schema: str) -> None:
    ident = sql.Identifier(schema)
    with conn.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
        cur.execute(sql.SQL("CREATE SCHEMA {}").format(ident))
        cur.execute(
            sql.SQL(
                """
                CREATE TABLE {}.sop_chunks (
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
            ).format(ident)
        )
    conn.commit()


def _create_benchmark_indexes(conn, schema: str) -> None:
    ident = sql.Identifier(schema)
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL(
                "CREATE INDEX IF NOT EXISTS idx_bench_tsv "
                "ON {}.sop_chunks USING GIN(tsv)"
            ).format(ident)
        )
        cur.execute(
            sql.SQL(
                "CREATE INDEX IF NOT EXISTS idx_bench_embedding_hnsw "
                "ON {}.sop_chunks USING hnsw (embedding vector_cosine_ops)"
            ).format(ident)
        )
        cur.execute(
            sql.SQL(
                "CREATE INDEX IF NOT EXISTS idx_bench_metadata "
                "ON {}.sop_chunks (region, language, version, effective_from)"
            ).format(ident)
        )
    conn.commit()


def _drop_benchmark_schema(conn, schema: str) -> None:
    with conn.cursor() as cur:
        cur.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                sql.Identifier(schema)
            )
        )
    conn.commit()


def run_scale_benchmark(
    docs: int = 1000,
    seed: int = 42,
    *,
    min_recall_3: float = DEFAULT_THRESHOLDS["min_recall_3"],
    min_recall_10: float = DEFAULT_THRESHOLDS["min_recall_10"],
    max_p95_ms: float = DEFAULT_THRESHOLDS["max_p95_ms"],
    max_ingest_seconds: float | None = DEFAULT_THRESHOLDS["max_ingest_seconds"],
    keep: bool = False,
    database_url: str | None = None,
) -> dict:
    """Run the synthetic benchmark in an isolated schema and return a section dict.

    Local N is synthetic and extrapolation is not a 10M-document throughput claim.
    """
    if docs < 1:
        raise ValueError("docs must be >= 1")
    database_url = database_url or os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required to connect to the database")

    thresholds = {
        "min_recall_3": min_recall_3,
        "min_recall_10": min_recall_10,
        "max_p95_ms": max_p95_ms,
        "max_ingest_seconds": max_ingest_seconds,
        "require_unrelated_zero_result": True,
    }
    corpus = generate_synthetic_corpus(docs, seed=seed)
    schema = f"bench_{uuid.uuid4().hex[:12]}"
    admin_conn = _connect(database_url)
    try:
        _create_benchmark_schema(admin_conn, schema)
        ingest_conn = _connect(database_url, schema=schema)
        try:
            register_vector(ingest_conn)
            start = time.perf_counter()
            vectors = [
                vector.tolist()
                for vector in rag.get_embedder().embed(
                    [chunk["content"] for chunk in corpus]
                )
            ]
            if len(vectors) != len(corpus):
                raise ValueError(
                    f"Expected {len(corpus)} embeddings, received {len(vectors)}"
                )
            for chunk, vector in zip(corpus, vectors, strict=True):
                if len(vector) != 384:
                    raise ValueError(
                        f"Expected 384-dimensional embedding for {chunk['chunk_id']}, "
                        f"received {len(vector)}"
                    )
            rows = [
                (
                    chunk["chunk_id"],
                    chunk["sop_id"],
                    chunk["section"],
                    chunk["content"],
                    vector,
                    chunk["content"],
                    chunk["region"],
                    chunk["language"],
                    chunk["version"],
                    chunk["effective_from"],
                )
                for chunk, vector in zip(corpus, vectors, strict=True)
            ]
            with ingest_conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO sop_chunks
                        (chunk_id, sop_id, section, content, embedding, tsv,
                         region, language, version, effective_from)
                    VALUES (%s, %s, %s, %s, %s, to_tsvector('english', %s),
                            %s, %s, %s, %s)
                    """,
                    rows,
                )
            ingest_conn.commit()
            _create_benchmark_indexes(ingest_conn, schema)
            ingest_seconds = time.perf_counter() - start
        finally:
            ingest_conn.close()

        def conn_factory():
            return _connect(database_url, schema=schema)

        labeled = build_labeled_queries(
            corpus, limit=min(100, docs), seed=seed
        )
        latencies_ms = []
        ranked = []
        for item in labeled:
            query_start = time.perf_counter()
            matches = rag.hybrid_search(
                item["query"],
                top_k=10,
                conn_factory=conn_factory,
                filters=item["filters"],
            )
            latencies_ms.append((time.perf_counter() - query_start) * 1000)
            ranked.append([match["sop_id"] for match in matches])

        expected = [item["expected_sop_id"] for item in labeled]
        unrelated_zero_result = True
        for query in UNRELATED_QUERIES:
            if rag.hybrid_search(query, top_k=3, conn_factory=conn_factory):
                unrelated_zero_result = False

        metrics = {
            "docs": len(corpus),
            "ingest_seconds": round(ingest_seconds, 4),
            "query_p50_ms": round(percentile(latencies_ms, 50), 3),
            "query_p95_ms": round(percentile(latencies_ms, 95), 3),
            "recall_at_3": round(recall_at(ranked, expected, 3), 4),
            "recall_at_10": round(recall_at(ranked, expected, 10), 4),
            "unrelated_zero_result": unrelated_zero_result,
        }
        verdict = evaluate_thresholds(metrics, thresholds)
        details = (
            f"{verdict['details']}. {LOCAL_NOTE} "
            f"Labeled queries: {len(labeled)}; unrelated queries: "
            f"{len(UNRELATED_QUERIES)}; schema: {schema} "
            f"({'kept' if keep else 'dropped'})."
        )
        return {
            "status": verdict["status"],
            "docs": docs,
            "metrics": metrics,
            "thresholds": thresholds,
            "details": details,
        }
    finally:
        try:
            if not keep:
                _drop_benchmark_schema(admin_conn, schema)
        finally:
            admin_conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docs", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--min-recall-3",
        type=float,
        default=DEFAULT_THRESHOLDS["min_recall_3"],
    )
    parser.add_argument(
        "--min-recall-10",
        type=float,
        default=DEFAULT_THRESHOLDS["min_recall_10"],
    )
    parser.add_argument(
        "--max-p95-ms",
        type=float,
        default=DEFAULT_THRESHOLDS["max_p95_ms"],
    )
    parser.add_argument(
        "--max-ingest-seconds",
        type=float,
        default=DEFAULT_THRESHOLDS["max_ingest_seconds"],
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="keep the isolated benchmark schema for inspection",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="write the benchmark section JSON to this path",
    )
    args = parser.parse_args(argv)
    try:
        section = run_scale_benchmark(
            docs=args.docs,
            seed=args.seed,
            min_recall_3=args.min_recall_3,
            min_recall_10=args.min_recall_10,
            max_p95_ms=args.max_p95_ms,
            max_ingest_seconds=args.max_ingest_seconds,
            keep=args.keep,
        )
    except Exception as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    print(format_summary(section))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(section, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return 0 if section["status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
