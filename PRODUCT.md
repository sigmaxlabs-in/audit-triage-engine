# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Existing FastAPI app serves a single static HTML/CSS/JS console at `GET /console`; no new dependency, no build chain. API calls from the browser hit the existing endpoints with keys typed by the user.

## Users

- **Submitter:** reports an operational issue and gets a ticket ID.
- **Approver:** reviews `PENDING_APPROVAL` tickets from the pending queue (with optional reason/sort/min-age controls), inspects the evidence snapshot, and approves or rejects using a per-user token from `APPROVER_TOKENS`; approve requires `reviewed_evidence: true`. The token resolves server-side to a configured actor name (`approver:<name>`), which is static bearer authentication plus acknowledgment, not SSO/MFA/e-signature.
- **Interviewer / evaluator:** tests the system locally during a demo; may ignore any custom console and use Swagger/curl/SQL as standard methods.

## Product Purpose

Audit-ready intake and triage of operational tickets: deterministic routing (auto-approve only safe, confident, low/medium cases), real SOP citations, human approval for risky cases, and an append-only audit trail. Success means an auditor can trace any decision to the SOP corpus version it used.

## Positioning

Decision-level provenance and deterministic safety gates around an LLM triage step — not a general chatbot over documents.

## Operating Context

Local Docker Compose stack (FastAPI, worker, Postgres 16 + pgvector, Redis 7, Prometheus). SOPs live as Markdown in `docs/sops/`. Evals run from `evals/run_evals.py` and produce `evals/run_report_*.md`.

## Capabilities and Constraints

Ten core HTTP endpoints across nine paths: `GET /health`, `GET /metrics`, `POST` and `GET /v1/tickets`, `GET /v1/tickets/{id}`, `POST /v1/tickets/{id}/approve`, `POST /v1/tickets/{id}/reject`, `POST /v1/tickets/{id}/claim`, `POST /v1/tickets/{id}/release`, and `GET /v1/tickets/{id}/audit-export`; plus optional HMAC/timestamp/idempotent `POST /v1/intake/webhook` for pilot-lite intake. API credentials are validated server-side (`X-API-Key`): `SUBMITTER_API_KEY` for intake/read, and per-user `APPROVER_TOKENS` (`Name:token,...`) for approve/reject and claim/release. The token resolves to a configured actor name recorded as `approver:<name>` in the append-only audit trail; approve requires `reviewed_evidence: true` (optional note/citations), reject requires a non-empty reason. Local/dev uses static per-user bearer authentication with an acknowledgment; production requires OIDC/MFA config and rejects static submitter/approver keys, but no live IdP pilot or e-signature integration has been verified. Deterministic routing adds a service allowlist and admin deny patterns (`app/scope.py`) independent of the model. MCP tools connect with the SELECT-only `mcp_ro` Postgres role via `MCP_DATABASE_URL`; the API/worker keep `DATABASE_URL`. The worker persists a bounded `triage_result.evidence` snapshot and publishes a Redis heartbeat plus Prometheus gauges; `/health` reports worker freshness and local Prometheus alert rules cover heartbeat/backlog/abandonment. The console is additive and read/write via the same API; it never embeds keys in served HTML and never bypasses auth or the FSM. Golden cases are synthetic fixtures; the eval runner supports `--trials` with Wilson 95% CIs, false auto-approval reporting, and per-case stability. Read-only report data is rendered from the latest `evals/run_report_*.md` and latest `evals/readiness_report_*.json` (local prod-profile smoke + synthetic benchmark, not production verification).

## Brand Commitments

The console must stay calm, narrow, and optional: no information bombing, no intimidating ops wall, progressive disclosure for raw JSON, and a reviewer-first default path that explains what to do first and why each result matters. Standard Swagger (`/docs`) and curl remain the reference methods.

## Evidence on Hand

`evals/golden_cases.json` (20 synthetic cases), `evals/run_report_*.md` (measured runs; latest `run_report_11.md` passed all four gates with 15/16 citation recall; `run_report_10.md`, `run_report_9.md` and other earlier runs retained), `docs/sops/*.md` (20 chunks, 11 SOP files), `docs/PILOT.md` (pilot framing; no pilot results yet), `SPEC-demo-console.md`. No customer logos, testimonials, or production benchmarks exist and none may be invented.

## Product Principles

1. Deterministic gates outrank model confidence for risky actions.
2. Every decision names its evidence (SOP IDs, corpus version, audit trail).
3. Surface failures visibly; never imply success the DB does not show.
4. Standards-first: the console demonstrates the public API, it does not replace it.
5. Keep the demo honest: show `ERROR` and misses as they were recorded.

## Accessibility & Inclusion

Keyboard-operable controls, visible focus, WCAG AA contrast, respect `prefers-reduced-motion`; labels describe what the control does.
