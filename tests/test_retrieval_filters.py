import datetime
import importlib
import inspect
import os
from unittest.mock import MagicMock, patch

import pytest

from app import db, rag


class _FakeVector:
    def __init__(self, value=0.0):
        self._value = value

    def __len__(self):
        return 384

    def tolist(self):
        return [self._value] * 384


class _FakeEmbedder:
    def embed(self, texts):
        return [_FakeVector() for _ in texts]


class _FakeCursor:
    def __init__(self, rows=None):
        self._rows = rows or []
        self.executed = []
        self._fetchone = None

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        return self

    def fetchone(self):
        return self._fetchone

    def fetchall(self):
        return self._rows


class _FakeConn:
    def __init__(self, rows=None):
        self.cursor_obj = _FakeCursor(rows)

    def cursor(self):
        return self.cursor_obj

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def _run_hybrid_search(filters):
    conn = _FakeConn()
    with (
        patch.object(rag, "get_embedder", return_value=_FakeEmbedder()),
        patch.object(rag, "register_vector"),
    ):
        results = rag.hybrid_search(
            "calibration drift",
            top_k=3,
            conn_factory=lambda: conn,
            filters=filters,
        )
    assert results == []
    return conn.cursor_obj.executed[0]


def test_hybrid_search_carries_retrieval_snapshot_sop_version():
    rows = [
        {
            "chunk_id": "c1",
            "sop_id": "SOP-101",
            "section": "s",
            "content": "c",
            "rrf_score": 0.031,
            "sop_version": "abc123def456",
        }
    ]
    conn = _FakeConn(rows)
    with (
        patch.object(rag, "get_embedder", return_value=_FakeEmbedder()),
        patch.object(rag, "register_vector"),
    ):
        results = rag.hybrid_search("quality deviation", conn_factory=lambda: conn)
    assert results[0]["sop_version"] == "abc123def456"
    sql, _ = conn.cursor_obj.executed[0]
    assert "sop_versions" in sql


def test_hybrid_search_without_filters_keeps_existing_params_and_no_filter_sql():
    sql, params = _run_hybrid_search(None)

    assert params == (
        [0.0] * 384,
        1.0 - rag.MIN_VECTOR_SIMILARITY,
        "calibration drift",
        "calibration drift",
        rag.MIN_KEYWORD_RANK,
        rag.MIN_RELEVANCE_SCORE,
        3,
    )
    for column in ("sc.region", "sc.language", "sc.version", "sc.effective_from"):
        assert column not in sql

    sql_empty, params_empty = _run_hybrid_search({})
    assert params_empty == params
    assert "sc.region" not in sql_empty


def test_hybrid_search_applies_metadata_filters_in_all_three_ctes():
    filters = {
        "region": "eu",
        "language": "de",
        "version": "v2",
        "effective_before": "2025-06-30",
    }
    sql, params = _run_hybrid_search(filters)

    assert sql.count("sc.region = %s") == 3
    assert sql.count("sc.language = %s") == 3
    assert sql.count("sc.version = %s") == 3
    assert sql.count("sc.effective_from <= %s::date") == 3

    metadata_params = ("eu", "de", "v2", "2025-06-30")
    assert params == (
        [0.0] * 384,
        1.0 - rag.MIN_VECTOR_SIMILARITY,
        *metadata_params,
        "calibration drift",
        "calibration drift",
        rag.MIN_KEYWORD_RANK,
        *metadata_params,
        *metadata_params,
        rag.MIN_RELEVANCE_SCORE,
        3,
    )


def test_hybrid_search_filter_values_are_parameters_not_sql():
    injected = "us'; DROP TABLE sop_chunks; --"
    sql, params = _run_hybrid_search({"region": injected})

    assert injected not in sql
    assert sql.count("sc.region = %s") == 3
    assert params.count(injected) == 3


def test_hybrid_search_accepts_date_object_for_effective_before():
    cutoff = datetime.date(2024, 2, 29)
    sql, params = _run_hybrid_search({"effective_before": cutoff})

    assert "sc.effective_from <= %s::date" in sql
    assert params.count(cutoff) == 3


def test_hybrid_search_rejects_unknown_filter_keys():
    with (
        patch.object(rag, "get_embedder", return_value=_FakeEmbedder()),
        patch.object(rag, "register_vector"),
    ):
        with pytest.raises(ValueError, match="unknown filter"):
            rag.hybrid_search(
                "query",
                conn_factory=lambda: _FakeConn(),
                filters={"tenant": "acme"},
            )


def test_ingest_sops_writes_metadata_defaults_and_explicit_values():
    chunks = [
        {
            "chunk_id": "SOP-101-S1",
            "sop_id": "SOP-101",
            "section": "Defaults",
            "content": "default metadata body",
        },
        {
            "chunk_id": "SOP-101-S2",
            "sop_id": "SOP-101",
            "section": "Explicit",
            "content": "explicit metadata body",
            "region": "eu",
            "language": "de",
            "version": "v2",
            "effective_from": "2024-06-01",
        },
    ]
    conn = _FakeConn()

    with (
        patch.object(rag, "parse_markdown_sops", return_value=chunks),
        patch.object(rag, "get_conn", return_value=conn),
        patch.object(rag, "register_vector"),
        patch.object(rag, "get_embedder", return_value=_FakeEmbedder()),
    ):
        summary = rag.ingest_sops()

    assert summary["status"] == "ingested"
    insert_calls = [
        (sql, params)
        for sql, params in conn.cursor_obj.executed
        if "INSERT INTO sop_chunks" in sql
    ]
    assert len(insert_calls) == 2
    sql, _ = insert_calls[0]
    for column in ("region", "language", "version", "effective_from"):
        assert column in sql
        assert f"{column} = EXCLUDED.{column}" in sql

    first_params = insert_calls[0][1]
    second_params = insert_calls[1][1]
    assert first_params[6:10] == ("global", "en", "v1", "1970-01-01")
    assert second_params[6:10] == ("eu", "de", "v2", "2024-06-01")


def test_corpus_hash_ignores_retrieval_metadata():
    base = [{"chunk_id": "SOP-101-S1", "content": "body"}]
    with_metadata = [
        {
            **base[0],
            "region": "apac",
            "language": "ja",
            "version": "v2",
            "effective_from": "2025-01-01",
        }
    ]
    assert rag.compute_corpus_hash(base) == rag.compute_corpus_hash(with_metadata)


def test_init_db_contains_idempotent_metadata_and_index_migrations():
    source = inspect.getsource(db.init_db)

    for needle in (
        "ADD COLUMN IF NOT EXISTS region TEXT NOT NULL DEFAULT 'global'",
        "ADD COLUMN IF NOT EXISTS language TEXT NOT NULL DEFAULT 'en'",
        "ADD COLUMN IF NOT EXISTS version TEXT NOT NULL DEFAULT 'v1'",
        "ADD COLUMN IF NOT EXISTS effective_from DATE NOT NULL DEFAULT '1970-01-01'",
        "CREATE INDEX IF NOT EXISTS idx_sop_tsv ON sop_chunks USING GIN(tsv)",
        "CREATE INDEX IF NOT EXISTS idx_sop_embedding_hnsw ON sop_chunks USING hnsw (embedding vector_cosine_ops)",
        "CREATE INDEX IF NOT EXISTS idx_sop_metadata ON sop_chunks (region, language, version, effective_from)",
    ):
        assert needle in source, f"init_db missing migration: {needle}"


def test_embedding_model_defaults_to_bge_small():
    try:
        with patch.dict(os.environ, {}, clear=True):
            importlib.reload(rag)
            assert rag.EMBEDDING_MODEL == "BAAI/bge-small-en-v1.5"
    finally:
        importlib.reload(rag)


def test_embedding_model_reads_env_override_and_is_passed_to_text_embedding():
    custom = "intfloat/multilingual-e5-small"
    try:
        with patch.dict(os.environ, {"EMBEDDING_MODEL": custom}):
            importlib.reload(rag)
            assert rag.EMBEDDING_MODEL == custom
            fake_text_embedding = MagicMock(return_value="custom-embedder")
            with patch.object(rag, "TextEmbedding", fake_text_embedding):
                rag._embedder = None
                assert rag.get_embedder() == "custom-embedder"
            fake_text_embedding.assert_called_once_with(model_name=custom)
    finally:
        importlib.reload(rag)
