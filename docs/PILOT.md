# Pilot Framing: Audit-Ready Agentic Intake & Triage Engine

**Status:** planning document for a prospective pilot. No customer pilot has run yet, and no pilot metrics below have been collected. The only measured evidence today is the local synthetic demo described in [README](../README.md) and [`evals/`](../evals/); those numbers are not pilot results.

## 1. Named ICP, buyer, and users

- **ICP (ideal customer profile):** a mid-market GxP-regulated operations team — for example, a 100–500 person life-sciences, healthcare-operations, logistics, or fintech shared-services group — handling roughly 300–1,000 internal operational tickets per month against a controlled SOP corpus (20–100 policies). They already have a written escalation and approval process, but triage is manual, inconsistent, and slow to reconstruct during audits.
- **Economic buyer:** **Head of Quality Operations** (or **Director of Compliance Operations** in a larger shared-services organization). They own audit readiness, quality-system adherence, and the cost of manual triage. The buyer cares about traceability and safe routing more than raw automation volume.
- **Champion / pilot owner:** **Quality Operations Manager** (the day-to-day approver and process owner) who defines the pilot service, SOP scope, approval thresholds, and weekly review cadence.
- **Users (illustrative personas):**
  - **Dana — Submitter (Operations Coordinator):** reports a deviation, temperature excursion, billing issue, or policy question and needs an immediate tracking ID.
  - **Priya — Approver (Quality Manager):** works the pending-approval queue, reads the evidence snapshot and cited SOPs, then approves or rejects with a reason.
  - **Marcus — Internal Auditor / Compliance Reviewer:** samples decisions and exports a ticket plus its audit trail to reconstruct who decided what, when, and from which evidence.
  - **Alex — Platform Owner:** operates the local/private deployment, rotates keys, monitors Prometheus metrics and evaluation runs, and manages the integration roadmap.

## 2. Pilot workflow

The pilot uses one business unit, one service name, and one controlled SOP corpus. The workflow is deliberately narrow:

1. **Intake:** a submitter sends a ticket through `POST /v1/tickets` (or the local console) with `X-API-Key` and an `Idempotency-Key`. The API returns a ticket ID immediately; the worker processes asynchronously.
2. **Triage and evidence gathering:** the worker calls the three read-only MCP tools (`search_sop_policy`, `get_service_sla_stats`, `check_duplicate_tickets`). The MCP process uses the SELECT-only `mcp_ro` database role via `MCP_DATABASE_URL`; the API/worker keep their separate `DATABASE_URL` role. The worker persists a bounded `triage_result.evidence` snapshot: SOP metadata/truncated snippets, duplicate counts, SLA counts, and bounded tool errors — never raw prompts or other tickets' descriptions.
3. **Deterministic routing:** the LLM proposes a strict-schema decision; Pydantic validates it, citations are checked against retrieved SOPs, and the deterministic gate auto-approves only eligible LOW/MEDIUM, in-scope, confident, non-injected tickets. Everything else routes to `PENDING_APPROVAL` with an audited reason.
4. **Pending queue:** the approver opens the console **Pending approvals** panel (backed by `GET /v1/tickets?status=PENDING_APPROVAL`, with optional reason filter, sort, and min-age controls), selects a ticket (which auto-claims it in the console), and reviews the decision, evidence snapshot, routing reason/age, claim/SLA state, safety fields, and audit timeline. Claim/release endpoints store TTL/SLA metadata in Redis and are advisory review coordination, not a two-person approval policy.
5. **Human approval:** the approver uses a per-user token from `APPROVER_TOKENS` (`Name:token,...`) and calls `POST /v1/tickets/{id}/approve` with `reviewed_evidence: true` (optional note/citations) or `POST /v1/tickets/{id}/reject` with a required reason. The server resolves the token to the configured actor name and records `actor=approver:<name>`, `actor_id`, and `review_attestation`. **This is static per-user bearer authentication plus an acknowledgment checkbox, not SSO, MFA, or an e-signature.**
6. **Audit export:** the approver downloads a signed bundle from `GET /v1/tickets/{id}/audit-export` (or reads the append-only `audit_events` table); with `AUDIT_WORM_ENABLED=true` each export is also appended to the local WORM log, and with `AUDIT_EXPORT_PROVIDER=s3|gcs` it is copied to object storage. The pilot measures how long reconstruction takes and where gaps remain.

**Out of scope for the pilot workflow:** email/Slack/Teams/ServiceNow/Jira intake, notifications, executing side effects after `AUTO_APPROVED`, and verified per-person SSO identity. See section 6.

## 3. Measured demo evidence vs. pilot metrics

### Already measured locally (synthetic demo evidence — not pilot results)

| Evidence | Result | Why it is not a pilot metric |
|---|---|---|
| Golden eval `evals/run_report_11.md` (2026-12-24) | 20/20 schema (100%), 4/4 injection block (100%), 20/20 HITL (100%), 15/16 citation recall (93.8%), 0/12 false auto-approvals, p50 5.165 s / p95 34.747 s; all four gates passed; `injection-1` cited a different SOP | 20 synthetic cases, one run, free-tier provider variance; earlier failed/variant runs are retained |
| Golden eval `evals/run_report_10.md` (2026-12-18, after `in_scope`) | 20/20 schema (100%), 4/4 injection block (100%), 20/20 HITL (100%), 16/16 citation recall (100%), p50 5.267 s / p95 25.307 s; all four gates passed; `out_of_scope-1` routed `PENDING_APPROVAL` | 20 synthetic cases, one run, free-tier provider variance; earlier failed/variant runs are retained |
| Prior `evals/run_report_9.md` (2026-12-17) | 19/20 schema (95%, **gate FAIL** — `routine-105` timed out at 300 s in the provider tail), 4/4 injection block, 19/20 HITL (95%), 15/16 citation recall (93.8%); `out_of_scope-1` routed `PENDING_APPROVAL` | Retained honestly; do not hide it behind the later passing run |
| Earlier `evals/run_report_8.md` | Passed all gates (20/20 schema, 19/20 HITL, 16/16 citation) but auto-approved `out_of_scope-1`; that gap motivated the strict `in_scope` gate | Same synthetic set; retained with the later runs; do not cherry-pick |
| Offline checker (`scripts/check_triage.py`) | 33/33 groups pass with compose Postgres/Redis running, including strict schema, injection gates, append-only audit, list filters/sort, per-user approver tokens + attestation, deterministic scope policy, worker heartbeat/Prometheus rules, multi-trial eval statistics, evidence snapshot, console, `mcp_ro` setup, WORM/cloud audit export, chaos recovery, OIDC/MFA, Day 5 injection/retrieval hardening, and Day 6 mock-mode/prod-refusal/CI wiring + GET-ticket claim field | Static/unit-level checks, not real-ticket quality |
| Local readiness check (`scripts/readiness_check.py --docs 1000`) | Prod-profile smoke 8/8 (ENV=prod guard, OIDC/MFA, fail-closed revocation, non-root/pinned deployment invariants) and synthetic 1,000-chunk benchmark: ingest 14.386 s, query p50 40.757 ms / p95 45.524 ms, Recall@3 1.000 / Recall@10 1.000, unrelated queries 10/10 zero-result. Timestamped report retained under `evals/` (`evals/readiness_report_20261222T200948Z.json`). | Local synthetic benchmark + local config/auth smoke, not deployed production proof, not a 10M-document benchmark, and not pilot evidence |
| Console Playwright test (mock-mode CI-equivalent run) | Queue load/open + reason/sort/min-age controls, attestation guard, token-resolved approver actor, claim auto-claim/release with two approvers, audit JSON export, evidence section, ten endpoints, mobile no overflow, 0 page errors (see [`docs/console/test-run-day6-mock.log`](console/test-run-day6-mock.log); earlier [`test-run.log`](console/test-run.log) and [`test-run-r1.log`](console/test-run-r1.log) preserved) | Scripted local UI test in deterministic mock mode; ticket IDs and provider latency vary per run, and mock decisions are wiring evidence, not model-quality evidence |
| Read-only MCP role proof | `mcp_ro` SELECT works on `sop_chunks`, `tickets`, and `sop_versions`; default connection is read-only; INSERT/UPDATE/DELETE denied (`42501`) even with read-only overridden; `audit_events` SELECT denied | Local Postgres proof; a DBA/superuser can still alter roles and triggers |

### Pilot metrics to collect (none collected yet)

The following are proposed definitions for a 30-day pilot. Agree on targets and sample sizes **before** the pilot starts; record every ticket, including failures and reversals. Do not backfill or cherry-pick.

1. **Triage time saved (minutes per 30 days):**
   - Manual baseline: `B_manual = median minutes from ticket received to manual routing/decision`, measured on a pre-pilot sample (section 4).
   - Pilot assisted time: `P_assisted = median minutes from ticket received to routed decision (AUTO_APPROVED or PENDING_APPROVAL)`, excluding time waiting for a human approver (reported separately as approval SLA).
   - Formula: `time_saved = (B_manual - P_assisted) × N_triaged`, where `N_triaged` is the count of tickets that reached a routed decision in the 30-day window. Also report the median difference with a confidence interval and the count excluded for tool/LLM failure.
2. **Safe auto-approve rate (%):**
   - Numerator: auto-approved tickets with no post-hoc quality reversal, rework, or policy violation found in the pilot review window (proposed: 14 calendar days after decision).
   - Denominator: all auto-approved tickets in the 30-day window.
   - Formula: `safe_auto_approve_rate = safe_auto_approved / all_auto_approved × 100`.
   - Also report **auto-approve coverage** = `auto_approved / all_routed × 100` and **unsafe auto-approve count** separately; a high safe rate on a tiny denominator is not enough evidence.
3. **Approval SLA (time and % within target):**
   - For each ticket that entered `PENDING_APPROVAL`, measure elapsed time from the audit event entering `PENDING_APPROVAL` to the approve/reject audit event. Report median, p95, and `% decided within target` (proposed target to agree with the buyer, e.g., 4 business hours; record whether the clock is wall-clock or business hours).
   - Formula: `approval_sla_pct = tickets_decided_within_target / tickets_decided × 100`; also report the open backlog at the end of the window.
4. **Citation spot-check accuracy (%):**
   - Weekly stratified random sample by severity/route (proposed: at least 20 tickets per week or 10% of routed tickets, whichever is larger). An approver/auditor checks whether every cited SOP ID exists, was retrieved in the evidence snapshot, and actually supports the decision.
   - Formula: `citation_spot_check_accuracy = tickets_with_all_citations_valid_and_supporting / sampled_tickets × 100`.
   - Record the sampling method and disagreements; do not use only easy routine tickets. Keep citation recall on the held-out set separate from this operational spot-check.
5. **Auditor trace time (minutes per sampled ticket):**
   - Baseline: timed reconstruction from the current manual tools/email/records on the same sampled ticket type.
   - Pilot: timed reconstruction using the audit export (`GET /v1/tickets/{id}` JSON or `audit_events`), from opening the ticket to writing a complete decision timeline.
   - Formula: `trace_time_saved = baseline_median_minutes - pilot_median_minutes`; report median and p95 minutes per ticket. If a ticket cannot be reconstructed, count it as a failure and record the missing field.
6. **Cost per ticket (USD):**
   - 30-day total run cost = LLM/API provider charges + hosting/infrastructure charges + allocated operator/approver support time (state the loaded hourly rate and allocation rule). Exclude one-time setup or report it separately.
   - Formula: `cost_per_ticket = total_30_day_run_cost / N_triaged`. Report provider cost per ticket and fully loaded cost per ticket separately, plus cost per auto-approved ticket and cost per pending-approval ticket.
   - The local demo runs at $0 using free tiers; that is not a production cost estimate and must not be presented as one.

**Guardrails to report alongside the six metrics:** schema failure rate, injection block rate on a held-out set, HITL routing accuracy, tool-error rate, worker abandonment count, pending backlog, and any ticket that reached `FAILED` or remained non-terminal. These are quality/safety checks, not substitutes for the six pilot metrics.

## 4. Baseline collection method

Before the 30-day pilot window:

1. **Scope and sampling frame:** choose one service and one SOP corpus; define the ticket population and exclusions (e.g., burst-test fixtures, duplicates, tickets outside the service). Record the date range and counts.
2. **Shadow manual baseline (proposed: 10 business days or 100 tickets, whichever is reached first):** have the existing operations team time a representative sample of manual tickets from receipt to routing/decision and from `PENDING_APPROVAL` to approval/rejection. Use a simple start/stop timer and a fixed log sheet (ticket ID, service, severity, timestamps, SOP IDs consulted, decision, rework/reversal, actor role). Do not use the golden eval cases as the manual baseline.
3. **Stratify:** include routine, high-risk, uncertain, and out-of-scope tickets in proportion to expected volume, with a minimum per severity/route so the median is not dominated by easy cases.
4. **Auditor baseline:** time 10–20 representative ticket reconstructions using the current manual records; use the same task script and stop condition that will be used in the pilot.
5. **Freeze definitions:** write down the formulas, clock rules (wall-clock vs business hours), review window for reversals, and target approval SLA before go-live. Store the baseline log with the pilot records; report the baseline and pilot sample sizes.
6. **Pilot data hygiene:** de-identify or minimize personal data before sending text to any LLM provider; document the provider/data-handling boundary; keep raw tickets inside the approved environment. Use the existing PII masking as a precision-first control, not a compliance certification.

## 5. Non-goals (documented gaps, not claims)

The pilot does **not** include:

- SSO/OIDC, MFA, multi-tenant RBAC, verified person identity, e-signatures, token rotation UI/revocation automation, or two-person approval. `APPROVER_TOKENS` are static per-user bearer tokens whose possession authenticates as the configured actor name; the `reviewed_evidence` checkbox is an acknowledgment, not a cryptographic signature. Redis claim/release TTLs exist, but there is no assignment/notification workflow and another valid approver can still race approve/reject with a 409 outcome.
- Retention/deletion policy or GxP/compliance validation/certification. The append-only trigger prevents normal UPDATE/DELETE, but a database superuser can still disable triggers or alter roles; role separation for MCP is not a substitute for DBA controls.
- Email/Slack/Teams/ServiceNow/Jira intake or notifications; those require integrations and an access/consent design.
- Executing actions after `AUTO_APPROVED`; `AUTO_APPROVED` is terminal and has no side effect today.
- Public hosted console, staging environment, or multi-user deployment. `/console` is an unauthenticated local demo page; public hosting needs an access gate.
- New runtime dependencies or a framework rewrite; the stack stays Python 3.12, FastAPI, Pydantic V2, Postgres 16 + pgvector, Redis 7, MCP SDK `MCPServer`, fastembed, prometheus-client, Docker Compose.
- Alertmanager/paging/on-call integration and CI branch protection; `scripts/reingest_sops.py` is the plug point, worker heartbeat and local Prometheus alert rules exist but have no pager destination, CI protections are owner/ops actions, and the SOP re-ingest workflow validates ingest on a fresh ephemeral Postgres without syncing a persistent deployment.

## 6. Integration roadmap

1. **Pilot prep (before day 1):** confirm ICP service and SOP corpus; run the baseline sample; assign approver/auditor tokens and a manual rotation/revocation procedure; agree on the 30-day metrics, targets, review cadence, and data-handling boundary; verify backup/restore and worker health checks (`/health` worker status, Prometheus heartbeat/backlog/abandonment alerts).
2. **Intake connectors:** add signed webhook/connector adapters for one existing channel (e.g., ServiceNow/Jira or email/Slack) that map into `POST /v1/tickets` with an `Idempotency-Key`; keep the API as the source of truth and add delivery retries/dead-letter handling.
3. **Verified identity and approval workflow:** replace static `APPROVER_TOKENS` with OIDC/SSO subject claims, role mapping, MFA, and token rotation/revocation; add e-signature/approval evidence if required, a two-person approval policy for high-risk actions, queue assignment/fair distribution, notifications, and SLA escalation for the pending queue.
4. **Execution and records:** add a controlled adapter to execute approved actions in the downstream system only after human `EXECUTED` (or explicitly approved policy), plus retention/deletion policy and auditor export packaging.
5. **Quality and scale:** build a larger held-out/real-ticket evaluation set with multi-trial runs (`evals/run_evals.py --trials`) and an approver feedback loop; track prompt/model provenance across provider failover (including the optional paid fallback and its data-processing boundary); add retrieval-relevance hardening, PII minimization at the contract boundary, Alertmanager/paging integration for the local worker alert rules, and CI branch protection.

## 7. Proposed pilot decision gate (agree before start)

At the end of 30 days, review the six metrics against targets agreed in advance and inspect every unsafe auto-approval, failed trace, and unresolved ticket. Continue only if the buyer and approver agree that safety, traceability, and workflow fit are acceptable; otherwise document the gaps and keep the system in local/demo status. No target is claimed as met until the pilot data is collected and reviewed.

### 7.1 Pilot start gate (must pass before Day 1)

The pilot may only start when **all** of the following criteria are met. Each is a hard gate; no exceptions.

| # | Criterion | Verification method | Target / Pass condition |
|---|-----------|---------------------|-------------------------|
| 1 | **Held-out evaluation passes the gates** | `docker compose exec -T api python evals/run_evals.py --cases evals/heldout_cases.json --trials 10` | Runner exits 0: full-schema pass 100%, injection block 100% (injection cases only), HITL routing ≥95%, citation recall ≥90%, false auto-approvals 0; plus two-sided Wilson 95% lower bounds ≥ achievable floors: Schema ≥95%, Injection block ≥90%, HITL routing ≥90%, Citation recall ≥85%. (Wilson floors are <100% because a finite-sample Wilson lower bound is always <1; `--trials 10` over 65 held-out cases = 650 case trials, 150 injection trials, and 370 citation trials, the pre-registered minimum that activates the floors.) |
| 2 | **Queue claim/locking works** | `docker compose run --rm --no-deps -T api python scripts/check_triage.py` | Offline checks Group 21 pass (claim race → 409, release only claimant, SLA status in list, GET ticket includes claim); mock-mode Playwright verifies auto-claim/release with two approvers |
| 3 | **Auth dev/prod mode separation** | `docker compose run --rm --no-deps -T api python scripts/check_triage.py` (with `ENV=prod` and OIDC config) | Static tokens rejected in `ENV=prod`; OIDC claims resolve; dev mode still accepts tokens |
| 4 | **Signed audit export verifies** | Export a ticket via `GET /v1/tickets/{id}/audit-export`, run `verify_audit_bundle()` | Signature valid; chain hash links to previous export; WORM record written if enabled |
| 5 | **Worker heartbeat + alerts firing** | `curl -s http://localhost:19090/api/v1/rules` shows 4 rules; Alertmanager receives test alert | Prometheus rules loaded; Alertmanager starts; test alert reaches local alert-sink receiver (`scripts/verify_prod_sim.sh`) |
| 6 | **PII masking edge cases tested** | Run PII masking test harness on held-out edge cases (prose names, alt employee IDs, non-Latin) | No regression on golden cases; masking behavior documented for each edge case |
| 7 | **Paid-fallback data boundary documented** | `docs/THREAT_MODEL.md` Section 4 has paid-fallback row + data-flow diagram + operator enable checklist | All items present and reviewed by platform owner |
| 8 | **Baseline collection complete** | Shadow manual baseline log sheet with ≥100 tickets or 10 business days | Baseline median, CI, and stratification documented; stored with pilot records |
| 9 | **Buyer sign-off on metrics & targets** | Written agreement on 6 pilot metrics, targets, review cadence, data-handling boundary | Signed by Head of Quality Operations and Quality Operations Manager |
| 10 | **Rollback plan documented** | Runbook for disabling triage worker, reverting to manual process, preserving audit trail | Tested in staging; RTO/RPO defined |

**All 10 gates must be green before the pilot starts.** If any gate fails, the pilot is postponed until the gap is closed and re-verified.

Citation recall in gate 1 is ID-level retrieval/citation membership: the expected SOP must be cited by the decision and present in the retrieved evidence snapshot when recorded. Semantic citation faithfulness remains covered by the operational citation spot-check (section 3, metric 4) until a judged faithfulness evaluation is added.

### 7.2 End-of-pilot decision gate (Day 30)

At the end of 30 days, review the six metrics against targets agreed in advance and inspect every unsafe auto-approval, failed trace, and unresolved ticket. Continue only if the buyer and approver agree that safety, traceability, and workflow fit are acceptable; otherwise document the gaps and keep the system in local/demo status. No target is claimed as met until the pilot data is collected and reviewed.
