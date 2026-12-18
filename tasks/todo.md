# Hardening Sprint R4 — Todo

- [x] **Task 1 (M):** Mock OIDC server (`scripts/mock_oidc.py`) + CI test
- [x] **Task 2 (S):** Offline check for mock OIDC server
- [x] **Task 3 (M):** Require real HMAC key in prod (`app/audit_export.py`, `.env.example`, key generator)
- [x] **Task 4 (S):** Offline check for HMAC verification
- [x] **Task 5 (M):** Mock LLM mode for masking verification (`scripts/measure_triage.py --mock`)
- [x] **Task 6 (S):** Offline check for masking edge cases
- [x] **Task 7 (M):** Claim TTL integration test (`scripts/test_claim_ttl.py`) + Playwright claim/release test
- [x] **CP1 verify:** Mock OIDC server works, offline check passes
- [x] **CP2 verify:** Audit export HMAC verify check passes
- [x] **CP3 verify:** Masking edge cases verified offline
- [x] **CP4 verify:** Claim TTL integration test + Playwright claim/release test pass
- [x] **Final gate:** Offline checks 25/25 pass; Playwright E2E passes; no secret leaks
- [x] **Commit:** atomic commit; tag `r4-hardening`; push