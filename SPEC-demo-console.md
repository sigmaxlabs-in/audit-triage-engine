# Spec: Local Demo Console (`demo-console`)

Status: **IMPLEMENTED — verified 2026-12-18**.

## Objective

Give an interviewer/tester one calm page to (a) see the 20 golden cases and the latest recorded run outcomes at once, (b) submit a ticket live from suggestion chips or free text and inspect the full result, (c) exercise all seven HTTP endpoints Swagger-style, and (d) review the pending-approval queue with reason/sort/min-age controls, inspect evidence, and approve or reject a `PENDING_APPROVAL` ticket using a per-user approver token and explicit review attestation. Standard Swagger/curl stay untouched as the reference path.

**Non-goal:** no new framework, build pipeline, auth scheme, database table, or scheduler. The console must not be intimidating or information-dense.

## Success Criteria (as built)

1. `GET /console` returns one inline HTML/CSS/JS page (no external scripts/fonts/CDN; SVG data-URI favicon only) with three tabs: **Cases**, **API tester**, **Inspector**.
2. **Cases** lists all 20 golden cases grouped by `routine`, `high_risk`, `out_of_scope`, `injection` (8/4/4/4) with expected route and last recorded run column parsed from the newest `evals/run_report_*.md`, plus the compact summary line (schema / injection / HITL / citation / latency). Clicking a row opens its recorded result in the Inspector.
3. **Ticket composer** uses a fixed **Service name** dropdown of the 10 canonical services (`billing, cold-storage, engineering, facilities, finance, hr, it, manufacturing, procurement, quality`); **suggestion chips** prefill the composer and set the dropdown; **Submit & run** calls `POST /v1/tickets`, polls `GET /v1/tickets/{id}` every 2 s until terminal (`AUTO_APPROVED|PENDING_APPROVAL|EXECUTED|REJECTED|FAILED`, 180 s cap), then opens the Inspector with the live result (status bar reports route + elapsed time). The deterministic scope policy allowlists six services for auto-approval (`cold-storage, engineering, it, manufacturing, procurement, quality`); non-allowlisted services remain submittable and route to `PENDING_APPROVAL` with an audited scope reason.
4. **Inspector** shows: a **Pending approvals** panel with **Refresh**, **reason** substring filter, **sort** (`newest|oldest|severity`), and **min age** controls (uses `GET /v1/tickets?status=PENDING_APPROVAL&reason=…&min_age_seconds=…&sort=…&limit=50` with the current submitter/approver token; click row opens Inspector; calm empty/no-key states; refresh after approve/reject); status badge, expected vs actual route (inferred for `eval-<case>-…` tickets; "Custom ticket" otherwise), severity, confidence, reasoning, recommended action, cited SOPs, routing reason and age, **Evidence used** (bounded `triage_result.evidence` SOP metadata/snippets + duplicate/SLA counts; "No evidence snapshot recorded for this ticket." fallback for old tickets), safety block (`pii_masked`, `context_injection` labelled "Injection signals in context", `sop_version`, `in_scope`, routing/triage reason), audit timeline, raw JSON `<details>` toggle, **Open ticket by ID**, **Use in API tester**, **Download audit JSON** (client-side Blob of the existing `GET /v1/tickets/{id}` ticket + `audit_events`; no new endpoint). For `PENDING_APPROVAL`: a mandatory **"I reviewed the evidence and cited SOPs"** checkbox gates **Approve** (server also requires `reviewed_evidence: true`); **Reject** requires a non-empty reason (blocked client-side and enforced server-side); both use the approver token from the Keys panel and refresh ticket + audit trail on success.
5. **API tester** lists all seven endpoints (`GET /health`, `GET /metrics`, `POST /v1/tickets`, `GET /v1/tickets?status=PENDING_APPROVAL&limit=50`, `GET /v1/tickets/{id}`, `POST …/approve`, `POST …/reject`) with examples, editable path/body/Idempotency-Key, role-appropriate key from the Keys panel, approval body including `reviewed_evidence: true`, status + timing + formatted response; errors show server detail. `/metrics` renders as raw Prometheus text in a scrollable block.
6. **Keys panel** collapsed by default in the header: submitter key and per-user approver token from `APPROVER_TOKENS` in `sessionStorage` only; missing key opens the panel with a plain message; an explicit **Close** button and **Esc** dismiss the panel and return focus to the API keys button; served HTML never contains configured keys (offline check asserts this). The approver identity is resolved server-side from the token (`actor=approver:<name>`) and is not a caller-asserted header; it is static bearer authentication, not SSO/MFA/e-signature.
7. Offline checker Groups 17–18 check route registration, data injection without keys, all seven endpoints/tabs/no external assets, queue/attestation/evidence/export controls, report parser + UI controls, canonical service dropdown, and keys Close/Escape; Group 18 checks the `mcp_ro`/`MCP_DATABASE_URL` wiring. Playwright test `scripts/test_console.cjs` covers load/tabs, service dropdown + chip selection, keys Close/Escape, recorded case inspector, API tester all-endpoint listing + `/health` + `/metrics` + pending list + GET ticket, pending queue load/open + reason/sort/min-age controls, live composer submit + evidence section, approve attestation guard + token-resolved actor + audit export, reject-with-reason-guard + token-resolved actor, mobile 390×844 overflow, console/page errors, and screenshots. Evidence in `docs/console/` (8 PNGs, `test-run.log`, historical `test-run-r1.log`, `README.md`).
8. No new pip dependency or external network asset; existing offline checker green at **20/20 groups**; existing endpoints unchanged except the additive `GET /v1/tickets` list filters/sort/reason/age, per-user approver token auth, and mandatory approval attestation.

## Files

- `app/console.html` — single-file console (escaped bootstrap placeholder `__CONSOLE_BOOTSTRAP__`; all API data rendered through `esc()`).
- `app/main.py` — `GET /console` (`include_in_schema=False`, no auth dependency), `GET /v1/tickets` list endpoint with filters/sort, `ApproveRequest` attestation, `_load_latest_eval_report()`.
- `app/auth.py` — `APPROVER_TOKENS` parsing, `get_current_principal`, `require_approver`.
- `app/scope.py` — deterministic service allowlist and admin deny patterns.
- `workers/triage_worker.py` — bounded `triage_result.evidence` snapshot and worker heartbeat.
- `scripts/check_triage.py` — Group 17/18 (and R2 Groups 19/20) offline checks.
- `scripts/test_console.cjs` — Playwright test-time flow (not a runtime dependency).
- `docs/console/` — screenshots, test-run logs, notes; `README.md` quickstart updated.
- `PRODUCT.md` — durable product truth recorded during the design pass.

## Security / Boundaries

- Never embed real API keys in HTML; keys stay in browser `sessionStorage`; offline checker verifies configured env keys are absent from served HTML.
- Console calls existing auth-protected endpoints exactly as documented; no bypass routes, no direct DB; bootstrap JSON escapes `</` as `<\/`.
- Approver tokens are per-user static bearer secrets configured in `APPROVER_TOKENS`; the server resolves the token to a configured actor name. Token possession authenticates as that name but is not SSO, MFA, or an e-signature; tokens can be shared and rotation is manual.
- Approval requires `reviewed_evidence: true`; the checkbox is a deliberate acknowledgment, not a cryptographic signature.
- Read-only injection of repo fixtures (`evals/golden_cases.json`, latest report); browser never auto-runs the 20-case eval.
- `/console` is an unauthenticated local demo page; public hosting requires an external access gate (documented as not implemented).
- Playwright is test-time only; `CHROME_PATH`/Playwright install is host tooling, not a project dependency.

## Verification (2026-12-18)

- Offline: `docker compose run --rm --no-deps -T api python scripts/check_triage.py` → **20/20 groups pass**, including:
  - Group 17: `GET /console` registered outside schema with no auth dependency; handler injects golden cases + report and never embeds configured keys; all 7 API endpoints listed, 3 tabs, `sessionStorage` only, no external assets; latest report parsed (`run_report_10.md`, 20 rows, 5 metrics), queue/attestation/evidence/export controls present, service dropdown has exactly the 10 canonical options, keys Close/Escape present, stale actor-header auth artifacts absent.
  - Group 18: MCP tools use `MCP_DATABASE_URL`; `mcp_ro` setup grants SELECT only on `sop_chunks`/`tickets`.
  - Groups 19–20: deterministic scope policy and worker heartbeat/Prometheus alert wiring.
- Playwright final run (`docs/console/test-run.log`):
  - 20 case rows / 4 group headers, `run_report_10.md` summary (20/20 schema; 4/4 injection; 20/20 HITL; 16/16 citation);
  - service name is a `SELECT` with 10 canonical options; freezer chip selects `cold-storage`, routine chip selects `quality`;
  - submitter key + approver token saved to `sessionStorage` (not served HTML), no actor-id field/storage; **Close** and **Esc** dismiss the panel and return focus to the toggle;
  - `/health` 200 with worker status, `/metrics` 200 with `triage_duration_seconds`; API tester pending list 200;
  - pending queue loaded, reason/sort/min-age controls present and usable, listed `8fe8b322-…`; row opened it in the Inspector;
  - live composer submit `1cef4647-d81e-42e4-a543-7d6f69ae6a93` routed `AUTO_APPROVED` in 6 s and showed Evidence used;
  - approve guard blocked without attestation, then `8fe8b322-ec99-403b-b6f8-6dae24229afc`: `PENDING_APPROVAL → EXECUTED`, audit events +1, actor `approver:Priya` with `review_attestation.reviewed_evidence=true`;
  - reject `049b3b2f-b341-4159-8bf0-079233110d7e`: empty reason blocked, then `PENDING_APPROVAL → REJECTED` audited with actor `approver:Priya`;
  - audit export `ticket-8fe8b322-ec99-403b-b6f8-6dae24229afc.json`: valid JSON with ticket + 6 audit events;
  - API tester `GET /v1/tickets/{id}` 200;
  - mobile 390×844: no page-level horizontal overflow;
  - 0 console/page errors.
- Test-time DB side effects: created live ticket `1cef4647-…` and transitioned pending test tickets `8fe8b322-…` → `EXECUTED`, `049b3b2f-…` → `REJECTED`.

## Done Check

- [x] Offline checker all groups pass (20/20).
- [x] `curl -s localhost:8000/console` returns HTML with bootstrap injected; no page errors in browser.
- [x] Playwright desktop + mobile screenshots, tab switch, case → inspector, API tester `/health` + `/metrics` + pending list + GET ticket, pending queue open/filter/sort/min-age, live submit, attestation-guarded Approve → `EXECUTED` + audit row + token-resolved actor, Reject with reason guard → `REJECTED` + token-resolved actor, audit JSON download.
- [x] Code, checks, spec, screenshots, run logs, and README pointers committed.
