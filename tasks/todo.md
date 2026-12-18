# Hardening Sprint R2 — Todo

- [x] **Task 1:** Deterministic scope allowlist + admin deny patterns; pass `service_name` to `decide_next_state`; tests/docs.
- [x] **Task 2:** Per-user `APPROVER_TOKENS` auth; remove shared approver key and `X-Actor-Id` auth; update local `.env`, `.env.example`, checks/docs.
- [x] **Task 3:** Mandatory `reviewed_evidence: true` approval attestation + audit; update console/API tester/curl/Playwright/docs.
- [x] **Task 4:** Eval runner `--trials`, Wilson 95% CIs, false auto-approve + stability metrics, offline tests.
- [x] **Task 5:** Worker heartbeat metric + Redis signal, Prometheus alert rules, `/health` worker status, optional paid LLM fallback; tests/docs.
- [x] **Task 6:** Queue list filters/sort/age/reason + console controls; offline/Playwright checks.
- [x] **Task 7:** Threat model doc + README/spec/notes/PILOT/console docs sync; eval framing truth pass.
- [x] **CP1 verify:** offline checks; local `.env` rotated to per-user tokens; restart API; secret grep.
- [x] **CP2 verify:** offline checks; Playwright with new auth/attestation/queue; live health/metrics/approval smoke.
- [ ] **Commit:** atomic commit(s); push if remote workflow expected.
- [ ] **Interview:** start second Orca mock interview worker using another free OpenRouter model; conduct and collect report.
