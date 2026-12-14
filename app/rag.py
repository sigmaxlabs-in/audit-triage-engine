from pathlib import Path
from typing import Dict, List

from fastembed import TextEmbedding
from pgvector.psycopg import register_vector

from app.db import get_conn


embedder = TextEmbedding(model_name="BAAI/bge-small-en-v1.5")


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


def ingest_sops():
    chunks = parse_markdown_sops()
    if not chunks:
        print("No chunks found")
        return

    texts = [chunk["content"] for chunk in chunks]
    vectors = list(embedder.embed(texts))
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

    conn = get_conn()
    try:
        register_vector(conn)
        with conn.cursor() as cur:
            for chunk, vector in zip(chunks, vectors, strict=True):
                cur.execute(
                    """
                    INSERT INTO sop_chunks
                        (chunk_id, sop_id, section, content, embedding, tsv)
                    VALUES (%s, %s, %s, %s, %s, to_tsvector('english', %s))
                    ON CONFLICT (chunk_id) DO UPDATE SET
                        sop_id = EXCLUDED.sop_id,
                        section = EXCLUDED.section,
                        content = EXCLUDED.content,
                        embedding = EXCLUDED.embedding,
                        tsv = EXCLUDED.tsv
                    """,
                    (
                        chunk["chunk_id"],
                        chunk["sop_id"],
                        chunk["section"],
                        chunk["content"],
                        vector.tolist(),
                        chunk["content"],
                    ),
                )
        conn.commit()
        print(f"Ingested {len(chunks)} chunks")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def hybrid_search(query: str, top_k: int = 3) -> List[Dict]:
    q_vec = list(embedder.embed([query]))[0].tolist()
    sql = """
        WITH vec_search AS (
            SELECT chunk_id,
                   ROW_NUMBER() OVER (ORDER BY embedding <=> %s::vector) AS v_rank
            FROM sop_chunks
            ORDER BY embedding <=> %s::vector
            LIMIT 10
        ),
        search_terms AS (
            SELECT %s::text AS query_text
        ),
        kw_search AS (
            SELECT chunk_id,
                   ROW_NUMBER() OVER (
                       ORDER BY
                           (search_terms.query_text ILIKE '%%' || sop_id || '%%') DESC,
                           ts_rank(tsv, plainto_tsquery('english', %s)) DESC
                   ) AS k_rank
            FROM sop_chunks
            CROSS JOIN search_terms
            WHERE tsv @@ plainto_tsquery('english', %s)
               OR search_terms.query_text ILIKE '%%' || sop_id || '%%'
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
        ),
        ranked_results AS (
            SELECT scored_results.*,
                   ROW_NUMBER() OVER (
                       PARTITION BY sop_id
                       ORDER BY rrf_score DESC, chunk_id
                   ) AS sop_rank
            FROM scored_results
        )
        SELECT chunk_id, sop_id, section, content, rrf_score
        FROM ranked_results
        WHERE sop_rank = 1
        ORDER BY rrf_score DESC, chunk_id
        LIMIT %s
    """

    conn = get_conn()
    try:
        register_vector(conn)
        with conn.cursor() as cur:
            cur.execute(sql, (q_vec, q_vec, query, query, query, top_k))
            rows = cur.fetchall()
    finally:
        conn.close()

    return [
        {
            "chunk_id": row["chunk_id"],
            "sop_id": row["sop_id"],
            "section": row["section"],
            "content": row["content"],
            "rrf_score": float(row["rrf_score"]),
        }
        for row in rows
    ]
