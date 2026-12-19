# Spec: SOP Auto-Reingest Workflow & Day 7 Polish (`sop-auto-reingest`)

Status: **APPROVED — implemented 2026-12-20**.

## Phase 0 scope note

This Day 7 change is scoped as one capability: make CI exercise reviewed SOP changes through the existing `scripts/reingest_sops.py` contract, and make the repo tell the truth about it. The `measure_triage.py --mock` cleanup is included as small behavior-preserving polish; if you consider that a separate capability, split it out before approval.

## Objective

`docs/sops/*.md` is the controlled policy corpus, and `scripts/reingest_sops.py` already syncs it idempotently and reports freshness. A dedicated `.github/workflows/sop-reingest.yml` (the duplicate `sop-reingest` job was removed from `.github/workflows/ci.yml`) starts a fresh ephemeral Postgres, builds the `api` image, initializes the database schema via `app.db.init_db`, runs the ingest, and requires `--check` to report `fresh`. `README.md`, `docs/ENGINEERING_NOTES.md`, `docs/PILOT.md`, `SPEC-sop-reingest.md`, and `docs/PRD.md` were reconciled to match that behavior.

**Users:** the maintainer editing `docs/sops` and reviewing CI; the operator reading docs for how to update a running stack; the auditor/reviewer expecting docs to match implemented behavior.

**Success criteria (all testable):**

1. `.github/workflows/sop-reingest.yml` is the single SOP re-ingest workflow:
   - valid YAML; triggers on `push` to `docs/sops/**` on `main`/`master` and on `workflow_dispatch`; `permissions: contents: read`;
   - copies tracked dummy `.env.ci` to `.env` (no secrets), starts a fresh `db`, waits for `pg_isready`, builds/runs the `api` image for one-off script execution, runs `scripts/reingest_sops.py` (ingest), then runs `scripts/reingest_sops.py --check` and requires exit 0 (`fresh`);
   - performs cleanup with `docker compose down -v` under `if: always()`;
   - does **not** call `docker compose exec -T api ...` before `api` exists.
2. Remove the duplicated `sop-reingest` job from `.github/workflows/ci.yml` so there is one definition; existing `offline-checks`, `mock-eval`, and `playwright-e2e` jobs stay intact.
3. `scripts/check_triage.py` adds Group 33 (offline) covering:
   - both workflows parse as YAML, the dedicated workflow has the required triggers/permissions/commands/cleanup, and `ci.yml` no longer defines a second `sop-reingest` job;
   - the mock-measurement path uses the same deterministic `LLM_MOCK_MODE` decision logic as the worker/API path (first retrieved SOP citation, not hardcoded SOP IDs), with no duplicate definitions left in `scripts/measure_triage.py`;
   - key stale documentation contradictions are absent (for example, README describes the CI workflow, and `SPEC-sop-reingest.md` points to it).
4. `scripts/measure_triage.py --mock` is simplified without changing the live path or CI contract: it sets/uses `LLM_MOCK_MODE=1` and the normal `measure_case` flow with zero inter-case delay, removes duplicate `MOCK_MODE`/`parse_attempt_log`/`percentile`/`require_provider_key` definitions, and still prints no `harness_error` rows and routes `injection-baseline` to `PENDING_APPROVAL` with `prompt_injection`.
5. Documentation is reconciled with actual behavior:
   - `README.md` **SOP updates** and **Deliberately not implemented yet**: CI runs re-ingest validation on a fresh ephemeral Postgres when `docs/sops/**` changes; no persistent/deployed DB sync, watcher, or cron schedule exists; local/deployed sync remains the manual command.
   - `docs/ENGINEERING_NOTES.md` SOP section and decision bullet: describe the workflow's actual ephemeral scope and keep persistent deployment triggers as future work.
   - `docs/PILOT.md` non-goals and roadmap: distinguish CI validation from automated sync to a persistent deployment (still not included).
   - `docs/THREAT_MODEL.md`: review note updated for the workflow (dummy `.env.ci`, ephemeral DB, read-only permissions, no production DB secrets).
   - `SPEC-sop-reingest.md`: amendment note + automation-contract and deployment-shape rows updated to describe the CI workflow.
   - `docs/PRD.md`: queue claim/release wording updated to match the implemented Redis claim/release TTL behavior.
   - `tasks/plan.md` and `tasks/todo.md`: replaced with the approved Day 7 plan and tasks after spec approval.
6. Verification:
   - Local fresh-stack smoke using an isolated compose project with `.env.ci`: the workflow's steps ingest 20 chunks, `--check` returns `fresh` with exit 0, `measure_triage.py --mock` emits the blocked `injection-baseline` row, and cleanup removes the stack.
   - Both required offline runs pass: `docker compose exec -T api python scripts/check_triage.py` and `docker compose run --rm --no-deps -T api python scripts/check_triage.py` — expected **33/33 groups**.
   - `git diff` contains no `.env` or real secrets; historical eval reports and logs remain untouched.

## Tech Stack

Unchanged: GitHub Actions, Python 3.12, Docker Compose, PostgreSQL 16 + pgvector, fastembed `BAAI/bge-small-en-v1.5`, PyYAML via existing dependencies (already used in `ci.yml` validation). No new dependency or runtime feature.

## Commands

```bash
# workflow commands, run locally in an isolated compose project with .env.ci copied to .env
docker compose up -d db
docker compose exec -T db pg_isready -U postgres -d triage
docker compose build api
docker compose run --rm --no-deps api python -c "from app.db import init_db; init_db()"
docker compose run --rm --no-deps api python scripts/reingest_sops.py
docker compose run --rm --no-deps api python scripts/reingest_sops.py --check
docker compose down -v

# existing gates
docker compose exec -T api python scripts/check_triage.py
docker compose run --rm --no-deps -T api python scripts/check_triage.py
docker compose exec -T api python scripts/measure_triage.py --mock
docker compose exec -T api python scripts/test_rag.py
```

## Project Structure

- `.github/workflows/sop-reingest.yml` — fixed single workflow.
- `.github/workflows/ci.yml` — remove duplicate `sop-reingest` job only.
- `scripts/check_triage.py` — Group 33 checks (imports `yaml` for workflow validation).
- `scripts/measure_triage.py` — remove duplicate definitions and route `--mock` through deterministic mock mode.
- `README.md`, `docs/ENGINEERING_NOTES.md`, `docs/PILOT.md`, `docs/THREAT_MODEL.md`, `docs/PRD.md`, `SPEC-sop-reingest.md` — targeted stale-statement reconciliation.
- `tasks/plan.md`, `tasks/todo.md` — Day 7 plan/tasks after approval (replace stale R4 files).

## Code Style

Workflow YAML follows the existing `ci.yml` shape: minimal permissions, quoted versions, explicit shell loops for readiness, and cleanup under `if: always()`.

```yaml
- name: Prepare CI environment
  run: cp .env.ci .env

- name: Start DB
  run: docker compose up -d db

- name: Wait for DB
  run: |
    for i in {1..30}; do
      if docker compose exec -T db pg_isready -U postgres -d triage; then
        echo "DB ready"
        exit 0
      fi
      sleep 2
    done
    echo "DB failed to start"
    exit 1

- name: Re-ingest SOPs
  run: docker compose run --rm --no-deps api python scripts/reingest_sops.py

- name: Verify SOP freshness
  run: docker compose run --rm --no-deps api python scripts/reingest_sops.py --check

- name: Shutdown
  if: always()
  run: docker compose down -v
```

(`docker compose build api` is run before the one-off `run` steps; implementation may fold `--build` into the first run if clearer.)

## Testing Strategy

- **Red → green TDD for workflow config:** add Group 33 static assertions first against the current broken workflow (expect failure), then fix the workflow and remove the duplicate job.
- **Offline behavior checks:** Group 33 asserts workflow structure and `measure_triage --mock` uses evidence-derived citations; existing Group 26 (CLI mock measure) and Group 32 (mock mode/CI wiring) must remain green.
- **Docs:** covered by targeted consistency assertions and manual diff review; no behavior tests beyond stale-phrase checks.
- **Fresh-stack smoke:** run the workflow steps against an isolated compose project using `.env.ci` after static checks pass.
- **Final gate:** both required `check_triage.py` commands pass 33/33; no `.env`/secret leakage.

## Boundaries

- **Always:** keep `.env.ci` dummy-only; use read-only workflow permissions; clean up compose stacks with `if: always()`; run both `check_triage.py` commands before commit; preserve earlier eval reports/logs; update the relevant spec/docs when behavior changes.
- **Ask first:** changing the workflow to target an external/deployed database or adding secrets; adding any dependency; splitting the `measure_triage --mock` cleanup into its own capability.
- **Never:** commit `.env` or real keys; make the CI workflow connect to a production database; add watcher/cron/scheduler services; change the re-ingest hash/lock semantics, retrieval ranking, API contracts, or eval gate thresholds; rewrite historical evidence.

## Deliberately skipped (ponytail)

- No persistent deployed-DB auto-sync, watcher, cron, or deploy webhook — no deployed environment exists in this prototype; CI validates the existing script on an ephemeral database instead.
- No screenshot-path refactor in `scripts/test_console.cjs`, no CI image-build deduplication/caching, and no broad docs rewrite — none is required for the Day 7 contract; revisit if CI time or dirty screenshot diffs become a recurring cost.
- No pre-ingest stale-check failure assertion in the workflow — `scripts/test_rag.py` and Group 26 already cover `--check` exit codes 0/1/2.

## Assumptions (subject to correction)

1. "Auto-reingest" in CI means **validating ingest on a fresh ephemeral Postgres** from `.env.ci` when `docs/sops/**` changes; it does not push into a deployed database.
2. Keep the dedicated `.github/workflows/sop-reingest.yml`; remove the duplicated `sop-reingest` job from `ci.yml` instead of maintaining two workflows.
3. `tasks/plan.md` and `tasks/todo.md` are stale R4 artifacts and should be replaced with Day 7 planning artifacts after spec approval.
4. The GitHub Actions job only needs the `db` service plus one-off `api` containers; it does not need a running API server, worker, Redis, Prometheus, or Alertmanager.

## Open Questions

1. Approve the ephemeral-CI validation scope for `sop-reingest.yml`, or do you want the workflow to require a remote/deployed DB target via secrets? (Default assumed: ephemeral validation.)
2. Approve keeping `.github/workflows/sop-reingest.yml` and deleting the duplicate `ci.yml` job, or prefer keeping the job only inside `ci.yml`? (Default assumed: dedicated workflow.)
3. Should the `measure_triage.py --mock` cleanup stay in Day 7, or be deferred? (Default assumed: include as small polish.)
