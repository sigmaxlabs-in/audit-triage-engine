# Local demo console

Open `http://localhost:8000/console` while the stack is running. It is one static HTML page served by FastAPI (`GET /console`, hidden from OpenAPI) with three tabs:

- **Cases** — all 20 golden cases grouped by category, the newest `evals/run_report_*.md` outcome column, a compact gate summary, and a ticket composer with a service-name dropdown (10 canonical services) and suggestion chips.
- **API tester** — all seven HTTP endpoints with working examples (including `GET /v1/tickets?status=PENDING_APPROVAL&limit=50`), an editable path, and timing/formatting for the response.
- **Inspector** — a **Pending approvals** panel with **Refresh** (queue rows open the ticket), the selected case/ticket's decision, **Evidence used** (SOP matches/snippets + duplicate/SLA counts, with a clear fallback for old tickets), cited SOPs, safety fields (`pii_masked`, `context_injection` shown as "Injection signals in context", `sop_version`, `in_scope`), audit timeline, raw JSON toggle, "Open ticket by ID", "Use in API tester", **Download audit JSON** (ticket + audit trail from `GET /v1/tickets/{id}`), and one-click **Approve** / **Reject** for `PENDING_APPROVAL`.

API keys and the **Approver name** are typed into the **API keys** panel and kept in `sessionStorage` only. Approve/reject sends the name as `X-Actor-Id`; the audit actor is `approver:<name>` (asserted traceability, not SSO). The panel has an explicit **Close** button, and **Esc** also dismisses it and returns focus to the API keys button. Keys are never embedded in the served HTML, and every action goes through the existing authenticated endpoints (`/docs`, curl, and SQL remain the reference methods).

`/console` itself is an unauthenticated local demo page: it serves only the synthetic golden cases and the latest run report already in this repo, but do not expose it to the internet without an access gate.

## Screenshots (2026-12-17)

| | |
|---|---|
| ![Cases tab](01-cases-desktop.png) | ![Recorded case inspector](02-inspector-recorded.png) |
| ![API tester](03-api-tester.png) | ![Live ticket inspector (PENDING_APPROVAL)](04-inspector-live.png) |
| ![Pending approvals queue + actions](05-inspector-pending.png) | ![Approved ticket with audit row](06-inspector-approved.png) |
| ![Mobile cases](07-cases-mobile.png) | ![Mobile API tester](08-api-mobile.png) |

## Verification

- Offline checker: `docker compose run --rm --no-deps -T api python scripts/check_triage.py` → **18/18 groups pass**. Group 17 checks route registration, data injection without keys, all seven endpoints/tabs/no external assets, queue/actor/evidence/export controls, report parser, service dropdown options, and keys Close/Escape. Group 18 checks the read-only `mcp_ro` / `MCP_DATABASE_URL` wiring.
- Playwright (test-time only): `node scripts/test_console.cjs` with Playwright resolvable (`NODE_PATH` or local install), `CHROME_PATH` or `/usr/bin/google-chrome`, and `.env` keys. Optional env: `APPROVE_TICKET_ID`, `REJECT_TICKET_ID` (existing `PENDING_APPROVAL` UUIDs; the test transitions them through the API), `APPROVER_NAME` (default `Playwright Approver`), `LIVE_SUBMIT=0`, `CONSOLE_URL`.
- Final run log: [`test-run.log`](test-run.log). Measured:
  - loaded 20 golden rows / 4 groups, summary from `run_report_9.md` (19/20 schema, **gate FAIL** due `routine-105` 300 s timeout; 4/4 injection; 19/20 HITL; 15/16 citation), service dropdown with 10 canonical options, no embedded keys;
  - keys and approver name saved to `sessionStorage`; Close button and Escape both dismiss the panel and return focus;
  - seven endpoints listed; `/health` 200, `/metrics` 200 with `triage_duration_seconds`; API tester `GET /v1/tickets?status=PENDING_APPROVAL&limit=50` returned 200;
  - pending approvals queue loaded and listed the approve ticket; queue row opened it in the Inspector;
  - live composer submit `2488f259-239e-4d82-b2a3-5f6e7b217448` routed to `AUTO_APPROVED` in 4 s and showed **Evidence used** (3 SOP matches, no tool errors, bounded duplicate/SLA counts);
  - one-click approve `8e15f656-596e-427f-98ec-56f910cd8b55`: `PENDING_APPROVAL → EXECUTED`, audit events +1, actor `approver:Playwright Approver`, queue refreshed;
  - reject `73ac8d61-e1ed-43d9-8f40-bba5192dd216`: empty reason blocked, reason submitted, `PENDING_APPROVAL → REJECTED` audited, actor `approver:Playwright Approver`;
  - audit JSON download `ticket-8e15f656-596e-427f-98ec-56f910cd8b55.json` parsed with ticket + 6 audit events;
  - `GET /v1/tickets/{id}` 200 in the API tester;
  - mobile 390×844: no page-level horizontal overflow on Cases or API tester;
  - 0 console/page errors.

Test-time side effects: the script creates a live ticket and transitions the two supplied pending tickets in the local DB. Use old/test pending tickets, not evidence you still need.
