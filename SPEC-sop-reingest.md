# Spec: SOP Re-Ingest & Version Stamp (`sop-reingest`)

Status: DRAFT — awaiting human approval (no code written yet).

## Objective

Updating `docs/sops/*.md` today is partial: `ingest_sops()` upserts the chunks it finds by positional id (`SOP-101-S1`, `-S2`, ...) but never deletes chunks whose section or file is gone, and nothing records *which* SOP corpus a triage result was produced from.

**Users:** the operator who edits SOP markdown files; an auditor reading `triage_result`.

**Success criteria (all testable):**
1. Delete a `##` section from an SOP file, re-run `ingest_sops()` → that chunk is gone; `COUNT(*) FROM sop_chunks` equals the parsed chunk count.
2. Delete an SOP file entirely, re-run `ingest_sops()` → its chunks are gone.
3. Every successful ingest inserts exactly one `sop_versions` row: `corpus_hash` (sha256 over sorted `chunk_id:content` lines), `chunk_count`, `embedding_model`, `ingested_at`.
4. A triage result written after this change carries `sop_version` = current `corpus_hash` (null-safe if no version row exists).
5. `scripts/test_rag.py` stays Recall@3 10/10 and gains one live check proving stale-chunk removal.
6. `scripts/check_triage.py` stays 15/15 and stays offline (CI has no Postgres).
7. Handbook and README document the update command and what it deletes/records.

## Tech Stack

Unchanged: Python 3.12, Postgres 16 + pgvector, fastembed `BAAI/bge-small-en-v1.5` (384 dims). No new dependency.

## Commands

```
Ingest / re-ingest:  docker compose exec -T api python -c "from app.rag import ingest_sops; ingest_sops()"
RAG recall test:     docker compose exec -T api python scripts/test_rag.py
Offline checker:     docker compose run --rm --no-deps -T api python scripts/check_triage.py
```

## Project Structure (files this touches)

- `app/db.py` — additive `CREATE TABLE IF NOT EXISTS sop_versions (...)` inside `init_db()`.
- `app/rag.py` — `ingest_sops()` syncs chunks and records a version row in one transaction; `current_sop_version(conn)` returns the latest `corpus_hash`.
- `workers/triage_worker.py` — stamp `triage_data["sop_version"]` where triage data is persisted, not inside `triage_and_route` (keeps existing offline worker tests DB-free).
- `scripts/test_rag.py` — one added live check: insert a fake stale chunk row, run `ingest_sops()`, assert the fake row is gone and chunk count matches.
- `docs/handbook/Handbook_Part2A_Days1_to_14_PlainEnglish.md` — Day 8/9 ingest lesson gains an "Updating SOPs later" paragraph (stale delete + version row).
- `docs/handbook/Handbook_Part3_PlainEnglish_Playbook_Certs.md` — run steps mention re-ingest behavior.
- `README.md` — Run locally step 3 and Decisions bullet.

## Code Style

Same shape as today's `ingest_sops()`: plain psycopg cursor in one transaction, no ORM, no new helpers beyond `current_sop_version`:

```python
with conn.cursor() as cur:
    cur.execute(
        "DELETE FROM sop_chunks WHERE chunk_id <> ALL(%s)",
        ([chunk["chunk_id"] for chunk in chunks],),
    )
```

## Testing Strategy

- Offline checker unchanged (no DB dependency; CI-safe).
- `scripts/test_rag.py` (runs in the live container) verifies: Recall@3 still 10/10, stale chunk removed, count matches parsed chunks.
- Manual DB proof in Done Check: edit a section, re-ingest, confirm row count and new `sop_versions` row; then submit a ticket and see `sop_version` in `triage_result`.

## Boundaries

- **Always:** chunk sync and version insert in the same transaction with rollback on error; validate 384-dim embeddings as today; run checker + `test_rag.py` before commit.
- **Ask first:** additive schema change (`sop_versions` table) — this spec is that ask.
- **Never:** add dependencies; touch `hybrid_search` SQL/ranking; renumber the `chunk_id` scheme; call the LLM in tests; auto-ingest at API startup.

## Ponytail: deliberately skipped (with upgrade trigger)

- No per-chunk content hash to skip re-embedding unchanged chunks — 20 chunks embed in under a second. Upgrade when corpus > ~1000 chunks or embedding takes > 5 s.
- No CLI wrapper script — existing README one-liner stays the command.
- No stable structural chunk ids — positional `-S{n}` stays; citations are SOP-ID level only.
- No cached version lookup in the worker — one `SELECT` per ticket; cache if profiling shows it matters.

## Open Questions (answer before implementation)

1. `sop_version` in `triage_result`: 12-char prefix of the sha256 or full 64 chars? (recommend 12-char prefix; `sop_versions.corpus_hash` keeps the full value)
2. `sop_versions` row on every ingest, even when files are unchanged, or only when `corpus_hash` changes? (recommend every ingest — append-only history is the simplest and keeps `ingested_at` honest)
3. Default handbook update scope = Part 2A ingest lesson + Part 3 run steps (as listed)? (recommend yes)
