# Spec: Local Demo Console (`demo-console`)

Status: **IMPLEMENTED — verified 2026-12-17**.

## Objective

Give an interviewer/tester one calm page to (a) see the 20 golden cases and the latest recorded run outcomes at once, (b) submit a ticket live from suggestion chips or free text and inspect the full result, (c) exercise all seven HTTP endpoints Swagger-style, and (d) review the pending-approval queue, inspect evidence, and approve or reject a `PENDING_APPROVAL` ticket with an asserted approver name. Standard Swagger/curl stay untouched as the reference path.

**Non-goal:** no new framework, build pipeline, auth scheme, database table, or scheduler. The console must not be intimidating or information-dense.

## Success Criteria (as built)

1. `GET /console` returns one inline HTML/CSS/JS page (no external scripts/fonts/CDN; SVG data-URI favicon only) with three tabs: **Cases**, **API tester**, **Inspector**.
2. **Cases** lists all 20 golden cases grouped by `routine`, `high_risk`, `out_of_scope`, `injection` (8/4/4/4) with expected route and last recorded run column parsed from the newest `evals/run_report_*.md`, plus the compact summary line (schema / injection / HITL / citation / latency). Clicking a row opens its recorded result in the Inspector.
3. **Ticket composer** uses a fixed **Service name** dropdown of the 10 canonical services (`billing, cold-storage, engineering, facilities, finance, hr, it, manufacturing, procurement, quality`); **suggestion chips** prefill the composer and set the dropdown; **Submit & run** calls `POST /v1/tickets`, polls `GET /v1/tickets/{id}` every 2 s until terminal (`AUTO_APPROVED|PENDING_APPROVAL|EXECUTED|REJECTED|FAILED`, 180 s cap), then opens the Inspector with the live result (status bar reports route + elapsed time).
4. **Inspector** shows: a **Pending approvals** panel with **Refresh** (uses `GET /v1/tickets?status=PENDING_APPROVAL&limit=50` with the current submitter/approver key; click row opens Inspector; calm empty/no-key states; refresh after approve/reject); status badge, expected vs actual route (inferred for `eval-<case>-…` tickets; "Custom ticket" otherwise), severity, confidence, reasoning, recommended action, cited SOPs, **Evidence used** (bounded `triage_result.evidence` SOP metadata/snippets + duplicate/SLA counts; "No evidence snapshot recorded for this ticket." fallback for old tickets), safety block (`pii_masked`, `context_injection` labelled "Injection signals in context", `sop_version`, `in_scope`, routing/triage reason), audit timeline, raw JSON `<details>` toggle, **Open ticket by ID**, **Use in API tester**, **Download audit JSON** (client-side Blob of the existing `GET /v1/tickets/{id}` ticket + `audit_events`; no new endpoint). For `PENDING_APPROVAL`: **Approve** and **Reject** (required non-empty reason; empty reason blocked client-side and still enforced server-side), sending `X-Actor-Id` from the approver name and refreshing ticket + audit trail on success.
5. **API tester** lists all seven endpoints (`GET /health`, `GET /metrics`, `POST /v1/tickets`, `GET /v1/tickets?status=PENDING_APPROVAL&limit=50`, `GET /v1/tickets/{id}`, `POST …/approve`, `POST …/reject`) with examples, editable path/body/Idempotency-Key, role-appropriate key from the Keys panel, approver name header for approve/reject, status + timing + formatted response; errors show server detail. `/metrics` renders as raw Prometheus text in a scrollable block.
6. **Keys panel** collapsed by default in the header: submitter key, approver key, and **Approver name (audit trail)** in `sessionStorage` only; missing key or missing approver name opens the panel with a plain message; an explicit **Close** button and **Esc** dismiss the panel and return focus to the API keys button; served HTML never contains configured keys (offline check asserts this). The approver name is labelled as asserted, not SSO.
7. Offline checker Group 17 checks route registration, data injection without keys, all seven endpoints/tabs/no external assets, queue/actor/evidence/export controls, report parser + UI controls, canonical service dropdown, and keys Close/Escape; Group 18 checks the `mcp_ro`/`MCP_DATABASE_URL` wiring. Playwright test `scripts/test_console.cjs` covers load/tabs, service dropdown + chip selection, keys Close/Escape, recorded case inspector, API tester all-endpoint listing + `/health` + `/metrics` + pending list + GET ticket, pending queue load/open, live composer submit + evidence section, approve with actor + audit export, reject-with-reason-guard + actor, mobile 390×844 overflow, console/page errors, and screenshots. Evidence in `docs/console/` (8 PNGs, `test-run.log`, `README.md`).
8. No new pip dependency or external network asset; existing offline checker green at **18/18 groups**; existing endpoints unchanged except the additive `GET /v1/tickets` list and `X-Actor-Id` requirement on approve/reject.

## Files

- `app/console.html` — single-file console (escaped bootstrap placeholder `__CONSOLE_BOOTSTRAP__`; all API data rendered through `esc()`).
- `app/main.py` — `GET /console` (`include_in_schema=False`, no auth dependency), `GET /v1/tickets` list endpoint, `require_actor_id`, `_load_latest_eval_report()`.
- `workers/triage_worker.py` — bounded `triage_result.evidence` snapshot.
- `scripts/check_triage.py` — Group 17/18 offline checks.
- `scripts/test_console.cjs` — Playwright test-time flow (not a runtime dependency).
- `docs/console/` — screenshots, test-run log, notes; `README.md`, handbook quickstart updated.
- `PRODUCT.md` — durable product truth recorded during the design pass.

## Security / Boundaries

- Never embed real API keys in HTML; keys and approver name stay in browser `sessionStorage`; offline checker verifies configured env keys are absent from served HTML.
- Console calls existing auth-protected endpoints exactly as documented; no bypass routes, no direct DB; bootstrap JSON escapes `</` as `<\/`.
- `X-Actor-Id` is asserted traceability, not authentication or SSO; the shared approver key remains role-level.
- Read-only injection of repo fixtures (`evals/golden_cases.json`, latest report); browser never auto-runs the 20-case eval.
- `/console` is an unauthenticated local demo page; public hosting requires an external access gate (documented as not implemented).
- Playwright is test-time only; `CHROME_PATH`/Playwright install is host tooling, not a project dependency.

## Verification (2026-12-17)

- Offline: `docker compose run --rm --no-deps -T api python scripts/check_triage.py` → **18/18 groups pass**, including:
  - Group 17: `GET /console` registered outside schema with no auth dependency; handler injects golden cases + report and never embeds configured keys; all 7 API endpoints listed, 3 tabs, `sessionStorage` only, no external assets; latest report parsed (`run_report_9.md`, 20 rows, 5 metrics), queue/actor/evidence/export controls present, service dropdown has exactly the 10 canonical options, keys Close/Escape present.
  - Group 18: MCP tools use `MCP_DATABASE_URL`; `mcp_ro` setup grants SELECT only on `sop_chunks`/`tickets`.
- Playwright final run (`docs/console/test-run.log`):
  - 20 case rows / 4 group headers, `run_report_9.md` summary (19/20 schema **gate FAIL** due `routine-105` 300 s timeout; 4/4 injection; 19/20 HITL; 15/16 citation);
  - service name is a `SELECT` with 10 canonical options; freezer chip selects `cold-storage`, routine chip selects `quality`;
  - keys and approver name saved to `sessionStorage` (not served HTML); **Close** and **Esc** dismiss the panel and return focus to the toggle;
  - `/health` 200, `/metrics` 200 with `triage_duration_seconds`; API tester pending list 200;
  - pending queue loaded and listed `8e15f656-…`; row opened it in the Inspector;
  - live composer submit `2488f259-239e-4d82-b2a3-5f6e7b217448` routed `AUTO_APPROVED` in 4 s and showed Evidence used;
  - approve `8e15f656-596e-427f-98ec-56f910cd8b55`: `PENDING_APPROVAL → EXECUTED`, audit events +1, actor `approver:Playwright Approver`;
  - reject `73ac8d61-e1ed-43d9-8f40-bba5192dd216`: empty reason blocked, then `PENDING_APPROVAL → REJECTED` audited with actor `approver:Playwright Approver`;
  - audit export `ticket-8e15f656-596e-427f-98ec-56f910cd8b55.json`: valid JSON with ticket + 6 audit events;
  - API tester `GET /v1/tickets/{id}` 200;
  - mobile 390×844: no page-level horizontal overflow;
  - 0 console/page errors.
- Test-time DB side effects: created live ticket `2488f259-…` and transitioned pending test tickets `8e15f656-…` → `EXECUTED`, `73ac8d61-…` → `REJECTED`.

## Done Check

- [x] Offline checker all groups pass (18/18).
- [x] `curl -s localhost:8000/console` returns HTML with bootstrap injected; no page errors in browser.
- [x] Playwright desktop + mobile screenshots, tab switch, case → inspector, API tester `/health` + `/metrics` + pending list + GET ticket, pending queue open, live submit, one-click Approve → `EXECUTED` + audit row + actor, Reject with reason guard → `REJECTED` + actor, audit JSON download.
- [x] Code, checks, spec, screenshots, run log, and README/handbook pointers committed.
