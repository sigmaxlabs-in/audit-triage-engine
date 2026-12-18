# Hardening Sprint R2 — Interview Follow-up Fixes

- **Status:** Implementation and verification complete; pending commit/push and second mock interview.
- **Baseline:** HEAD `7c3a7fb`, working tree clean before this sprint.
- **Goal:** Close the highest-value gaps from the first strict/lazy mock interview without pretending the local prototype is production- or compliance-certified: deterministic scope policy, verified per-user approver credentials + review attestation, multi-trial eval statistics, worker liveness alerting, paid fallback configuration, and actionable queue controls.
- **Non-goals (documented honestly, not faked):** real OIDC/SSO + MFA + e-signature, real buyer ticket data/pilot evidence, two-person approval policy, queue claim/locking, hosted staging with real ITSM, full SAST/DAST procurement package.

## Findings Being Addressed

1. **Shared approver key + asserted `X-Actor-Id`** → replace shared approver key with per-user approver tokens (`APPROVER_TOKENS`) whose token resolves to the audit identity; remove `X-Actor-Id` from approval auth; require explicit `reviewed_evidence: true` attestation on approve; audit the attestation. This is stronger credential attribution, but still not SSO/MFA/e-signature.
2. **Model-only out-of-scope classification** → add deterministic fail-closed service allowlist plus administrative-request deny patterns independent of the LLM; persist routing reasons; add offline tests.
3. **Single-run eval headline** → add `--trials N` to `evals/run_evals.py`, report per-gate Wilson 95% CIs, per-case stability, and false auto-approval count/rate; preserve default single-run report compatibility and historical reports.
4. **No worker liveness/SLA alerting; no paid fallback path** → publish a Redis heartbeat + Prometheus `worker_heartbeat_timestamp_seconds` / queue depth gauges, add Prometheus alert rules, expose worker status in `/health`, and support an optional paid OpenAI-compatible fallback provider after the free OpenRouter attempt.
5. **Flat queue; no review attestation UX** → add `reason` substring filter, `min_age_seconds`, and `sort=newest|oldest|severity` to `GET /v1/tickets`; include `routing_reason` and `age_seconds`; update console queue controls and approval checkbox; add `docs/THREAT_MODEL.md`.

## Ordered Tasks

### Phase 1 — Deterministic scope policy
- **Task 1 (S/M):** Add `app/scope.py` with canonical in-scope services, fail-closed handling for missing/unknown services, and explicit administrative out-of-scope patterns. Pass `service_name` into `decide_next_state`; worker and measurement callers pass it. Update existing offline fixtures and add scope tests. Update docs.

### Phase 2 — Verified per-user approver credential + attestation
- **Task 2 (M):** Replace `APPROVER_API_KEY` validation with `APPROVER_TOKENS` (`Name:token,...`); `get_current_principal` / `require_approver` returns verified actor name from token. Remove `X-Actor-Id` dependency. Update local `.env` without printing secrets, `.env.example`, offline checks.
- **Task 3 (M):** Require `reviewed_evidence: true` on approve (and optional `reviewed_citations`), audit attestation details; update console approval UI/API tester/curl/docs/Playwright; keep rejection reason requirement. Clearly document non-SSO/MFA/e-signature boundary.

### Phase 3 — Eval rigor
- **Task 4 (M):** Add `--trials`, Wilson 95% intervals, false auto-approval metric, per-case trial stability, and multi-trial table output to `evals/run_evals.py`; keep default output compatible with console parser; add offline tests for CI math, aggregation, and CLI validation. Do not overwrite historical reports.

### Phase 4 — Worker liveness, alerts, paid fallback
- **Task 5 (M):** Add worker Redis heartbeat + Prometheus gauges, Prometheus alert rules file + compose mount, `/health` worker status field, and offline tests. Add optional paid OpenAI-compatible fallback provider configuration in `app/agent.py` with tests and docs.

### Phase 5 — Queue controls + security evidence
- **Task 6 (M):** Extend `GET /v1/tickets` with `reason`, `min_age_seconds`, `sort`; return `routing_reason`, `age_seconds`; update console queue controls/display and offline/Playwright checks.
- **Task 7 (S):** Add `docs/THREAT_MODEL.md`; update README, SPEC-demo-console, ENGINEERING_NOTES, PILOT, docs/console/README, `.env.example`; refresh eval framing to say 20 synthetic cases, single run, not statistical proof.

## Checkpoints

- **CP1 (Tasks 1–3):** offline checks pass; per-user token auth and scope tests pass; local `.env` updated and API restarted; no secrets in tracked files.
- **CP2 (Tasks 4–7):** offline checks pass; console Playwright passes with new token/attestation/queue controls; live smoke for health, queue, approval, worker metrics/heartbeat; docs synced.
- **Final gate:** run `docker compose run --rm --no-deps -T api python scripts/check_triage.py`; run live checks; commit changes; then run second Orca mock interview with a different `openrouter/...:free` model and collect its report.

## Verification Commands

- `docker compose run --rm --no-deps -T api python scripts/check_triage.py`
- `docker compose up -d --build api prometheus` (reload env/rules)
- `node scripts/test_console.cjs` with fresh pending ticket IDs
- `curl -s http://localhost:8000/health` and worker `:9100/metrics` heartbeat check
- `python evals/run_evals.py --help` and offline eval stats checks
- `git grep` for old `APPROVER_API_KEY` / `X-Actor-Id` claims and leaked secrets
