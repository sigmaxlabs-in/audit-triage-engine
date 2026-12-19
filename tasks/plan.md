# Implementation Plan: Day 7 SOP Auto-Reingest Workflow & Docs/Polish

## Overview

Day 7 makes the SOP re-ingest CI workflow actually runnable, removes the duplicate job from `ci.yml`, cleans up the `--mock` path in `scripts/measure_triage.py`, reconciles stale documentation/spec statements, and verifies the full gate. The approved spec is [`SPEC-sop-auto-reingest.md`](../SPEC-sop-auto-reingest.md).

## Architecture Decisions

- Keep `.github/workflows/sop-reingest.yml` as the single SOP re-ingest workflow; remove the duplicated `sop-reingest` job from `.github/workflows/ci.yml`.
- The workflow validates SOP changes on a fresh ephemeral Postgres using tracked `.env.ci`; it does not target a deployed database.
- `scripts/measure_triage.py --mock` reuses the existing deterministic `LLM_MOCK_MODE` path through `measure_case`, with zero inter-case delay.
- Documentation is reconciled in place; `tasks/plan.md` and `tasks/todo.md` are replaced with the Day 7 plan and task list.

## Task List

### Phase 1: Workflow contract checks

- [x] Task 1: Add offline Group 33 workflow contract checks

### Checkpoint: Workflow contract

- [x] Group 33 workflow checks pass; the duplicate `sop-reingest` job is removed from `.github/workflows/ci.yml`.

### Phase 2: SOP re-ingest workflow fix

- [x] Task 2: Fix `.github/workflows/sop-reingest.yml` and remove the duplicate job from `.github/workflows/ci.yml`

### Checkpoint: SOP re-ingest workflow

- [x] The dedicated workflow parses, has the correct triggers/permissions, copies `.env.ci` to `.env`, starts and waits for the DB, runs ingest then `--check`, and cleans up under `if: always()`.
- [x] `.github/workflows/ci.yml` no longer defines a `sop-reingest` job.

### Phase 3: Mock mode cleanup

- [x] Task 3: Clean up `scripts/measure_triage.py --mock`

### Checkpoint: Mock cleanup

- [x] `--mock` uses the deterministic `LLM_MOCK_MODE` path through `measure_case`, with zero inter-case delay.
- [x] Duplicate definitions of `MOCK_MODE`, `parse_attempt_log`, `percentile`, and `require_provider_key` are removed.
- [x] Existing Group 26 checks still pass: no `harness_error` rows and `injection-baseline` routes to `PENDING_APPROVAL` with `prompt_injection`.

### Phase 4: Docs reconciliation

- [x] Task 4: Update main docs (`README.md`, `docs/ENGINEERING_NOTES.md`, `docs/PILOT.md`)
- [x] Task 5: Update secondary docs/specs (`docs/THREAT_MODEL.md`, `docs/PRD.md`, `SPEC-sop-reingest.md`) and add doc contradiction checks

### Checkpoint: Docs reconciled

- [x] Stale claims such as “Manual only”, “No watcher, cron job, or CI ingest step is implemented”, and “queue claim/locking is absent” are gone.
- [x] Accurate wording about the ephemeral CI re-ingest validation is present.

### Phase 5: Verification

- [x] Task 6: Fresh-stack smoke + final gates

### Checkpoint: Complete

- [x] Fresh-stack smoke passes: ingest reports 20 chunks, `--check` is fresh, and `--mock` output has no `harness_error` and blocks `injection-baseline`.
- [x] Both required `check_triage.py` runs pass **33/33**.
- [x] `git diff` contains no `.env` or real secrets.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| Workflow fix breaks the CI YAML or steps | High | Add Group 33 static checks before changing the workflow; parse YAML and assert required steps. |
| `measure_triage.py --mock` cleanup changes output or routing | High | Keep Group 26 and add checks for no `harness_error` and blocked `injection-baseline`; verify with the fresh-stack smoke. |
| Docs rewrite introduces stale contradictions | Medium | Add grep/offline checks for removed stale phrases; review the diff. |
| Fresh-stack smoke is slow or environment-dependent | Low | Use the same `.env.ci` and isolated compose project; keep it as a verification task after code checks pass. |

## Open Questions

- None remaining after the approved spec and task-file decisions.
