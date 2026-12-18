# Hardening Sprint R3 — Post-Interview Production Gaps

## Status
**Complete.** All 7 production gaps addressed and verified (commit `6b50838`, tag `r3-hardening`). 21/21 offline groups pass; Playwright E2E passes; no secret leaks.

## Goal
Close the highest-value production gaps identified by the second mock interview without pretending the prototype is compliance-certified: held-out real-ticket evaluation with multi-trial stats, queue claim/locking + SLA, OIDC/SSO/MFA/e-signature integration points, WORM/signed audit export, Alertmanager paging, pilot start criteria, and paid-fallback data boundary documentation.

## Non-Goals (documented honestly, not faked)
- Full GxP/21 CFR Part 11 validation package
- Real buyer ticket data / pilot execution
- Multi-tenant hosting
- Third-party SAST/DAST/pentest procurement
- Automatic SOP re-ingest scheduling

## Findings Being Addressed (from Interview Report)

1. **Eval is a single synthetic run** → Build held-out real-ticket eval set (50–100 tickets), run 10–20 trials with Wilson 95% CIs excluding gate thresholds, publish replication package.
2. **Queue has no claim/locking/SLA** → Add `app/queue.py` with claim/lock/assignment + SLA clock; prevent 409 race; add escalation.
3. **Auth is static bearer tokens** → Add OIDC/SSO/MFA integration points in `app/auth.py`; keep token auth as dev-only fallback.
4. **Audit export has no WORM/crypto** → Add `app/audit_export.py` with signed export + retention policy.
5. **Alerts have no paging** → Add Alertmanager route + receiver config (placeholder) in `prometheus_alerts.yml` + compose.
6. **Pilot criteria undefined** → Update `docs/PILOT.md` with concrete start criteria once held-out eval exists.
7. **Paid-fallback data boundary undocumented** → Extend `docs/THREAT_MODEL.md` with paid-fallback data flow + masking verification table.

## Dependency Graph

```
Held-out eval set (Task 1)
    │
    ├── Queue claim/locking (Task 2)  ──→ needs eval to validate routing under contention
    │
    ├── OIDC/SSO/MFA integration (Task 3)  ──→ independent, but needs pilot criteria (Task 6)
    │
    ├── WORM audit export (Task 4)  ──→ independent
    │
    ├── Alertmanager paging (Task 5)  ──→ independent
    │
    ├── Pilot start criteria (Task 6)  ──→ depends on Task 1 (held-out eval)
    │
    └── Threat model paid-fallback update (Task 7)  ──→ depends on paid fallback impl (R2 Task 5 done)
```

## Ordered Tasks

### Phase 1 — Evaluation Foundation (enables pilot)
- **Task 1 (L):** Create `evals/heldout_cases.json` (50–100 real/redacted tickets with expected routes/SOPs). Add `scripts/generate_heldout.py` to sample from production-like data (or seed from golden cases + variations). Add `evals/run_evals.py --cases heldout_cases.json --trials 10` support. Add offline check for held-out set existence and trial count.
  - **Acceptance:** `docker compose exec -T api python evals/run_evals.py --cases evals/heldout_cases.json --trials 5` runs and produces Wilson CIs; historical reports never overwritten.

### Phase 2 — Operational Queue Hardening
- **Task 2 (M):** Create `app/queue.py` with `claim_ticket(ticket_id, approver_name)`, `release_claim(ticket_id, approver_name)`, `get_claim(ticket_id)`, SLA clock (wall-clock + business-hours config), escalation hooks. Update `GET /v1/tickets` to show `claimed_by`, `claimed_at`, `sla_deadline`, `sla_status`. Update console queue to show claim status, claim button, SLA countdown. Add offline checks for claim/lock semantics (race → 409, release on timeout).
  - **Acceptance:** Two concurrent approvers → one claims, other sees claimed; claim auto-releases after configurable TTL; SLA deadline shown in console.

### Phase 3 — Auth Integration Points
- **Task 3 (M):** Extend `app/auth.py` with `resolve_oidc_claims(token)` stub, `require_mfa` dependency, `e_signature_verifier` interface. Keep `APPROVER_TOKENS` as dev fallback (`ENV=dev` only). Add config: `OIDC_ISSUER`, `OIDC_AUDIENCE`, `MFA_REQUIRED_ROLES`, `E_SIGNATURE_PROVIDER`. Update `require_approver` to prefer OIDC subject claim, fall back to token. Add offline checks for dev/prod mode separation.
  - **Acceptance:** `ENV=prod` with OIDC config rejects static tokens; `ENV=dev` accepts tokens; offline checks pass.

### Phase 4 — Audit Export Hardening
- **Task 4 (M):** Create `app/audit_export.py` with `sign_audit_bundle(ticket_id, private_key_pem)` → signed JSON + detached signature; `verify_audit_bundle(bundle, public_key_pem)`; retention policy config (`AUDIT_RETENTION_DAYS`, `AUDIT_WORM_ENDPOINT`). Add `GET /v1/tickets/{id}/audit-export` endpoint returning signed bundle. Update console "Download audit JSON" to fetch signed bundle. Add offline checks for signature verify + retention config.
  - **Acceptance:** Exported bundle verifies with public key; retention config documented; console downloads signed bundle.

### Phase 5 — Alertmanager Paging
- **Task 5 (S):** Extend `prometheus_alerts.yml` with `alertmanager` route + `receivers` (placeholder webhook/email). Update `docker-compose.yml` with `alertmanager` service + config mount. Add `alertmanager.yml` with `route: {receiver: 'ops-placeholder'}` and `receivers: [{name: 'ops-placeholder', webhook_configs: [{url: 'http://host.docker.internal:9093/alert'}]}]`. Add offline check that Prometheus loads rules + Alertmanager starts.
  - **Acceptance:** `docker compose up -d alertmanager` starts; Prometheus shows alertmanager target; rules fire to placeholder receiver.

### Phase 6 — Pilot Start Criteria
- **Task 6 (S):** Update `docs/PILOT.md` Section 7 with concrete gate: "Pilot starts when held-out eval (Task 1) shows Wilson 95% CI lower bound ≥ gate threshold on all 4 gates for 10 trials, AND queue claim/locking (Task 2) passes offline checks, AND auth dev/prod mode (Task 3) passes, AND signed audit export (Task 4) verifies." Add checklist table.
  - **Acceptance:** `docs/PILOT.md` Section 7 has measurable, checklist-style gate; no pilot metrics claimed.

### Phase 7 — Threat Model Paid-Fallback Update
- **Task 7 (S):** Extend `docs/THREAT_MODEL.md` Section 4 with paid-fallback row: data leaving perimeter (masked ticket description, SOP snippets, duplicate/SLA counts, `pii_masked` counts), provider boundary (OpenAI-compatible API, TLS, data retention per provider terms), masking assurance (current masker coverage + edge cases, structured identifier field future work), operator checklist before enable (review provider DPA, confirm masking test harness passes, log data flow). Add data-flow diagram (Mermaid).
  - **Acceptance:** `docs/THREAT_MODEL.md` has paid-fallback threat row + data-flow diagram + operator enable checklist.

## Checkpoints

- **CP1 (Task 1):** Held-out eval runs 5 trials, produces Wilson CIs; offline check passes.
- **CP2 (Tasks 2–3):** Queue claim/lock race test passes; auth dev/prod mode check passes; offline checks all pass.
- **CP3 (Tasks 4–5):** Signed audit export verifies; Alertmanager starts and receives test alert; offline checks all pass.
- **CP4 (Tasks 6–7):** `docs/PILOT.md` gate checklist complete; `docs/THREAT_MODEL.md` paid-fallback section complete; full offline check (20→27 groups) passes.
- **Final gate:** `docker compose run --rm --no-deps -T api python scripts/check_triage.py` → all groups pass; commit; tag `r3-hardening`.

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|------------|
| Held-out eval requires real ticket data (privacy) | High | Use redacted/synthetic-but-realistic seed; document data source in `evals/HELDOUT_SOURCE.md` |
| OIDC integration without real IdP untestable | Medium | Provide mock IdP in `scripts/mock_oidc.py` for dev/test; prod requires real IdP |
| WORM export needs external sink (S3/GCS) | Medium | Implement local file + hash chain as dev WORM; document external sink interface |
| Alertmanager config complexity | Low | Start with placeholder webhook; iterate when real on-call exists |
| Scope creep on pilot criteria | Medium | Keep gate checklist minimal; defer nice-to-haves to R4 |

## Open Questions

1. **Held-out data source:** Use redacted production tickets (if available), synthetic variations of golden cases, or a mix? Need human decision.
2. **OIDC mock provider:** `httpx` test server vs `pytest-oidc` vs custom? Prefer zero-dep custom mock.
3. **WORM local implementation:** Hash-chain JSON lines file vs SQLite with immutable pragma? Hash-chain is simpler.
4. **SLA clock:** Wall-clock only or business-hours (configurable TZ, holidays)? Start with wall-clock + config hook.
5. **Alertmanager receiver:** Webhook to local HTTP endpoint for dev; document production expects PagerDuty/Slack/email.
