# Changelog

## 2026-12-25 — Production-profile simulation and pilot-lite
- Added isolated `audit-prod-sim` stack: Caddy TLS, Keycloak OIDC realm template with MFA attribute mapper, WORM/anchor volumes, generated gitignored secrets, and `scripts/prod_sim_up/down/verify.sh`.
- Added alert-sink webhook receiver, Alertmanager wiring, DB backup/restore verification, and operations/data-handling runbooks.
- Added eval provenance/output options, concurrency flag, and `scripts/run_heldout_gate.sh`; added `docs/EVALUATION.md`.
- Added HMAC/timestamp/idempotent `POST /v1/intake/webhook`, bounded approval notification webhook queue with retry/DLQ, and manual execution handoff.
- Added manager/interviewer docs pack, PR template, CODEOWNERS, SECURITY/CONTRIBUTING, Dependabot config, and nightly prod-sim CI smoke.

## 2026-12-24 — Audit hardening
- Closed all 43 security-audit findings: production env/MFA/OIDC/JWKS/revocation, input bounds, Unicode normalization, Retry-After clamp, circuit-breaker poisoning, WORM metadata/anchor/verifier/snapshot, claim cleanup, Redis AOF, mcp_ro rotation, eval gate vacuity/read-key/order, offline checker isolation, and SOP injection precision.
- Recorded live golden eval `evals/run_report_11.md` (all gates PASS).
- Added gated `/console` Basic auth and local Keycloak sandbox realm.
