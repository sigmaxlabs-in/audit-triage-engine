# Hardening Sprint Day 7 — Todo

- [x] **Task 1: Add offline Group 33 workflow contract checks**
  - **Description:** Add `check_day7_sop_reingest_workflow` to `scripts/check_triage.py`. It parses `.github/workflows/sop-reingest.yml` with YAML and asserts: correct triggers (`push` with `paths: ['docs/sops/**']`, `workflow_dispatch`), `permissions: contents: read`, steps for `cp .env.ci .env`, DB start/wait, one-off `api` run of `scripts/reingest_sops.py`, a following `--check` run, and `docker compose down -v` under `if: always()`; it also asserts `.github/workflows/ci.yml` no longer defines a `sop-reingest` job.
  - **Acceptance criteria:**
    - [x] The check fails before the workflow fix (red).
    - [x] The check passes after the workflow and `ci.yml` are corrected.
  - **Verification:**
    - [x] Run the offline checker and confirm Group 33 contains and passes this check.
  - **Dependencies:** None
  - **Files likely touched:**
    - `.github/workflows/sop-reingest.yml`
    - `.github/workflows/ci.yml`
    - `scripts/check_triage.py`
  - **Estimated scope:** M (3 files)

- [x] **Task 2: Fix `.github/workflows/sop-reingest.yml` and remove the duplicate job from `.github/workflows/ci.yml`**
  - **Description:** Rewrite the dedicated workflow to copy `.env.ci` to `.env`, start `db`, wait for Postgres readiness, build/run `api` for one-off `scripts/reingest_sops.py`, then run `scripts/reingest_sops.py --check`, and clean up with `docker compose down -v` under `if: always()`. Remove the duplicated `sop-reingest` job from `.github/workflows/ci.yml`.
  - **Acceptance criteria:**
    - [x] Workflow YAML parses.
    - [x] No `docker compose exec -T api ...` step exists before `api` is started.
    - [x] `.github/workflows/ci.yml` has no `sop-reingest` job.
  - **Verification:**
    - [x] Run the offline checker; Group 33 passes.
  - **Dependencies:** Task 1
  - **Files likely touched:**
    - `.github/workflows/sop-reingest.yml`
    - `.github/workflows/ci.yml`
  - **Estimated scope:** M (2 files)

- [x] **Task 3: Clean up `scripts/measure_triage.py --mock`**
  - **Description:** Remove the duplicate definitions of `MOCK_MODE`, `parse_attempt_log`, `percentile`, and `require_provider_key` from `scripts/measure_triage.py`. Make `--mock` use the existing deterministic `LLM_MOCK_MODE` path through `measure_case`, with zero inter-case delay. Keep the live path unchanged.
  - **Acceptance criteria:**
    - [x] Each helper is defined exactly once.
    - [x] `--mock` no longer uses `mock_run_triage` or `measure_case_mock`.
    - [x] Existing Group 26 checks still pass: no `harness_error` rows and `injection-baseline` routes to `PENDING_APPROVAL` with `prompt_injection`.
  - **Verification:**
    - [x] `python -m py_compile scripts/measure_triage.py` succeeds.
    - [x] Run the offline checks for Group 26 and the new mock-cleanup check.
  - **Dependencies:** None
  - **Files likely touched:**
    - `scripts/measure_triage.py`
    - `scripts/check_triage.py`
  - **Estimated scope:** M (2 files)

- [x] **Task 4: Update main docs (`README.md`, `docs/ENGINEERING_NOTES.md`, `docs/PILOT.md`)**
  - **Description:** Update these docs to describe the fixed workflow: CI runs re-ingest validation on a fresh ephemeral Postgres when `docs/sops/**` changes. Remove stale claims such as “Manual only”, “No watcher, cron job, or CI ingest step is implemented”, and similar SOP auto-re-ingest contradictions.
  - **Acceptance criteria:**
    - [x] The stale phrases are absent from these three files.
    - [x] Accurate ephemeral-CI wording is present.
  - **Verification:**
    - [x] Grep for the stale phrases; manual diff review of the updated sections.
  - **Dependencies:** Task 1
  - **Files likely touched:**
    - `README.md`
    - `docs/ENGINEERING_NOTES.md`
    - `docs/PILOT.md`
  - **Estimated scope:** M (3 files)

- [x] **Task 5: Update secondary docs/specs (`docs/THREAT_MODEL.md`, `docs/PRD.md`, `SPEC-sop-reingest.md`) and add doc contradiction checks**
  - **Description:** Update `docs/THREAT_MODEL.md` with the ephemeral CI workflow note; fix the stale “queue claim/locking is absent” wording in `docs/PRD.md`; add an amendment note to `SPEC-sop-reingest.md`; add an offline check that the key stale phrases are absent from the required docs.
  - **Acceptance criteria:**
    - [x] The stale phrases are absent from `docs/THREAT_MODEL.md`, `docs/PRD.md`, and `SPEC-sop-reingest.md`.
    - [x] Accurate workflow/traceability wording is present.
  - **Verification:**
    - [x] Run the new doc-contradiction check in the offline checker.
  - **Dependencies:** Task 1, Task 4
  - **Files likely touched:**
    - `docs/THREAT_MODEL.md`
    - `docs/PRD.md`
    - `SPEC-sop-reingest.md`
    - `scripts/check_triage.py`
  - **Estimated scope:** M (4 files)

- [x] **Task 6: Fresh-stack smoke + final gates**
  - **Description:** Run the workflow steps against an isolated compose project using `.env.ci`: copy to `.env`, start `db`, wait for readiness, run `scripts/reingest_sops.py`, run `--check`, run `scripts/measure_triage.py --mock`, then clean up. Then run both required `check_triage.py` commands and confirm 33/33. Confirm the diff contains no `.env` or real secrets.
  - **Acceptance criteria:**
    - [x] Re-ingest reports 20 chunks.
    - [x] `--check` exits 0 and reports `fresh`.
    - [x] `--mock` output has no `harness_error` and blocks `injection-baseline` with `PENDING_APPROVAL` and `prompt_injection`.
    - [x] Both required `check_triage.py` commands pass 33/33.
    - [x] `git diff` contains no `.env` or real secrets.
  - **Verification:**
    - [x] Execute the smoke commands in an isolated compose project.
    - [x] Run `docker compose exec -T api python scripts/check_triage.py` and `docker compose run --rm --no-deps -T api python scripts/check_triage.py`.
  - **Dependencies:** Tasks 1–5
  - **Files likely touched:** None (verification only)
  - **Estimated scope:** S (0 files)

## Checkpoints

- [x] **Checkpoint: Workflow contract** — Group 33 workflow checks pass; duplicate `sop-reingest` job removed from `ci.yml`.
- [x] **Checkpoint: SOP re-ingest workflow** — Dedicated workflow valid; ingest then `--check`; `ci.yml` clean.
- [x] **Checkpoint: Mock cleanup** — `--mock` uses the deterministic mock path; Group 26 and mock-cleanup checks pass.
- [x] **Checkpoint: Docs reconciled** — Stale phrases removed; accurate ephemeral-CI wording present.
- [x] **Checkpoint: Complete** — Fresh-stack smoke passes; both required `check_triage.py` runs pass 33/33; no `.env` or secret leakage in the diff.
