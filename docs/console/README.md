# Local demo console

Open `http://localhost:8000/console` while the stack is running. It is one static HTML page served by FastAPI (`GET /console`, hidden from OpenAPI) with three tabs:

- **Cases** — all 20 golden cases grouped by category, the newest `evals/run_report_*.md` outcome column, a compact gate summary, and a ticket composer with a service-name dropdown (10 canonical services) and suggestion chips. Six services are allowlisted for auto-approval; the other four remain submittable and route to `PENDING_APPROVAL` with an audited scope reason.
- **API tester** — all seven HTTP endpoints with working examples (including `GET /v1/tickets?status=PENDING_APPROVAL&limit=50`), an editable path, and timing/formatting for the response.
- **Inspector** — a **Pending approvals** panel with **Refresh**, **reason** filter, **sort** (`newest|oldest|severity`), and **min age** controls (queue rows open the ticket; routing reason and age are shown), the selected case/ticket's decision, **Evidence used** (SOP matches/snippets + duplicate/SLA counts, with a clear fallback for old tickets), cited SOPs, safety fields (`pii_masked`, `context_injection` shown as "Injection signals in context", `sop_version`, `in_scope`), audit timeline, raw JSON toggle, "Open ticket by ID", "Use in API tester", **Download audit JSON** (ticket + audit trail from `GET /v1/tickets/{id}`), and one-click **Approve** / **Reject** for `PENDING_APPROVAL`.

The submitter key and a per-user approver token from `APPROVER_TOKENS` (`Name:token,...`) are typed into the **API keys** panel and kept in `sessionStorage` only. The server resolves the approver token to the configured actor name (`actor=approver:<name>`); there is no caller-asserted actor header. Approve is gated by a mandatory **"I reviewed the evidence and cited SOPs"** checkbox and sends `reviewed_evidence: true`; reject requires a non-empty reason. These are deliberate attestations and static bearer credentials, not SSO/MFA/e-signatures. The panel has an explicit **Close** button, and **Esc** also dismisses it and returns focus to the API keys button. Keys are never embedded in the served HTML, and every action goes through the existing authenticated endpoints (`/docs`, curl, and SQL remain the reference methods).

`/console` itself is an unauthenticated local demo page: it serves only the synthetic golden cases and the latest run report already in this repo, but do not expose it to the internet without an access gate.

## Screenshots (2026-12-18)

| | |
|---|---|
| ![Cases tab](01-cases-desktop.png) | ![Recorded case inspector](02-inspector-recorded.png) |
| ![API tester](03-api-tester.png) | ![Live ticket inspector (PENDING_APPROVAL)](04-inspector-live.png) |
| ![Pending approvals queue + actions](05-inspector-pending.png) | ![Approved ticket with audit row](06-inspector-approved.png) |
| ![Mobile cases](07-cases-mobile.png) | ![Mobile API tester](08-api-mobile.png) |

## Verification

- Offline checker: `docker compose run --rm --no-deps -T api python scripts/check_triage.py` → **31/31 groups pass**. Group 17 checks route registration, data injection without keys, all seven endpoints/tabs/no external assets, queue/attestation/evidence/export controls, report parser, service dropdown options, and keys Close/Escape, and asserts stale actor-header artifacts are absent. Group 18 checks the read-only `mcp_ro` / `MCP_DATABASE_URL` wiring; Groups 19–20 cover deterministic scope policy and worker heartbeat/Prometheus alert wiring; Groups 28–31 cover circuit breaker, OIDC/MFA + token revocation, WORM audit export + cloud sinks, and Day 5 injection hardening + retrieval relevance.
- Playwright (test-time only): `node scripts/test_console.cjs` with Playwright resolvable (`NODE_PATH` or local install), `CHROME_PATH` or `/usr/bin/google-chrome`, and `.env` keys. Optional env: `APPROVE_TICKET_ID`, `REJECT_TICKET_ID` (existing `PENDING_APPROVAL` UUIDs; the test transitions them through the API), `APPROVER_NAME` (selects a named entry from `APPROVER_TOKENS`; default first entry), `APPROVER_TOKEN` (override), `LIVE_SUBMIT=0`, `CONSOLE_URL`.
- Final run log: [`test-run.log`](test-run.log) (prior R1 log preserved at [`test-run-r1.log`](test-run-r1.log)). Measured:
  - loaded 20 golden rows / 4 groups, summary from `run_report_10.md` (20/20 schema; 4/4 injection; 20/20 HITL; 16/16 citation), service dropdown with 10 canonical options, no embedded keys;
  - submitter key and approver token saved to `sessionStorage`; no actor-id field/storage; Close button and Escape both dismiss the panel and return focus;
  - seven endpoints listed; `/health` 200 with worker status, `/metrics` 200 with `triage_duration_seconds`; API tester `GET /v1/tickets?status=PENDING_APPROVAL&limit=50` returned 200;
  - pending approvals queue loaded, reason/sort/min-age controls visible and usable, listed the approve ticket; queue row opened it in the Inspector;
  - live composer submit `1cef4647-d81e-42e4-a543-7d6f69ae6a93` routed to `AUTO_APPROVED` in 6 s and showed **Evidence used** (3 SOP matches, no tool errors, bounded duplicate/SLA counts);
  - approve without attestation blocked with the ticket still `PENDING_APPROVAL`; after checking the attestation box, `8fe8b322-ec99-403b-b6f8-6dae24229afc`: `PENDING_APPROVAL → EXECUTED`, audit events +1, actor `approver:Priya`, `review_attestation.reviewed_evidence=true`, queue refreshed;
  - reject `049b3b2f-b341-4159-8bf0-079233110d7e`: empty reason blocked, reason submitted, `PENDING_APPROVAL → REJECTED` audited, actor `approver:Priya`;
  - audit JSON download `ticket-8fe8b322-ec99-403b-b6f8-6dae24229afc.json` parsed with ticket + 6 audit events;
  - `GET /v1/tickets/{id}` 200 in the API tester;
  - mobile 390×844: no page-level horizontal overflow on Cases or API tester;
  - 0 console/page errors.

Test-time side effects: the script creates a live ticket and transitions the two supplied pending tickets in the local DB. Use old/test pending tickets, not evidence you still need.
