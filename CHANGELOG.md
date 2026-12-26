# Changelog

## 2026-12-27 — Free public demo tunnel (Option 2)
- Added `scripts/demo_public_up/down.sh`, `docker-compose.demo.yml`, `.env.demo.example`, and `scripts/tunnel_up.sh` for a synthetic mock-mode public demo behind Cloudflare Quick Tunnel.
- Added `docs/DEMO_TUNNEL.md`, tests, and demo-only Basic auth/rate-limit/mock profile; no real data or production claims.

## 2026-12-27 — Production hardening increment
- Added S3 Object Lock `Content-MD5` checksum header, offset pagination (`offset`/`next_offset`/`has_more`), optional Redis per-client rate limit (`RATE_LIMIT_PER_MINUTE`), structured JSON logging with request correlation fields, HTTP request latency histogram + `TriageApiP95LatencyHigh` alert, explicit DB/Redis timeouts, and Caddy zstd/gzip compression.
- Added tests for pagination, S3 checksum, rate limiting, timeouts, and observability; updated prod-sim/offline verification.
- Added hosted Render vs AWS infrastructure spec and 32-point production-readiness checklist audit under `docs/designs/`.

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
