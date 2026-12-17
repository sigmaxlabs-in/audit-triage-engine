# Refinement Sprint R1 — Credibility + Operator Workflow

- **Status:** Proposed; awaiting approval. No product code changed yet.
- **Baseline:** HEAD `51d405b`, working tree clean before this plan.
- **Goal:** Turn the current demo from “impressive prototype” into a credible pilot demo: close the strict-engineer's enforcement/honesty gaps and add the minimum operator workflow a PM expects — without overbuilding production infrastructure or adding runtime dependencies.

## What We Take Away From the Two Reviews

**Strict engineer / lazy senior dev**
- Security/truth hygiene: README leaks a literal approver key that matches local `.env`; console repeats the missing-key warning three times; README diagram says `FastMCP` while code uses `MCPServer`.
- Enforcement proof: `audit_events` is append-only only by application convention; `out_of_scope-1` can auto-approve because out-of-scope is inferred only from model-reported confidence; MCP “read-only” is code-level, not a DB role.
- Honesty: 19/20 pass followed a same-day 18/20 fail; 20 synthetic cases; p95 tail; injection regex; no per-tool audit; CI runs offline checks only; no worker liveness alert; no automatic SOP re-ingest.

**PM / product interviewer**
- Strong wedge: clear regulated-ops pain, trust rules, calm console, honest evidence.
- Missing operator workflow: no pending-approval queue (must paste UUID), no per-person approval identity, no notifications, no intake channels, no audit export, no evidence/passage view, `AUTO_APPROVED` has no execution action.
- Missing business proof: technical eval metrics but no baseline/outcome metrics (minutes saved/ticket, safe auto-approve %, approval SLA, auditor trace time, cost/ticket), no named ICP/buyer/pilot plan.
- Compliance/GTM blockers: synthetic-only evidence, no feedback loop, raw PII, shared keys, unauthenticated console, no SSO/RBAC/e-signature/retention, failover model variability, unclear “why not Jira/ServiceNow?” wedge.

## Sprint Success Criteria

By the end of the sprint, a reviewer can:
1. See no demo secrets in tracked docs; `.env.example` uses unmistakable placeholders.
2. Run `/console` and get one clear missing-key warning, not three.
3. See `MCPServer` and honest prototype/eval caveats on the README first screen.
4. Prove Postgres itself rejects `UPDATE`/`DELETE` on `audit_events`.
5. See an explicit `in_scope` field enforced by the deterministic gate; rerun the golden eval and record the honest result.
6. Open a **Pending approvals** queue in the console, open a ticket, see evidence used, approve/reject with an asserted approver name, and download audit JSON.
7. Read a short pilot/product doc defining ICP, buyer, pilot workflow, and 30-day metrics — with no invented results.

## Non-Goals (Do Not Build This Sprint)

- SSO/OAuth, multi-tenant RBAC, real verified person identity, e-signature, retention/deletion policy, GxP validation/compliance certification.
- Email/Slack/Teams/ServiceNow/Jira intake or notifications.
- Executing actions after `AUTO_APPROVED`.
- Public hosted console or multi-user deployment.
- New runtime dependencies; stay on Python 3.12, FastAPI, Pydantic V2, Postgres 16 + pgvector, Redis 7, MCP SDK `MCPServer`, fastembed, prometheus-client, Docker Compose.
- Hidden hand-waving: anything not fixed stays in README/PILOT as a documented gap/roadmap item.

## Ordered Tasks

### Phase 1 — Credibility Hygiene (Checkpoint 1 after Tasks 1–3)

**Task 1 — Secret hygiene and key rotation** (`S`)
- Deps: none
- Files: `README.md`, `.env.example`, local `.env` (untracked; rotate), docs mentioning literal demo keys
- Change: remove literal `app-key-999` / `sub-key-123` from tracked docs; replace with `$APPROVER_API_KEY` / `$SUBMITTER_API_KEY` or clear placeholders; rotate local `.env` keys and restart API; update any curl/console instructions to read keys from `.env`.
- Acceptance: `git grep -nE 'app-key-999|sub-key-123'` finds no tracked matches; `.env.example` values are clearly placeholders; local stack works with rotated keys; docs do not claim demo keys are real.
- Verify: `git grep`; compare tracked files against `.env` values; restart `api`; run offline checker and Playwright with new local keys.

**Task 2 — Console missing-key warning dedup** (`S`)
- Deps: none
- Files: `app/console.html`, `scripts/test_console.cjs`, `scripts/check_triage.py`, `docs/console/README.md`
- Change: when submitting with no key, show exactly one visible warning (keys panel) and focus the relevant key input; remove duplicate status banner/inline error for the same event. Keep Close/Escape behavior and sessionStorage-only keys.
- Acceptance: one visible warning on missing submitter/approver key; focus lands on key field; Close/Escape still work; Playwright asserts exactly one warning; offline Group 17 passes.
- Verify: `scripts/test_console.cjs`; `docker compose run --rm --no-deps -T api python scripts/check_triage.py`.

**Task 3 — README truth pass: diagram, first screen, eval caveats** (`S`)
- Deps: none (endpoint count updated again in Task 8)
- Files: `README.md` (and any README diagram copy if present)
- Change: change diagram label `FastMCP` → `MCPServer`; remove the confusing “target blueprint” mismatch note; top block states what it is, local console URL/screenshot, latest verified eval link, explicit “prototype, not production/compliance-certified”, and 20-case synthetic/single-run caveat; keep failed-run links.
- Acceptance: first screen is readable in ~10 seconds; no `FastMCP` implementation mismatch; links to `run_report_8.md` (updated to newest report after Task 6); no overstated claims.
- Verify: manual read; link check; `git grep -n FastMCP README.md` returns no implementation mismatch.

### Phase 2 — Trust Enforcement and Model Safety (Checkpoint 2 after Tasks 4–6)

**Task 4 — DB-enforced append-only audit log** (`M`)
- Deps: Task 1 (keys/restart hygiene)
- Files: `app/db.py`, `scripts/check_triage.py`, `README.md`
- Change: add Postgres trigger/function that rejects `UPDATE` and `DELETE` on `audit_events`; create idempotently in `init_db()` after any legacy `seq` backfill; add offline static check and live DB proof; document caveat that superuser can disable triggers and role separation is not yet implemented.
- Acceptance: `UPDATE audit_events ...` and `DELETE FROM audit_events ...` raise an exception; `INSERT` and `SELECT` still work; startup/migration succeeds; existing audit rows unchanged; offline checker passes.
- Verify: `docker compose exec -T db psql ...` in a rolled-back transaction showing update/delete failure; restart `api`; query `pg_trigger`; offline checker.

**Task 5 — Explicit `in_scope` field + deterministic gate** (`M`)
- Deps: none
- Files: `app/agent.py`, `scripts/check_triage.py`, `README.md` (gap note update)
- Change: add required `in_scope: bool` to strict `TriageDecision`; prompt instructs `false` when no retrieved SOP directly addresses the request (not tangential policy); deterministic `decide_next_state` routes `PENDING_APPROVAL` with an `out_of_scope` reason when `in_scope` is false; preserve all existing routing rules; update mock LLM fixtures in offline checks.
- Acceptance: schema rejects missing/non-bool `in_scope`; synthetic false decision routes to `PENDING_APPROVAL`; synthetic true safe case still can auto-approve; existing gate reasons/tests preserved; offline checker passes.
- Verify: offline checker; focused `decide_next_state` test; inspect JSON schema.

**Task 6 — Console `in_scope` display + honest golden eval rerun** (`M`)
- Deps: Task 5
- Files: `app/console.html`, `scripts/test_console.cjs`, `scripts/check_triage.py`, `README.md`, `docs/console/README.md`, `SPEC-demo-console.md`, `evals/run_report_9.md` (new)
- Change: show `in_scope` in Inspector safety fields; rerun 20-case golden eval and save `evals/run_report_9.md`; update docs to newest report honestly (pass or fail); if `out_of_scope-1` still fails, keep the failure and residual-risk note — do not cherry-pick or claim a pass.
- Acceptance: Inspector shows `in_scope`; offline Group 17 and Playwright pass; report recorded with exact metrics; README/docs link newest report and state its result accurately.
- Verify: `set -o pipefail; docker compose exec -T api python evals/run_evals.py | tee evals/run_report_9.md` (record exit code); offline checker; Playwright.

### Phase 3 — Operator Workflow (Checkpoint 3 after Tasks 7–11)

**Task 7 — Pending-approval list endpoint** (`M`)
- Deps: Task 4 (DB state), Task 6 (report links not required)
- Files: `app/main.py`, `scripts/check_triage.py`, `README.md`, `SPEC-demo-console.md`
- Change: add `GET /v1/tickets?status=PENDING_APPROVAL&limit=50` (auth any valid key; validate status and limit 1–100; newest first; return summary rows: ticket id, service, status, created_at, severity/category/confidence/in_scope when present); update endpoint count/docs from 6 to 7.
- Acceptance: approver/submitter key can list; invalid key rejected; invalid status/limit rejected; 404/405 not confused; empty list returns `count: 0`; offline checks updated; curl proof captured.
- Verify: curl with local keys; offline checker.

**Task 8 — Console Pending approvals queue + API tester 7th endpoint** (`M`)
- Deps: Task 7
- Files: `app/console.html`, `scripts/test_console.cjs`, `scripts/check_triage.py`, `README.md`, `SPEC-demo-console.md`, `docs/console/README.md`
- Change: add calm Pending approvals panel with Refresh; fetch list using current key; click row opens Inspector; empty/no-key states; refresh after approve/reject; add list endpoint to API tester (all 7 endpoints); update docs “six” → “seven”.
- Acceptance: Playwright creates pending ticket, finds it in queue, opens it, approves/rejects, queue updates; no key shows calm hint; mobile no overflow; 0 page/console errors; offline Group 17 passes.
- Verify: Playwright with existing test tickets or fresh pending ticket; offline checker; grep docs for stale “six endpoints”.

**Task 9 — Asserted approver identity capture** (`M`)
- Deps: Task 8 (console keys panel/API tester changes)
- Files: `app/main.py`, `app/console.html`, `scripts/test_console.cjs`, `scripts/check_triage.py`, `README.md`, `SPEC-demo-console.md`, `docs/console/README.md`
- Change: require trimmed non-empty `X-Actor-Id` header (max 64 chars) on approve/reject; 422 on missing/blank; record asserted identity in audit (`approver:<actor_id>` or equivalent, exact contract documented); console keys panel adds “Approver name” stored in `sessionStorage` and sent on approve/reject; API tester supports header; docs clearly state asserted identity, not SSO.
- Acceptance: missing/blank header → 422; valid header → 200 and audit row contains actor id; console sends name; curl/docs updated; offline + Playwright pass.
- Verify: curl missing vs valid header; query audit row; Playwright approve/reject with name; offline checker.

**Task 10 — Bounded evidence snapshot in `triage_result`** (`M`)
- Deps: Task 5 (so decision/evidence stay consistent)
- Files: `workers/triage_worker.py`, `app/agent.py` (only if context accessor needed), `scripts/check_triage.py`, `README.md`
- Change: persist a bounded `evidence` snapshot in `triage_result` from already-gathered MCP context: SOP hit IDs/scores + truncated SOP snippets, duplicate-ticket count, tool status/errors; do not persist raw prompt or other tickets' descriptions; keep JSON bounded and PII-safe.
- Acceptance: new triaged ticket has bounded `evidence`; older tickets without it still load; context-injection sanitization still applies; offline checks verify shape/truncation; no existing triage fields broken.
- Verify: submit live ticket; inspect `triage_result.evidence`; offline checker.

**Task 11 — Inspector evidence + audit JSON export** (`S/M`)
- Deps: Task 10
- Files: `app/console.html`, `scripts/test_console.cjs`, `scripts/check_triage.py`, `README.md`, `SPEC-demo-console.md`, `docs/console/README.md`
- Change: Inspector shows “Evidence used” (SOP hits/snippets + duplicate count) with graceful fallback for old tickets; add “Download audit JSON” button using existing `GET /v1/tickets/{id}` response (includes `audit_events`); no new endpoint.
- Acceptance: new ticket shows evidence; old ticket shows clear “No evidence snapshot recorded”; download produces valid JSON containing ticket + audit trail; Playwright checks evidence section and download; offline Group 17 passes.
- Verify: Playwright; offline checker; inspect downloaded file.

### Phase 4 — Product Framing (Checkpoint 4 after Task 12)

**Task 12 — Pilot/product framing doc** (`S`)
- Deps: Tasks 1–11 (so links/claims match final behavior)
- Files: `docs/PILOT.md` (new), `README.md`, `PRODUCT.md` (link only if useful)
- Change: write concise pilot doc: named ICP/buyer/users, pilot workflow (intake → pending queue → evidence → approval → audit export), 30-day metrics with formulas (triage time saved, safe auto-approve rate, approval SLA, citation spot-check, auditor trace time, cost/ticket), baseline collection method, non-goals, integration roadmap; link from README.
- Acceptance: no invented numbers; clear distinction between measured demo evidence and pilot metrics to collect; aligns with README prototype caveats.
- Verify: manual read; markdown links; final doc consistency grep.

### Stretch (Only If Core Tasks 1–12 Are Done and Verified)

**Task 13 — Dedicated read-only MCP Postgres role** (`M`)
- Deps: Task 4
- Files: `app/db.py`, `app/mcp_server.py` or connection helper, `.env.example`, local `.env`, `scripts/check_triage.py`, `README.md`
- Change: create/use `mcp_ro` login role with SELECT-only privileges on required tables via `MCP_DATABASE_URL`; verify writes are denied; keep API/worker role unchanged; document setup.
- Acceptance: MCP queries work through read-only role; INSERT/UPDATE/DELETE denied; offline check + live proof; docs updated. If not completed, leave in README roadmap — do not claim it exists.

## Deferred / Owner Actions (Document, Do Not Fake)

- Real SSO/RBAC/per-person verified identity, e-signature, retention/deletion, GxP/compliance validation.
- Email/Slack/Teams/ServiceNow/Jira intake and notifications.
- Execution side effect after `AUTO_APPROVED`.
- Prompt/model provenance recording across provider failover (needs `call_llm` metadata contract); document as roadmap.
- Larger held-out/real-ticket eval set and approver feedback loop; pilot plan defines collection.
- Branch protection on CI and worker liveness alerting (repo/admin/ops action); CI currently runs offline checks only.
- Automatic SOP re-ingest; broader PII minimization at contract boundary.

## Checkpoints and Final Gate

- **CP1 (Tasks 1–3):** secret grep clean; offline checker + Playwright pass; README truth pass reviewed. Commit.
- **CP2 (Tasks 4–6):** DB trigger live proof; `in_scope` gate tests; `run_report_9.md` recorded honestly; offline checker passes. Commit.
- **CP3 (Tasks 7–11):** list endpoint + console queue; asserted approver identity; evidence snapshot; export; offline + Playwright pass with 0 errors/mobile no overflow. Commit.
- **CP4 (Task 12):** PILOT doc + README links; final consistency check; commit.
- **Final verification commands:**
  - `docker compose run --rm --no-deps -T api python scripts/check_triage.py`
  - Playwright console flow (`scripts/test_console.cjs`) with current keys/test tickets
  - golden eval rerun (Task 6) with exit code preserved
  - live DB trigger proof (Task 4)
  - `git grep` for leaked keys and stale endpoint counts
  - `git status` clean after commits

## Risks / Notes

- Changing local `.env` keys requires restarting `api`; Playwright/test commands must use the rotated values.
- Trigger must be created after legacy `seq` backfill; otherwise migration could be blocked.
- `in_scope` may not change model behavior on `out_of_scope-1`; code path will be tested, and eval result reported honestly either way.
- Evidence snapshot must be bounded and must not persist raw other-ticket descriptions or raw prompts.
- Asserted `X-Actor-Id` is traceability, not authentication; docs must not call it SSO/verified identity.
- Golden eval provider quota/variance: record failures; do not rerun-until-pass and hide earlier reports.
