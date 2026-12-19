# Spec: SOP Re-Ingest & Version Stamp (`sop-reingest`)

Status: APPROVED — implemented 2026-12-16. Verified: `check_triage.py` 16/16, `test_rag.py` Recall@3 10/10 + re-ingest checks 3/3, live ticket persisted `sop_version=e365dd3fd24f`.

## Objective

Updating `docs/sops/*.md` today is partial: `ingest_sops()` upserts the chunks it finds by positional id (`SOP-101-S1`, `-S2`, ...) but never deletes chunks whose section or file is gone, and nothing records *which* SOP corpus a triage result was produced from. Automation cannot be plugged in safely either: the current function prints instead of returning, always re-embeds, and has no "is the index stale?" check.

**Users:** the operator editing SOP markdown files; an auditor reading `triage_result`; a future watcher / cron / CI job that triggers updates.

**Success criteria (all testable):**
1. Delete a `##` section from an SOP file and re-run ingest → that chunk is gone; `COUNT(*) FROM sop_chunks` equals the parsed chunk count.
2. Delete an SOP file entirely and re-run ingest → its chunks are gone.
3. Ingest skips work when nothing changed: if the hash of the parsed files equals the latest `sop_versions.corpus_hash`, no embedding, no writes, summary says `unchanged`. `--force` re-embeds and writes a new version row anyway (needed after an embedding-model change).
4. Every actual corpus change inserts exactly one `sop_versions` row: `corpus_hash` (sha256 over sorted `chunk_id:content` lines), `chunk_count`, `embedding_model`, `ingested_at`.
5. A triage result written after this change carries `sop_version` = first 12 chars of the current `corpus_hash` (null-safe if no version row exists).
6. **Automation seam — `scripts/reingest_sops.py` CLI:**
   - `python scripts/reingest_sops.py` → sync if changed (same as calling `ingest_sops()`), prints one JSON line summary, exit 0.
   - `python scripts/reingest_sops.py --check` → no writes. Compare hash of current files vs latest `sop_versions.corpus_hash`; exit 0 + `{"status":"fresh",...}` if equal, exit 1 + `{"status":"stale",...}` if drift or no version row, exit 2 on error.
   - `python scripts/reingest_sops.py --force` → re-embed and write a new version row even when unchanged.
   - Concurrent runs are safe: the ingest transaction takes `pg_advisory_xact_lock` so a watcher + manual run cannot interleave.
   - JSON summary fields: `status` (`ingested|unchanged|fresh|stale`), `corpus_hash`, `previous_hash`, `chunk_count`, `embedded` (bool).
7. `scripts/test_rag.py` stays Recall@3 10/10 and adds live checks: stale chunk removed by ingest; unchanged re-run reports `unchanged`; `--check` exit 0 when fresh and exit 1 when a version row has a different hash.
8. `scripts/check_triage.py` stays 15/15 and offline (CI has no Postgres): offline checks cover `compute_corpus_hash` determinism and the worker's `sop_version` stamping via the existing mock pattern.
9. Handbook and README document the update command, the CLI flags, and the future-trigger contract.

## Tech Stack

Unchanged: Python 3.12, Postgres 16 + pgvector, fastembed `BAAI/bge-small-en-v1.5` (384 dims). No new dependency.

## Commands

```
Sync / re-ingest:    docker compose exec -T api python scripts/reingest_sops.py
Freshness check:     docker compose exec -T api python scripts/reingest_sops.py --check   # exit 0 fresh, 1 stale, 2 error
Force re-embed:      docker compose exec -T api python scripts/reingest_sops.py --force
Library call:        docker compose exec -T api python -c "from app.rag import ingest_sops; print(ingest_sops())"
RAG recall test:     docker compose exec -T api python scripts/test_rag.py
Offline checker:     docker compose run --rm --no-deps -T api python scripts/check_triage.py
```

## Project Structure (files this touches)

- `app/db.py` — additive `CREATE TABLE IF NOT EXISTS sop_versions (id BIGSERIAL PRIMARY KEY, corpus_hash TEXT NOT NULL, chunk_count INT NOT NULL, embedding_model TEXT NOT NULL, ingested_at TIMESTAMPTZ NOT NULL DEFAULT now())` inside `init_db()`.
- `app/rag.py`
  - `compute_corpus_hash(chunks) -> str` — pure function (sha256 over sorted `chunk_id:content`), used before any embedding so `--check` and skip-if-unchanged cost nothing.
  - `ingest_sops(*, force: bool = False) -> dict` — parse → hash → if hash equals latest and not force: return `unchanged` summary; else embed, upsert, delete stale chunk ids, insert version row (all in one transaction under `pg_advisory_xact_lock`); returns the summary dict instead of printing only.
  - `current_sop_version(conn) -> str | None` — latest `corpus_hash` prefix (12 chars) for stamping.
- `scripts/reingest_sops.py` — thin CLI wrapping `ingest_sops` / `--check`; argparse, JSON line to stdout, exit codes 0/1/2. The automation contract: a future watcher, cron container, or CI job only needs to call this script and inspect exit code + JSON.
- `workers/triage_worker.py` — stamp `triage_data["sop_version"]` where triage data is persisted, not inside `triage_and_route` (keeps existing offline worker tests DB-free).
- `scripts/test_rag.py` — live checks listed in criterion 7.
- `README.md` — Run locally step 3, Decisions bullet, and a note about the CI workflow (`.github/workflows/sop-reingest.yml` runs the ingest plus `--check` against a fresh ephemeral Postgres; persistent/deployed sync is not built).

## Automation contract (accommodation only — no scheduler built)

This spec builds the *plug point*; CI validation is provided by `.github/workflows/sop-reingest.yml` (fresh ephemeral Postgres), but no scheduler or persistent deploy sync is built. Future triggers use the same script:

| Trigger (future) | How it plugs in |
|---|---|
| File watcher / worker container | On `docs/sops/**` change (or poll every N s), call `python scripts/reingest_sops.py`; log the JSON line |
| Cron / systemd timer | Same command per schedule; `--check` exit 1 can drive an alert instead of ingesting |
| CI / deploy step | Reviewed `docs/sops/**` merge → `.github/workflows/sop-reingest.yml` starts a fresh ephemeral Postgres (via `.env.ci`), initializes the database schema via `app.db.init_db`, runs `scripts/reingest_sops.py`, then requires `scripts/reingest_sops.py --check` to report `fresh`; persistent deploy sync is not built |
| Health probe | `--check` exit code is a ready-made freshness signal for a future Prometheus exporter |

Why the seam is safe for automation: idempotent (unchanged files → no embed, no writes), advisory-locked (no interleaving), non-zero exit on error, machine-readable JSON summary, version row gives a timestamp of every real change.

## Deployment shapes (not built)

| Shape | How it plugs in |
|---|---|
| Watcher sidecar | Compose service using the same image, `env_file: .env`, `docs/sops` mounted, command polls `--check` and runs sync only on exit 1 |
| Cron / systemd timer / Kubernetes CronJob | Run `scripts/reingest_sops.py` per schedule; `--check` can be used in alert-only mode |
| CI / deploy step | Persistent/deployed sync (deploy job against the deployed DB) is not built; only the ephemeral CI validation workflow above exists |
| Queue-based ingest worker | Calls `ingest_sops(force=False)` directly; advisory lock keeps it safe beside manual runs |

Gotchas: a file watcher only sees edits inside its own container (bind mount in dev, redeploy in prod); there is no staleness metric yet (`--check` exit code is the raw signal); forgetting to sync leaves old SOP text in the DB until `--check` or a sync runs.

## Code Style

Same shape as today's `ingest_sops()`: plain psycopg cursor in one transaction, no ORM:

```python
with conn.cursor() as cur:
    cur.execute("SELECT pg_advisory_xact_lock(%s)", (_INGEST_LOCK_KEY,))
    cur.execute(
        "DELETE FROM sop_chunks WHERE chunk_id <> ALL(%s)",
        ([chunk["chunk_id"] for chunk in chunks],),
    )
```

## Testing Strategy

- Offline checker (CI-safe, no DB): `compute_corpus_hash` stability (same chunks different order → same hash; changed text → different hash), worker stamps `sop_version` (mocked).
- `scripts/test_rag.py` (live container): Recall@3 10/10; fake stale chunk row inserted → ingest removes it; second run reports `unchanged` and adds no version row; `--check` returns 0 when fresh, 1 when a fake version row with a different hash is the latest.
- Manual Done Check: edit a section → run script → JSON says `ingested`; `--check` → exit 0; submit ticket → `triage_result.sop_version` matches the latest hash prefix.

## Boundaries

- **Always:** chunk sync + delete + version insert in one transaction with rollback on error; validate 384-dim embeddings as today; run checker + `test_rag.py` before commit.
- **Ask first:** additive schema change (`sop_versions` table) — this spec is that ask.
- **Never:** add dependencies; build an actual watcher/cron now; touch `hybrid_search` SQL/ranking; renumber the `chunk_id` scheme; call the LLM in tests; auto-ingest at API startup.

## Ponytail: deliberately skipped (with upgrade trigger)

- No per-chunk content hash — the corpus hash is computed from parsed chunks before embedding, so unchanged runs already skip work entirely; per-chunk partial embedding only helps when one file changes in a large corpus (upgrade: > ~1000 chunks or embedding > 5 s).
- No background thread/loop/watch mode inside the script — the watcher is a deployment concern; the script is the contract.
- No stable structural chunk ids — positional `-S{n}` stays; citations are SOP-ID level only.
- No cached version lookup in the worker — one `SELECT` per ticket; cache if profiling shows it matters.

## Resolved defaults (assumed unless corrected)

1. `triage_result.sop_version` = 12-char prefix; full hash in `sop_versions`.
2. Version row only when the corpus hash changes or `--force` (changed from earlier append-per-run draft because skip-if-unchanged is now the default).
3. Handbook scope = Part 2A ingest lesson + Part 3 run steps.

## Amendment (Day 7, 2026-12-20)

The automation-contract and deployment-shapes rows above were updated for the Day 7 CI workflow: `.github/workflows/sop-reingest.yml` (push paths `docs/sops/**`, plus `workflow_dispatch`) copies `.env.ci` to `.env`, starts a fresh ephemeral Postgres, builds the api image, initializes the database schema via `app.db.init_db`, runs `python scripts/reingest_sops.py`, then requires `python scripts/reingest_sops.py --check` to report `fresh`, and cleans up with `docker compose down -v` (`if: always()`). No persistent/deployed DB sync, watcher, cron, or deploy trigger was added; the manual command remains the local plug point.
