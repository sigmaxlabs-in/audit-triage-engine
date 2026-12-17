# Refinement Sprint R1 — Todo

- [x] **CP1 / Task 1 (S):** Secret hygiene — remove literal demo keys from tracked docs, rotate local `.env`, update README examples.
- [x] **Task 2 (S):** Console missing-key warning dedup — one visible warning, focus key input, Close/Escape intact.
- [x] **Task 3 (S):** README truth pass — `MCPServer` diagram, top summary/console/eval/prototype caveat.
- [x] **CP1 verify:** `git grep` secret check; offline checker; Playwright; commit.

- [x] **Task 4 (M):** DB append-only `audit_events` trigger + offline/live proof + docs caveat.
- [x] **Task 5 (M):** `TriageDecision.in_scope: bool` + prompt + deterministic `out_of_scope` gate + fixtures.
- [x] **Task 6 (M):** Console shows `in_scope`; rerun golden eval → `run_report_9.md`; update docs honestly.
- [x] **CP2 verify:** trigger live proof; `in_scope` tests; golden report recorded; offline checker; commit.

- [x] **Task 7 (M):** `GET /v1/tickets?status=PENDING_APPROVAL&limit=50` list endpoint + validation + docs 6→7 endpoints.
- [x] **Task 8 (M):** Console Pending approvals queue + API tester 7th endpoint + Playwright/docs.
- [x] **Task 9 (M):** Required asserted `X-Actor-Id` on approve/reject + console Approver name + audit + docs caveat.
- [x] **Task 10 (M):** Bounded `triage_result.evidence` snapshot (SOP hits/snippets, duplicate count, tool status).
- [x] **Task 11 (S/M):** Inspector Evidence used + Download audit JSON + Playwright/offline checks.
- [x] **CP3 verify:** offline checker; Playwright (queue/identity/evidence/export, 0 errors, mobile no overflow); commit.

- [x] **Task 12 (S):** `docs/PILOT.md` — ICP/buyer/users, pilot workflow, 30-day metrics formulas, baseline method, roadmap; link README.
- [x] **CP4 verify:** docs consistency, no invented results, final commands, commit.

- [x] **Stretch Task 13 (M):** Dedicated read-only MCP Postgres role (`mcp_ro` + `MCP_DATABASE_URL`) with denied-write proof; live proof captured (SELECT works; INSERT/UPDATE/DELETE denied `42501`; audit_events SELECT denied).
