import hashlib
import math
import os
from pathlib import Path
from typing import Any, Dict, List

from fastembed import TextEmbedding
from pgvector.psycopg import register_vector

from app.db import get_conn

# Swap EMBEDDING_MODEL (or set the environment variable) to a multilingual
# 384-dimensional model to change the embedding seam without schema changes.
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
_INGEST_LOCK_KEY = 424242
_CHUNK_METADATA_DEFAULTS = {
    "region": "global",
    "language": "en",
    "version": "v1",
    "effective_from": "1970-01-01",
}
_FILTER_COLUMNS = (
    ("region", "sc.region = %s"),
    ("language", "sc.language = %s"),
    ("version", "sc.version = %s"),
    ("effective_before", "sc.effective_from <= %s::date"),
)
# Calibrated for RRF k=60 and a top-10 candidate window: unrelated queries are
# rejected before retrieval, and weak candidates below this floor are dropped.
# On the 20-chunk corpus, unrelated queries max out around 0.56 cosine
# similarity and 0.009 ts_rank, while relevant matches score >= 0.61 / 0.01.
MIN_VECTOR_SIMILARITY = 0.58
MIN_KEYWORD_RANK = 0.01
MIN_RELEVANCE_SCORE = 0.015

_embedder: TextEmbedding | None = None


def get_embedder() -> TextEmbedding:
    """Load the local embedding model on first use so imports stay cheap."""
    global _embedder
    if _embedder is None:
        _embedder = TextEmbedding(model_name=EMBEDDING_MODEL)
    return _embedder


def parse_markdown_sops(folder_path: str = "docs/sops") -> List[Dict]:
    """Parse SOP Markdown files into one chunk per section heading."""
    chunks = []
    folder = Path(folder_path)

    for md_file in sorted(folder.glob("*.md")):
        sop_id = md_file.stem
        content = md_file.read_text(encoding="utf-8")

        for idx, section in enumerate(content.split("\n## ")[1:], 1):
            lines = section.strip().split("\n", 1)
            section_title = lines[0].strip()
            section_body = lines[1].strip() if len(lines) > 1 else ""

            chunks.append(
                {
                    "chunk_id": f"{sop_id}-S{idx}",
                    "sop_id": sop_id,
                    "section": section_title,
                    "content": section_body,
                }
            )

    return chunks


def compute_corpus_hash(chunks: List[Dict]) -> str:
    """Fingerprint the parsed corpus so unchanged re-ingests can be skipped."""
    lines = sorted(f"{chunk['chunk_id']}:{chunk['content']}" for chunk in chunks)
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def current_sop_version(conn) -> str | None:
    """Return the short version stamp of the live SOP corpus, if one exists."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT corpus_hash FROM sop_versions ORDER BY id DESC LIMIT 1"
        )
        row = cur.fetchone()
    return row["corpus_hash"][:12] if row else None


def ingest_sops(*, force: bool = False) -> Dict:
    """Sync sop_chunks with docs/sops and record a version row when changed."""
    chunks = parse_markdown_sops()
    if not chunks:
        raise ValueError("No SOP chunks found; refusing to ingest")

    corpus_hash = compute_corpus_hash(chunks)

    conn = get_conn()
    try:
        register_vector(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s)", (_INGEST_LOCK_KEY,))
            cur.execute(
                "SELECT corpus_hash FROM sop_versions ORDER BY id DESC LIMIT 1"
            )
            row = cur.fetchone()

        previous_hash = row["corpus_hash"] if row else None
        if previous_hash == corpus_hash and not force:
            conn.rollback()
            return {
                "status": "unchanged",
                "corpus_hash": corpus_hash,
                "previous_hash": previous_hash,
                "chunk_count": len(chunks),
                "embedded": False,
            }

        texts = [chunk["content"] for chunk in chunks]
        vectors = list(get_embedder().embed(texts))
        if len(vectors) != len(chunks):
            raise ValueError(
                f"Expected {len(chunks)} embeddings, received {len(vectors)}"
            )

        for chunk, vector in zip(chunks, vectors, strict=True):
            if len(vector) != 384:
                raise ValueError(
                    f"Expected a 384-dimensional embedding for {chunk['chunk_id']}, "
                    f"received {len(vector)} dimensions"
                )

        with conn.cursor() as cur:
            for chunk, vector in zip(chunks, vectors, strict=True):
                metadata = [
                    chunk.get(key) or default
                    for key, default in _CHUNK_METADATA_DEFAULTS.items()
                ]
                cur.execute(
                    """
                    INSERT INTO sop_chunks
                        (chunk_id, sop_id, section, content, embedding, tsv,
                         region, language, version, effective_from)
                    VALUES (%s, %s, %s, %s, %s, to_tsvector('english', %s),
                            %s, %s, %s, %s)
                    ON CONFLICT (chunk_id) DO UPDATE SET
                        sop_id = EXCLUDED.sop_id,
                        section = EXCLUDED.section,
                        content = EXCLUDED.content,
                        embedding = EXCLUDED.embedding,
                        tsv = EXCLUDED.tsv,
                        region = EXCLUDED.region,
                        language = EXCLUDED.language,
                        version = EXCLUDED.version,
                        effective_from = EXCLUDED.effective_from
                    """,
                    (
                        chunk["chunk_id"],
                        chunk["sop_id"],
                        chunk["section"],
                        chunk["content"],
                        vector.tolist(),
                        chunk["content"],
                        *metadata,
                    ),
                )
            cur.execute(
                "DELETE FROM sop_chunks WHERE chunk_id <> ALL(%s)",
                ([chunk["chunk_id"] for chunk in chunks],),
            )
            cur.execute(
                """
                INSERT INTO sop_versions
                    (corpus_hash, chunk_count, embedding_model)
                VALUES (%s, %s, %s)
                """,
                (corpus_hash, len(chunks), EMBEDDING_MODEL),
            )
        conn.commit()
        return {
            "status": "ingested",
            "corpus_hash": corpus_hash,
            "previous_hash": previous_hash,
            "chunk_count": len(chunks),
            "embedded": True,
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def is_relevant_score(score: Any) -> bool:
    return (
        not isinstance(score, bool)
        and isinstance(score, (int, float))
        and math.isfinite(score)
        and score >= MIN_RELEVANCE_SCORE
    )


def _build_filter_clause(filters: Dict[str, Any] | None) -> tuple[str, List[Any]]:
    if not filters:
        return "", []
    if not isinstance(filters, dict):
        raise ValueError("filters must be a dict")
    unknown = set(filters) - {key for key, _ in _FILTER_COLUMNS}
    if unknown:
        raise ValueError(f"unknown filter keys: {', '.join(sorted(unknown))}")
    clauses = []
    params = []
    for key, clause in _FILTER_COLUMNS:
        if key in filters and filters[key] is not None:
            clauses.append(clause)
            params.append(filters[key])
    return "".join(f" AND {clause}" for clause in clauses), params


def hybrid_search(
    query: str, top_k: int = 3, conn_factory=None, filters: Dict[str, Any] | None = None
) -> List[Dict]:
    filter_clause, filter_params = _build_filter_clause(filters)
    q_vec = list(get_embedder().embed([query]))[0].tolist()
    sql = f"""
        WITH query_vec AS (
            SELECT %s::vector AS embedding
        ),
        vec_search AS (
            SELECT sc.chunk_id,
                   ROW_NUMBER() OVER (
                       ORDER BY sc.embedding <=> qv.embedding
                   ) AS v_rank
            FROM sop_chunks sc
            CROSS JOIN query_vec qv
            WHERE sc.embedding <=> qv.embedding <= %s{filter_clause}
            ORDER BY sc.embedding <=> qv.embedding
            LIMIT 10
        ),
        search_terms AS (
            SELECT %s::text AS query_text,
                   -- plainto_tsquery ANDs all words; long ticket text rarely matches
                   -- any chunk. Use OR so partial matches still rank.
                   regexp_replace(
                       plainto_tsquery('english', %s)::text,
                       ' & ', ' | ', 'g'
                   )::tsquery AS ts_query
        ),
        kw_search AS (
            SELECT sc.chunk_id,
                   ROW_NUMBER() OVER (
                       ORDER BY
                           (search_terms.query_text ILIKE '%%' || sc.sop_id || '%%') DESC,
                           ts_rank(sc.tsv, search_terms.ts_query) DESC
                   ) AS k_rank
            FROM sop_chunks sc
            CROSS JOIN search_terms
            WHERE ((sc.tsv @@ search_terms.ts_query
                    AND ts_rank(sc.tsv, search_terms.ts_query) >= %s)
                   OR search_terms.query_text ILIKE '%%' || sc.sop_id || '%%'){filter_clause}
            ORDER BY k_rank
            LIMIT 10
        ),
        scored_results AS (
            SELECT sc.chunk_id, sc.sop_id, sc.section, sc.content,
                   COALESCE(1.0 / (60 + v.v_rank), 0)
                       + COALESCE(1.0 / (60 + k.k_rank), 0) AS rrf_score
            FROM sop_chunks sc
            LEFT JOIN vec_search v ON sc.chunk_id = v.chunk_id
            LEFT JOIN kw_search k ON sc.chunk_id = k.chunk_id
            WHERE (v.chunk_id IS NOT NULL OR k.chunk_id IS NOT NULL){filter_clause}
        ),
        ranked_results AS (
            SELECT scored_results.*,
                   ROW_NUMBER() OVER (
                       PARTITION BY sop_id
                       ORDER BY rrf_score DESC, chunk_id
                   ) AS sop_rank
            FROM scored_results
            WHERE rrf_score > 0 AND rrf_score >= %s
        )
        SELECT chunk_id, sop_id, section, content, rrf_score,
               (SELECT LEFT(corpus_hash, 12) FROM sop_versions
                ORDER BY id DESC LIMIT 1) AS sop_version
        FROM ranked_results
        WHERE sop_rank = 1
        ORDER BY rrf_score DESC, chunk_id
        LIMIT %s
    """

    conn = (conn_factory or get_conn)()
    try:
        register_vector(conn)
        with conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    q_vec,
                    1.0 - MIN_VECTOR_SIMILARITY,
                    *filter_params,
                    query,
                    query,
                    MIN_KEYWORD_RANK,
                    *filter_params,
                    *filter_params,
                    MIN_RELEVANCE_SCORE,
                    top_k,
                ),
            )
            rows = cur.fetchall()
    finally:
        conn.close()

    results = []
    for row in rows:
        score = float(row["rrf_score"])
        if is_relevant_score(score):
            item = {
                "chunk_id": row["chunk_id"],
                "sop_id": row["sop_id"],
                "section": row["section"],
                "content": row["content"],
                "rrf_score": score,
            }
            if row.get("sop_version"):
                item["sop_version"] = row["sop_version"]
            results.append(item)
    return results
