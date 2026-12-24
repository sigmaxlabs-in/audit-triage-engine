# Production-profile simulation specification

Status: approved for implementation (2026-12-25).

## 1. Purpose and boundary
Provide a one-command local production-profile stack that emulates the deployed topology and controls for interviewers, testers, and managers, without claiming production certification or a live customer pilot.

In scope: TLS reverse proxy, production env guards, local Keycloak OIDC/MFA-claim flow, generated secrets, persistent Postgres/Redis, WORM + external anchor volumes, alert delivery, backups, runbooks, evaluation evidence, manager/interviewer documentation, and local pilot-lite intake/notification hooks.

Out of scope: public cloud hosting, Auth0/paid identities, real TOTP/WebAuthn enrollment (Keycloak uses an explicit user-attribute MFA claim mapper in the simulation), automatic downstream execution, two-person approval, retention/deletion automation, object-locked cloud buckets, 10M-scale benchmarking, and formal GxP validation.

## 2. Definitions
- `dev stack`: existing `docker compose up -d` using `.env` / `.env.ci`.
- `prod-sim stack`: isolated Compose project `audit-prod-sim`, files `docker-compose.yml`, `docker-compose.idp.yml`, `docker-compose.prod.yml`, env file `.env.prod.sim`, generated local secrets, host ports 18080/18443 (HTTP/HTTPS), 18000 API, 18081 Keycloak, 19090 Prometheus, 19093 Alertmanager.
- `production-profile smoke`: `scripts/verify_prod_sim.sh` assertions run against prod-sim stack.

## 3. Functional requirements — production stack
1. `scripts/prod_sim_up.sh` generates `.env.prod.sim` (mode 0600, gitignored) if absent with random `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `MCP_RO_PASSWORD`, `AUDIT_SIGNING_KEY` (>=32 chars), `CONSOLE_BASIC_AUTH`, Keycloak demo user passwords, and copies optional LLM keys from local `.env` without printing secrets. It generates `.prod-sim/keycloak-realm.json` from `deploy/keycloak/realm.prod.template.json` with generated passwords.
2. `docker-compose.prod.yml` overrides api/worker to use `.env.prod.sim`, `ENV=prod`, separate `audit_data` and `audit_anchor` volumes, and non-default host ports; adds Caddy with internal TLS (`deploy/caddy/Caddyfile`) proxying to API; exposes HTTP 18080 redirecting to HTTPS 18443; `/console` remains gated by `CONSOLE_BASIC_AUTH`; direct API/worker ports are bound to 127.0.0.1 only.
3. Keycloak prod-sim realm users: `submitter` (role submitter), `approver-mfa` (role approver, attribute `mfa_verified=true`), `approver-nomfa` (role approver, attribute `mfa_verified=false`). Protocol mapper maps `mfa_verified` attribute to boolean claim; validator enforces MFA in prod so `approver-nomfa` gets 403 on approver routes.
4. Static `SUBMITTER_API_KEY`/`APPROVER_TOKENS` values present in prod-sim env are rejected with 401 in `ENV=prod`.
5. `scripts/prod_sim_down.sh` stops the prod-sim project without deleting volumes unless `--volumes` is passed.
6. `scripts/oidc_token.sh <username> <password>` fetches a token inside the compose network via Keycloak and prints only the token.
7. `scripts/verify_prod_sim.sh` runs assertions: Caddy TLS CA trust + HTTP redirect; `/health` reachable through Caddy; `/console` 401/200 Basic gate; prod startup guard (bad env startup fails — checked by unit/readiness and/or smoke); static keys 401; OIDC submitter token can GET (redacted) ticket; OIDC approver-mfa token can GET full ticket; approver-nomfa gets 403; audit export succeeds and `verify_worm_log` with signing key + anchor passes; tampering/truncation test rejects.
8. `scripts/prod_sim_up.sh` waits for health and Keycloak realm readiness; fails non-zero with recent logs on failure.

## 4. Functional requirements — operations/data protection
1. `scripts/backup_db.sh [output_path]` dumps the prod-sim Postgres to `backups/prod-sim-<UTC>.sql`; `scripts/restore_db.sh <file> [--verify]` restores into scratch database `triage_restore`, verifies `tickets` and `audit_events` counts, then drops scratch DB unless `--keep`.
2. `deploy/alert_sink.py` is a tiny stdlib HTTP server (`POST /alert` appends JSON lines to `/data/alerts.jsonl`; `GET /health` returns 200). Compose adds `alert-sink` service; `alertmanager.yml` default receiver is `webhook` to `http://alert-sink:9099/alert`; no credentials/changeme. `verify_prod_sim.sh` sends a test alert to Alertmanager and asserts the sink received it.
3. `docs/RUNBOOK.md` documents start/stop/reset, backup/restore, WORM verification, key/token rotation, disable-worker/manual fallback, incident steps, RTO/RPO statement.
4. `docs/DATA_HANDLING.md` documents raw-ticket retention boundary, PII limits, synthetic-data rules, no deletion automation.
5. `docs/EVALUATION.md`, `docs/ARCHITECTURE.md`, `docs/PRODUCTION_READINESS.md`, `docs/SECURITY.md`, `docs/INTERVIEW_DEMO.md`, `docs/MANUAL_EXECUTION.md` created; README links and top-level “what this is / is not”.
6. `.github/workflows/prod-sim.yml` runs `prod_sim_up.sh` + `verify_prod_sim.sh` nightly and manual `workflow_dispatch`; `.github/dependabot.yml` tracks Actions/npm/pip; PR template/CODEOWNERS/SECURITY/CONTRIBUTING/CHANGELOG added.

## 5. Pilot-lite requirements (step 4)
1. `POST /v1/intake/webhook` accepts JSON `{service_name, description}` with headers `X-Webhook-Timestamp` (epoch seconds, ±300s) and `X-Webhook-Signature` (`sha256=<hex hmac>` over `timestamp.body` using `INTAKE_WEBHOOK_SECRET`); rejects missing/invalid signature 401, stale 401, disabled (secret unset) 503; creates ticket via existing create path with idempotency header required or body `idempotency_key`; audit actor `webhook:<source>`.
2. Notification webhook: when `NOTIFY_WEBHOOK_URL` set, `PENDING_APPROVAL` transitions enqueue `{ticket_id, service_name, routing_reason, created_at}` to Redis `notify_queue`; a worker loop drains with POST `X-Notification-Signature` HMAC (`NOTIFY_WEBHOOK_SECRET`), timeout 5s, max 3 attempts then Redis `notify_dlq`; off by default; metrics/counts optional; tests required.
3. `docs/MANUAL_EXECUTION.md` documents the human execution handoff and lack of automatic execution adapter.

## 6. Evaluation requirements (step 3)
1. `evals/run_evals.py` gains `--output <path>` (writes report without overwriting; exit codes preserved), optional `--concurrency 1..4` with bounded submissions/polling, provider/model/latency provenance header with timestamp, `--resume` from JSON checkpoint optional.
2. `scripts/run_heldout_gate.sh` runs held-out `--trials 10`, writes timestamped `evals/heldout_report_<UTC>.md`, preserves failed/inconclusive output, exits 0 only all gates PASS, 2 on provider limit.
3. `docs/EVALUATION.md` records methodology, sample sizes, Wilson floors, run_report_11 results, and limits.

## 7. Non-functional and safety requirements
- No secrets committed; generated files gitignored (`.env.prod.sim`, `.prod-sim/`, `backups/`).
- All new scripts `set -euo pipefail`, argument-safe, localhost-bound ports.
- Docker images pinned (tags/digests as available); Actions pinned to SHAs.
- No claim of production certification, real MFA enrollment, 10M scale, or customer pilot.
- Existing `scripts/verify_all.sh` and CI stay green; branch protection required checks remain `offline-checks`, `mock-eval`, `playwright-e2e`.

## 8. Acceptance
- Fresh clone: `scripts/prod_sim_up.sh` → `scripts/verify_prod_sim.sh` exits 0.
- `scripts/verify_all.sh` exits 0.
- Backup/restore round-trip verifies counts; alert sink receives test alert; OIDC MFA/no-MFA/static-key assertions pass; WORM anchor verification passes.
- `scripts/run_heldout_gate.sh` produces a report or honest INCONCLUSIVE report.
- Manager docs matrix links every claimed capability to an executable check.
- CI green on `master`; no generated secrets/volumes committed.
