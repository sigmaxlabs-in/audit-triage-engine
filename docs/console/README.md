# Local demo console

Open `http://localhost:8000/console` while the stack is running. It is one static HTML page served by FastAPI (`GET /console`, hidden from OpenAPI) with three tabs:

- **Cases** — all 20 golden cases grouped by category, the newest `evals/run_report_*.md` outcome column, a compact gate summary, and a ticket composer with a service-name dropdown (10 canonical services) and suggestion chips.
- **API tester** — all six HTTP endpoints with working examples, an editable path, and timing/formatting for the response.
- **Inspector** — the selected case/ticket's decision, cited SOPs, safety fields (`pii_masked`, `context_injection` shown as "Injection signals in context", `sop_version`), audit timeline, raw JSON toggle, "Open ticket by ID", "Use in API tester", and one-click **Approve** / **Reject** for `PENDING_APPROVAL`.

API keys are typed into the **API keys** panel and kept in `sessionStorage` only. The panel has an explicit **Close** button, and **Esc** also dismisses it and returns focus to the API keys button. Keys are never embedded in the served HTML, and every action goes through the existing authenticated endpoints (`/docs`, curl, and SQL remain the reference methods).

`/console` itself is an unauthenticated local demo page: it serves only the synthetic golden cases and the latest run report already in this repo, but do not expose it to the internet without an access gate.

## Screenshots (2026-12-17)

| | |
|---|---|
| ![Cases tab](01-cases-desktop.png) | ![Recorded case inspector](02-inspector-recorded.png) |
| ![API tester](03-api-tester.png) | ![Live ticket inspector (PENDING_APPROVAL)](04-inspector-live.png) |
| ![Pending approval actions](05-inspector-pending.png) | ![Approved ticket with audit row](06-inspector-approved.png) |
| ![Mobile cases](07-cases-mobile.png) | ![Mobile API tester](08-api-mobile.png) |

## Verification

- Offline checker: `docker compose run --rm --no-deps -T api python scripts/check_triage.py` → **17/17 groups pass** (Group 17 checks route registration, data injection without keys, all six endpoints/tabs/no external assets, report parser + UI controls, service dropdown options, keys Close/Escape).
- Playwright (test-time only): `node scripts/test_console.cjs` with Playwright resolvable (`NODE_PATH` or local install), `CHROME_PATH` or `/usr/bin/google-chrome`, and `.env` keys. Optional env: `APPROVE_TICKET_ID`, `REJECT_TICKET_ID` (existing `PENDING_APPROVAL` UUIDs; the test transitions them through the API), `LIVE_SUBMIT=0`, `CONSOLE_URL`.
- Final run log: [`test-run.log`](test-run.log). Measured:
  - loaded 20 golden rows / 4 groups, summary from `run_report_8.md` (20/20 schema, 19/20 HITL), service dropdown with 10 canonical options, no embedded keys;
  - keys saved to `sessionStorage`; Close button and Escape both dismiss the panel and return focus;
  - six endpoints listed; `/health` 200, `/metrics` 200 with `triage_duration_seconds`;
  - live composer submit `d5871ffa-42da-40be-b966-4a38f3cd87a6` routed to `PENDING_APPROVAL` in 8 s;
  - one-click approve `5d32feb0-3cce-4f45-8a89-7bcc7a5b88d8`: `PENDING_APPROVAL → EXECUTED`, audit events +1;
  - reject `afbb73b1-aec7-4746-821e-57747b8cf6cc`: empty reason blocked, reason submitted, `PENDING_APPROVAL → REJECTED` audited;
  - `GET /v1/tickets/{id}` 200 in the API tester;
  - mobile 390×844: no page-level horizontal overflow on Cases or API tester;
  - 0 console/page errors.

Test-time side effects: the script creates live tickets and transitions the two supplied pending tickets in the local DB. Use old/test pending tickets, not evidence you still need.
