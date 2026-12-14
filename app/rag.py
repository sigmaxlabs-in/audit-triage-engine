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
