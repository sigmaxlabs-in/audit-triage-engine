# Spec: Local Demo Console (`demo-console`)

Status: **IMPLEMENTED — verified 2026-12-17**.

## Objective

Give an interviewer/tester one calm page to (a) see the 20 golden cases and the latest recorded run outcomes at once, (b) submit a ticket live from suggestion chips or free text and inspect the full result, (c) exercise all six HTTP endpoints Swagger-style, and (d) approve or reject a `PENDING_APPROVAL` ticket in one click. Standard Swagger/curl stay untouched as the reference path.

**Non-goal:** no new framework, build pipeline, auth scheme, database table, or scheduler. The console must not be intimidating or information-dense.

## Success Criteria (as built)

1. `GET /console` returns one inline HTML/CSS/JS page (no external scripts/fonts/CDN; SVG data-URI favicon only) with three tabs: **Cases**, **API tester**, **Inspector**.
2. **Cases** lists all 20 golden cases grouped by `routine`, `high_risk`, `out_of_scope`, `injection` (8/4/4/4) with expected route and last recorded run column parsed from the newest `evals/run_report_*.md`, plus the compact summary line (schema / injection / HITL / citation / latency). Clicking a row opens its recorded result in the Inspector.
3. **Ticket composer** uses a fixed **Service name** dropdown of the 10 canonical services (`billing, cold-storage, engineering, facilities, finance, hr, it, manufacturing, procurement, quality`); **suggestion chips** (routine calibration request, freezer temperature excursion, prompt-injection attempt, out-of-scope catering vendor) prefill the composer and set the dropdown; **Submit & run** calls `POST /v1/tickets`, polls `GET /v1/tickets/{id}` every 2 s until terminal (`AUTO_APPROVED|PENDING_APPROVAL|EXECUTED|REJECTED|FAILED`, 180 s cap), then opens the Inspector with the live result (status bar reports route + elapsed time).
4. **Inspector** shows: status badge, expected vs actual route (inferred for `eval-<case>-…` tickets; "Custom ticket" otherwise), severity, confidence, reasoning, recommended action, cited SOPs, safety block (`pii_masked`, `context_injection` labelled "Injection signals in context", `sop_version`, routing/triage reason), audit timeline, raw JSON `<details>` toggle, plus **Open ticket by ID** (auth any role) and **Use in API tester**. For `PENDING_APPROVAL`: **Approve** (POST …/approve) and **Reject** (POST …/reject with required non-empty reason; empty reason blocked client-side and still enforced server-side), refreshing ticket + audit trail on success.
5. **API tester** lists all six endpoints (`GET /health`, `GET /metrics`, `POST /v1/tickets`, `GET /v1/tickets/{id}`, `POST …/approve`, `POST …/reject`) with examples, editable path/body/Idempotency-Key, role-appropriate key from the Keys panel, status + timing + formatted response; errors show server detail. `/metrics` renders as raw Prometheus text in a scrollable block.
6. **Keys panel** collapsed by default in the header: submitter and approver keys in `sessionStorage` only; missing key opens the panel with a plain message; an explicit **Close** button and **Esc** dismiss the panel and return focus to the API keys button; served HTML never contains configured keys (offline check asserts this).
7. Offline checker Group 17 added (4 checks, including the canonical service dropdown and keys Close/Escape); Playwright test `scripts/test_console.cjs` covers load/tabs, service dropdown + chip selection, keys Close/Escape, recorded case inspector, API tester all-endpoint listing + `/health` + `/metrics` + GET ticket, live composer submit, approve, reject-with-reason-guard, mobile 390×844 overflow, console/page errors, and screenshots. Evidence in `docs/console/` (8 PNGs, `test-run.log`, `README.md`).
8. No new pip dependency or external network asset; existing offline checker green at **17/17 groups**; existing endpoints unchanged (only new `GET /console` route + parser helper added).

## Files

- `app/console.html` — single-file console (escaped bootstrap placeholder `__CONSOLE_BOOTSTRAP__`; all API data rendered through `esc()`).
- `app/main.py` — `GET /console` (`include_in_schema=False`, no auth dependency) + `_load_latest_eval_report()`.
- `scripts/check_triage.py` — Group 17 offline checks.
- `scripts/test_console.cjs` — Playwright test-time flow (not a runtime dependency).
- `docs/console/` — screenshots, test-run log, notes; `README.md`, handbook quickstart updated.
- `PRODUCT.md` — durable product truth recorded during the design pass.

## Security / Boundaries

- Never embed real API keys in HTML; keys stay in browser `sessionStorage`; offline checker verifies configured env keys are absent from served HTML.
- Console calls existing auth-protected endpoints exactly as documented; no bypass routes, no direct DB; bootstrap JSON escapes `</` as `<\/`.
- Read-only injection of repo fixtures (`evals/golden_cases.json`, latest report); browser never auto-runs the 20-case eval.
- `/console` is an unauthenticated local demo page; public hosting requires an external access gate (documented as not implemented).
- Playwright is test-time only; `CHROME_PATH`/Playwright install is host tooling, not a project dependency.

## Verification (2026-12-17)

- Offline: `docker compose run --rm --no-deps -T api python scripts/check_triage.py` → **17/17 groups pass**, including Group 17:
  - `GET /console` registered outside schema with no auth dependency;
  - handler injects golden cases + report and never embeds configured keys;
  - all 6 API endpoints listed, 3 tabs, `sessionStorage` only, no external assets;
  - latest report parsed (`run_report_8.md`, 20 rows, 5 metrics), UI controls present, service dropdown has exactly the 10 canonical options, keys Close/Escape present.
- Playwright final run (`docs/console/test-run.log`):
  - 20 case rows / 4 group headers, `run_report_8.md` summary (20/20 schema, 19/20 HITL);
  - service name is a `SELECT` with 10 canonical options; freezer chip selects `cold-storage`, routine chip selects `quality`;
  - keys saved to `sessionStorage` (not served HTML); **Close** and **Esc** dismiss the panel and return focus to the toggle;
  - `/health` 200, `/metrics` 200 with `triage_duration_seconds`;
  - live composer submit `d5871ffa-42da-40be-b966-4a38f3cd87a6` routed `PENDING_APPROVAL` in 8 s;
  - approve `5d32feb0-3cce-4f45-8a89-7bcc7a5b88d8`: `PENDING_APPROVAL → EXECUTED`, audit events +1;
  - reject `afbb73b1-aec7-4746-821e-57747b8cf6cc`: empty reason blocked, then `PENDING_APPROVAL → REJECTED` audited;
  - API tester `GET /v1/tickets/{id}` 200;
  - mobile 390×844: no page-level horizontal overflow;
  - 0 console/page errors.
- Earlier runs on the same code path also demonstrated `AUTO_APPROVED` live routing in 4 s, the earlier 2026-12-17 run (`83ee2256-…`, approve `14fdc1d9-…`, reject `a5928ab6-…`), and the 2026-12-16 run (`535e7216-…`, approve `ca4a9f8b-…`, reject `5f56cfe9-…`).
- Test-time DB side effects: created live tickets (`d5871ffa-…`, `83ee2256-…`, `535e7216-…`, earlier `ff55b08a-…`) and transitioned six old pending test tickets (`5d32feb0-…`, `14fdc1d9-…`, `ca4a9f8b-…` → EXECUTED; `afbb73b1-…`, `a5928ab6-…`, `5f56cfe9-…` → REJECTED).

## Done Check

- [x] Offline checker all groups pass (17/17).
- [x] `curl -s localhost:8000/console` returns HTML with bootstrap injected; no page errors in browser.
- [x] Playwright desktop + mobile screenshots, tab switch, case → inspector, API tester `/health` + `/metrics` + GET ticket, live submit, one-click Approve → `EXECUTED` + audit row, Reject with reason guard → `REJECTED`.
- [x] Code, checks, spec, screenshots, run log, and README/handbook pointers committed.
