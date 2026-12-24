from datetime import date

import pytest

from scripts import scale_benchmark


def _postgres_available():
    try:
        from app.db import get_conn

        conn = get_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        finally:
            conn.close()
        return True
    except Exception:
        return False


def test_generate_synthetic_corpus_shape_and_metadata_coverage():
    corpus = scale_benchmark.generate_synthetic_corpus(120, seed=42)

    assert len(corpus) == 120
    required = {
        "chunk_id",
        "sop_id",
        "section",
        "content",
        "region",
        "language",
        "version",
        "effective_from",
    }
    assert all(required <= set(chunk) for chunk in corpus)
    assert len({chunk["chunk_id"] for chunk in corpus}) == 120
    assert len({chunk["sop_id"] for chunk in corpus}) == 120
    assert {chunk["region"] for chunk in corpus} == {"us", "eu", "apac"}
    assert {chunk["language"] for chunk in corpus} == {"en", "de", "ja"}
    assert {chunk["version"] for chunk in corpus} == {"v1", "v2"}
    assert len({chunk["effective_from"] for chunk in corpus}) > 1
    for chunk in corpus:
        assert date.fromisoformat(chunk["effective_from"])
        assert chunk["content"].strip()
        assert chunk["content"].split()[0].startswith("synthtoken")

    tokens = {chunk["content"].split()[0] for chunk in corpus}
    assert len(tokens) == 120


def test_generate_synthetic_corpus_is_seed_deterministic():
    first = scale_benchmark.generate_synthetic_corpus(50, seed=42)
    same = scale_benchmark.generate_synthetic_corpus(50, seed=42)
    different = scale_benchmark.generate_synthetic_corpus(50, seed=43)

    assert first == same
    assert first != different


def test_percentile_helper():
    assert scale_benchmark.percentile([10.0], 50) == 10.0
    assert scale_benchmark.percentile([10.0, 20.0, 30.0, 40.0], 50) == 25.0
    assert scale_benchmark.percentile([0.0, 100.0], 95) == 95.0
    with pytest.raises(ValueError):
        scale_benchmark.percentile([], 50)
    with pytest.raises(ValueError):
        scale_benchmark.percentile([1.0], 101)


def test_recall_at_k_helper():
    ranked = [["SYN-1", "SYN-2"], ["SYN-3"], []]
    expected = ["SYN-2", "SYN-9", "SYN-4"]

    assert scale_benchmark.recall_at(ranked, expected, 2) == pytest.approx(1 / 3)
    assert scale_benchmark.recall_at(ranked, expected, 1) == 0.0
    assert scale_benchmark.recall_at([], [], 3) == 0.0


def _passing_metrics():
    return {
        "docs": 200,
        "ingest_seconds": 1.5,
        "query_p50_ms": 12.0,
        "query_p95_ms": 40.0,
        "recall_at_3": 1.0,
        "recall_at_10": 1.0,
        "unrelated_zero_result": True,
    }


def test_evaluate_thresholds_pass_and_fail_details():
    thresholds = dict(scale_benchmark.DEFAULT_THRESHOLDS)
    passed = scale_benchmark.evaluate_thresholds(_passing_metrics(), thresholds)
    assert passed["status"] == "pass"
    assert passed["failures"] == []

    for mutation, expected_text in (
        ({"recall_at_3": 0.5}, "recall_at_3"),
        ({"recall_at_10": 0.5}, "recall_at_10"),
        ({"query_p95_ms": 99999.0}, "query_p95_ms"),
        ({"ingest_seconds": 99999.0}, "ingest_seconds"),
        ({"unrelated_zero_result": False}, "unrelated_zero_result"),
    ):
        metrics = {**_passing_metrics(), **mutation}
        failed = scale_benchmark.evaluate_thresholds(metrics, thresholds)
        assert failed["status"] == "fail"
        assert any(expected_text in failure for failure in failed["failures"])


def test_format_summary_includes_metrics_and_extrapolation_note():
    section = {
        "status": "pass",
        "docs": 200,
        "metrics": _passing_metrics(),
        "thresholds": dict(scale_benchmark.DEFAULT_THRESHOLDS),
        "details": "synthetic local benchmark; not a 10M-document throughput measurement",
    }
    output = scale_benchmark.format_summary(section)

    for key in (
        "status",
        "docs",
        "ingest_seconds",
        "query_p50_ms",
        "query_p95_ms",
        "recall_at_3",
        "recall_at_10",
        "unrelated_zero_result",
    ):
        assert key in output
    assert "not a 10M" in output or "not a 10M-document" in output


@pytest.mark.skipif(not _postgres_available(), reason="Postgres unavailable")
def test_run_scale_benchmark_integration_isolated_schema():
    from app.db import get_conn

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.sop_chunks') AS relation")
            relation = cur.fetchone()["relation"]
            before = None
            if relation is not None:
                cur.execute("SELECT COUNT(*) AS count FROM sop_chunks")
                before = cur.fetchone()["count"]
    finally:
        conn.close()

    section = scale_benchmark.run_scale_benchmark(
        docs=20,
        seed=7,
        min_recall_3=0.9,
        min_recall_10=0.9,
        max_p95_ms=60000.0,
        max_ingest_seconds=120.0,
        keep=False,
    )

    assert set(section) == {"status", "docs", "metrics", "thresholds", "details"}
    assert section["docs"] == 20
    assert section["status"] == "pass", section
    metrics = section["metrics"]
    assert metrics["docs"] == 20
    assert metrics["recall_at_3"] >= 0.9
    assert metrics["recall_at_10"] >= 0.9
    assert metrics["unrelated_zero_result"] is True
    assert metrics["ingest_seconds"] > 0
    assert metrics["query_p95_ms"] >= metrics["query_p50_ms"] > 0

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.sop_chunks') AS relation")
            relation = cur.fetchone()["relation"]
            after = None
            if relation is not None:
                cur.execute("SELECT COUNT(*) AS count FROM sop_chunks")
                after = cur.fetchone()["count"]
    finally:
        conn.close()
    assert after == before
