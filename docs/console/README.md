# Local demo console

Open `http://localhost:8000/console` while the stack is running. It is one static HTML page served by FastAPI (`GET /console`, hidden from OpenAPI) with three tabs:

- **Cases** — all 20 golden cases grouped by category, the newest `evals/run_report_*.md` outcome column, a compact gate summary, and a ticket composer with a service-name dropdown (10 canonical services) and suggestion chips. Six services are allowlisted for auto-approval; the other four remain submittable and route to `PENDING_APPROVAL` with an audited scope reason.
- **API tester** — all ten HTTP endpoints with working examples (`GET /health`, `GET /metrics`, `POST /v1/tickets`, `GET /v1/tickets?status=PENDING_APPROVAL&limit=50`, `GET /v1/tickets/{id}`, approve, reject, claim, release, and audit-export), an editable path, and timing/formatting for the response.
- **Inspector** — a **Pending approvals** panel with **Refresh**, **reason** filter, **sort** (`newest|oldest|severity`), and **min age** controls (queue rows open the ticket; routing reason and age are shown), the selected case/ticket's decision, **Evidence used** (SOP matches/snippets + duplicate/SLA counts, with a clear fallback for old tickets), cited SOPs, safety fields (`pii_masked`, `context_injection` shown as "Injection signals in context", `sop_version`, `in_scope`), audit timeline, raw JSON toggle, "Open ticket by ID", "Use in API tester", **Download audit JSON** (ticket + audit trail from `GET /v1/tickets/{id}`), auto-claim with claim/release and SLA metadata for pending tickets, and one-click **Approve** / **Reject** for `PENDING_APPROVAL`.

The submitter key and a per-user approver token from `APPROVER_TOKENS` (`Name:token,...`) are typed into the **API keys** panel and kept in `sessionStorage` only. The server resolves the approver token to the configured actor name (`actor=approver:<name>`); there is no caller-asserted actor header. Approve is gated by a mandatory **"I reviewed the evidence and cited SOPs"** checkbox and sends `reviewed_evidence: true`; reject requires a non-empty reason. These are deliberate attestations and static bearer credentials, not SSO/MFA/e-signatures. The panel has an explicit **Close** button, and **Esc** also dismisses it and returns focus to the API keys button. Keys are never embedded in the served HTML, and every action goes through the existing authenticated endpoints (`/docs`, curl, and SQL remain the reference methods).

`/console` itself is an unauthenticated local demo page: it serves only the synthetic golden cases and the latest run report already in this repo, but do not expose it to the internet without an access gate.

## Screenshots (2026-12-20, fresh `.env.ci` mock-mode run)

| | |
|---|---|
| ![Cases tab](01-cases-desktop.png) | ![Recorded case inspector](02-inspector-recorded.png) |
| ![API tester](03-api-tester.png) | ![Live ticket inspector (AUTO_APPROVED)](04-inspector-live.png) |
| ![Pending approvals queue + actions](05-inspector-pending.png) | ![Approved ticket with audit row](06-inspector-approved.png) |
| ![Mobile cases](07-cases-mobile.png) | ![Mobile API tester](08-api-mobile.png) |

## Verification

- Offline checker: `docker compose run --rm --no-deps -T api python scripts/check_triage.py` → **33/33 groups pass** (with Postgres/Redis running; without services only the integration groups fail). Group 17 checks route registration, data injection without keys, console endpoints/tabs/no external assets, queue/attestation/evidence/export controls, report parser, service dropdown options, and keys Close/Escape, and asserts stale actor-header artifacts are absent. Group 18 checks the read-only `mcp_ro` / `MCP_DATABASE_URL` wiring; Groups 19–20 cover deterministic scope policy and worker heartbeat/Prometheus alert wiring; Group 21 covers queue claim/release/SLA including `GET /v1/tickets/{id}` claim metadata; Groups 28–31 cover circuit breaker, OIDC/MFA + token revocation, WORM audit export + cloud sinks, and Day 5 injection hardening + retrieval relevance; Group 32 covers deterministic mock LLM decisions, injection still routed to `PENDING_APPROVAL`, prod refusal, `.env.ci`, and the CI workflow wiring.
- Playwright (test-time only; CI gate in mock mode with `.env.ci` copied to `.env`): `node scripts/test_console.cjs` with Playwright resolvable (`NODE_PATH` or local install), `CHROME_PATH` or `/usr/bin/google-chrome`, and `.env` keys. Optional env: `APPROVE_TICKET_ID`, `REJECT_TICKET_ID` (existing `PENDING_APPROVAL` UUIDs; the test transitions them through the API), `SEED_PENDING_TICKETS=1` (submit high-risk tickets by API and wait for `PENDING_APPROVAL`), `EXPECT_LIVE_ROUTE=AUTO_APPROVED` (assert the live inspector route badge), `APPROVER_NAME` (selects a named entry from `APPROVER_TOKENS`; default first entry), `APPROVER_TOKEN` (override), `LIVE_SUBMIT=0` (skip composer submission; default requires live submit to reach `routed`), `CONSOLE_URL`. The claim/release check uses a second distinct approver token when `APPROVER_TOKENS` has two entries (CI has `Priya` and `Sam`).
- Day 6 mock-mode CI-equivalent run log: [`test-run-day6-mock.log`](test-run-day6-mock.log) (fresh `.env.ci` compose stack with a new database, SOP ingest, dummy CI keys, and mock decisions); earlier logs are preserved at [`test-run.log`](test-run.log) (recorded a reject-race failure later fixed in Day 6) and [`test-run-r1.log`](test-run-r1.log). Measured with `LLM_MOCK_MODE=1`, `LIVE_SUBMIT=1`, `SEED_PENDING_TICKETS=1`, `EXPECT_LIVE_ROUTE=AUTO_APPROVED`:
  - loaded 20 golden rows / 4 groups, summary from `run_report_10.md` (20/20 schema; 4/4 injection; 20/20 HITL; 16/16 citation), service dropdown with 10 canonical options, no embedded keys;
  - submitter key and approver token saved to `sessionStorage`; no actor-id field/storage; Close button and Escape both dismiss the panel and return focus;
  - ten endpoints listed; `/health` 200 with worker status, `/metrics` 200 with `triage_duration_seconds`; API tester `GET /v1/tickets?status=PENDING_APPROVAL&limit=50` returned 200;
  - pending approvals queue loaded, reason/sort/min-age controls visible and usable, listed the seeded approve ticket; queue row opened it in the Inspector;
  - live composer submit `79c5abc6-495a-47a5-a180-c9212d39df6a` routed to `AUTO_APPROVED` in 4 s and showed **Evidence used** (3 SOP matches, no tool errors, bounded duplicate/SLA counts);
  - approve `8923786c-5ec8-41af-9799-ddc2f0c59a7f`: `PENDING_APPROVAL → EXECUTED`, audit events +1, actor `approver:Priya`, `review_attestation.reviewed_evidence=true`, queue refreshed;
  - claim auto-claim/release on `6cc599ca-65be-43ae-a6b4-96290f689dfe`: opening automatically claimed as `Priya`, a second approver session (`Sam`) saw "Claimed by Priya" with no Claim button, and release restored the Claim button;
  - reject `6cc599ca-65be-43ae-a6b4-96290f689dfe`: empty reason blocked, reason submitted, `PENDING_APPROVAL → REJECTED` audited, actor `approver:Priya`;
  - audit JSON download `ticket-8923786c-5ec8-41af-9799-ddc2f0c59a7f.json` parsed with ticket + 6 audit events;
  - `GET /v1/tickets/{id}` 200 in the API tester;
  - mobile 390×844: no page-level horizontal overflow on Cases or API tester;
  - 0 console/page errors.

Test-time side effects: the script creates a live ticket; with `SEED_PENDING_TICKETS=1` it also submits two high-risk tickets and waits for `PENDING_APPROVAL`; it transitions the two pending tickets through the API (approve and reject after claim/release). Use a fresh/CI stack or old test tickets, not evidence you still need.
