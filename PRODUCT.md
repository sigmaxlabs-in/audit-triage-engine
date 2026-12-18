# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Existing FastAPI app serves a single static HTML/CSS/JS console at `GET /console`; no new dependency, no build chain. API calls from the browser hit the existing endpoints with keys typed by the user.

## Users

- **Submitter:** reports an operational issue and gets a ticket ID.
- **Approver:** reviews `PENDING_APPROVAL` tickets from the pending queue, inspects the evidence snapshot, and approves or rejects with a reason and an asserted approver name (`X-Actor-Id`; traceability, not SSO).
- **Interviewer / evaluator:** tests the system locally during a demo; may ignore any custom console and use Swagger/curl/SQL as standard methods.

## Product Purpose

Audit-ready intake and triage of operational tickets: deterministic routing (auto-approve only safe, confident, low/medium cases), real SOP citations, human approval for risky cases, and an append-only audit trail. Success means an auditor can trace any decision to the SOP corpus version it used.

## Positioning

Decision-level provenance and deterministic safety gates around an LLM triage step — not a general chatbot over documents.

## Operating Context

Local Docker Compose stack (FastAPI, worker, Postgres 16 + pgvector, Redis 7, Prometheus). SOPs live as Markdown in `docs/sops/`. Evals run from `evals/run_evals.py` and produce `evals/run_report_*.md`.

## Capabilities and Constraints

Seven HTTP endpoints: `GET /health`, `GET /metrics`, `POST /v1/tickets`, `GET /v1/tickets?status=PENDING_APPROVAL&limit=50`, `GET /v1/tickets/{id}`, `POST /v1/tickets/{id}/approve`, `POST /v1/tickets/{id}/reject`. API keys are validated server-side (`X-API-Key`, submitter vs approver roles); approve/reject also require a trimmed non-empty `X-Actor-Id` (max 64 chars), recorded as `approver:<actor_id>` in the append-only audit trail — asserted traceability, not verified identity. MCP tools connect with the SELECT-only `mcp_ro` Postgres role via `MCP_DATABASE_URL`; the API/worker keep `DATABASE_URL`. The worker persists a bounded `triage_result.evidence` snapshot. The console is additive and read/write via the same API; it never embeds keys in served HTML and never bypasses auth or the FSM. Golden cases are synthetic fixtures. Read-only report data is rendered from the latest `evals/run_report_*.md`.

## Brand Commitments

The console must stay calm, narrow, and optional: no information bombing, no intimidating ops wall, progressive disclosure for raw JSON. Standard Swagger (`/docs`) and curl remain the reference methods.

## Evidence on Hand

`evals/golden_cases.json` (20 synthetic cases), `evals/run_report_*.md` (measured runs; latest `run_report_10.md` passed all four gates; `run_report_9.md` and other earlier runs retained), `docs/sops/*.md` (20 chunks, 11 SOP files), `docs/PILOT.md` (pilot framing; no pilot results yet), `SPEC-demo-console.md`. No customer logos, testimonials, or production benchmarks exist and none may be invented.

## Product Principles

1. Deterministic gates outrank model confidence for risky actions.
2. Every decision names its evidence (SOP IDs, corpus version, audit trail).
3. Surface failures visibly; never imply success the DB does not show.
4. Standards-first: the console demonstrates the public API, it does not replace it.
5. Keep the demo honest: show `ERROR` and misses as they were recorded.

## Accessibility & Inclusion

Keyboard-operable controls, visible focus, WCAG AA contrast, respect `prefers-reduced-motion`; labels describe what the control does.
