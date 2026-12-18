# Hardening Sprint R4 — Interview Gap Fixes (Third Mock)

## Status
Planning phase. R3 complete (commit `3347f0a`, tag `r3-hardening`). Third mock interview done; report identifies 4 critical gaps: OIDC/MFA testability, audit export tamper-evidence, paid fallback masking verification, claim TTL integration tests.

## Goal
Close the critical gaps from the third mock interview: make OIDC/MFA testable with mock IdP, enforce real HMAC signatures in audit export, add offline masking verification tests, add claim TTL integration test. Keep prototype honest — no fake production features.

## Non-Goals
- Real OIDC/SSO + MFA integration (requires real IdP)
- Real pilot execution
- Multi-tenant hosting
- SAST/DAST/pentest

## Findings Being Addressed

1. **OIDC/MFA stubs lack test harness** → Add `scripts/mock_oidc.py` (httpx test server with JWKS), CI test flipping `ENV=prod` with mocked JWKS, offline check validating token resolution.
2. **Audit export tamper-evidence is dev-only placeholder** → Require `AUDIT_SIGNING_KEY` in non-dev, add offline check for HMAC verification, update `.env.example` with key generation helper.
3. **Paid fallback masking untested offline** → Add mock LLM mode to `scripts/measure_triage.py` that echoes masked input, assertions on `pii_masked` counts per edge case (prose names, alt IDs, non-Latin), offline check validating masking behavior.
4. **Claim TTL auto-release untested** → Add integration test with real Redis verifying 3600s expiration, Playwright test covering claim/release UI flow.

## Dependency Graph

```
Mock OIDC server (Task 1)
    │
    ├── OIDC CI test (Task 2)  ──→ needs mock server
    │
    ├── Real HMAC in audit export (Task 3)  ──→ independent
    │
    ├── Offline masking verification (Task 4)  ──→ independent
    │
    └── Claim TTL integration test (Task 5)  ──→ needs real Redis
```

## Ordered Tasks

### Phase 1 — Test Infrastructure
- **Task 1 (M):** Create `scripts/mock_oidc.py` — httpx test server with `/oauth2/token`, `/oauth2/certs` (JWKS), `/userinfo` endpoints. Supports `create_mock_oidc_token()` compatibility. Adds `scripts/test_oidc_integration.py` for CI.
- **Task 2 (S):** Add offline check `check_oidc_mock_server_works` validating mock server starts, issues tokens, JWKS validates.

### Phase 2 — Audit Export Hardening
- **Task 3 (M):** Require `AUDIT_SIGNING_KEY` when `ENV=prod`; dev uses placeholder. Update `app/audit_export.py` to raise if missing in prod. Add `.env.example` entry + `scripts/generate_signing_key.py`.
- **Task 4 (S):** Add offline check `check_audit_export_hmac_verify` validating signature verification with real key, chain integrity.

### Phase 3 — Masking Verification
- **Task 5 (M):** Add `--mock` mode to `scripts/measure_triage.py` using local `app/pii.py` masker (no LLM calls). Assert `pii_masked` counts for each heldout edge case (prose name, alt ID, non-Latin).
- **Task 6 (S):** Add offline check `check_pii_masking_edge_cases` running mock mode on heldout edge cases and asserting expected mask counts.

### Phase 4 — Integration Tests
- **Task 7 (M):** Add `scripts/test_claim_ttl.py` integration test with real Redis: claim ticket, wait 3600s (mocked via time travel or short TTL), verify auto-release, concurrent race test.
- **Task 8 (S):** Playwright test covering claim → approve → release flow in console.

## Checkpoints

- **CP1 (Tasks 1–2):** Mock OIDC server starts, issues valid tokens, offline check passes.
- **CP2 (Tasks 3–4):** Audit export requires real key in prod, HMAC verify check passes.
- **CP3 (Tasks 5–6):** Masking verification runs offline, asserts expected counts for edge cases.
- **CP4 (Tasks 7–8):** Claim TTL integration test passes; Playwright claim/release test passes.
- **Final gate:** `docker compose run --rm --no-deps -T api python scripts/check_triage.py` → all groups pass; commit; tag `r4-hardening`.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| Mock OIDC server complexity | Medium | Use httpx `ASGITransport` with FastAPI app; zero external deps |
| Real Redis in CI | Low | Use `redis:7-alpine` service in GitHub Actions; local docker compose for dev |
| Masking edge cases incomplete | Medium | Document known gaps in THREAT_MODEL.md; don't claim full coverage |

## Open Questions
- Short TTL for CI (e.g., 1s) vs real 3600s? Use configurable TTL with 1s for CI.
- Mock LLM mode: reuse `app/pii.py` directly or subprocess? Direct import — faster, no subprocess.

---

**Files to create/modify:**
- `scripts/mock_oidc.py` (new)
- `scripts/test_oidc_integration.py` (new)
- `scripts/test_claim_ttl.py` (new)
- `scripts/generate_signing_key.py` (new)
- `app/audit_export.py` (modify)
- `scripts/measure_triage.py` (modify --mock mode)
- `scripts/check_triage.py` (add 4 new checks)
- `scripts/test_console.cjs` (add claim/release test)
- `.env.example` (add AUDIT_SIGNING_KEY)
- `docs/THREAT_MODEL.md` (update masking verification status)