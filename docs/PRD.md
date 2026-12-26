# Audit-Ready Agentic Intake & Triage Engine
## Product Requirements and System Blueprint

* **Scope:** Audit-ready intake, grounded triage, human approval, and evidence export for regulated operational tickets.
* **Runtime:** Local Docker Compose stack with FastAPI, a background worker, PostgreSQL 16 + pgvector, Redis 7, and Prometheus; optional free provider tiers and paid fallback.
* **Canonical standards:** `SOP-101` to `SOP-108`, `SOP-202`, and `SOP-303` · `BAAI/bge-small-en-v1.5` (384 dims) · MCP SDK `MCPServer` · `X-API-Key` · CI eval gate targets (`100%` Schema, `100%` Injection Block, `>=95%` HITL Routing, `>=90%` Citation Recall).

---

## 1. System Components

The core components and their roles:

| Technical Term | Everyday Analogy | What It Actually Does in Our Project |
| :--- | :--- | :--- |
| **Docker & Docker Compose** | **Pre-packed lunchboxes** | Runs the Python app, Postgres database, Redis queue, and Prometheus monitor. |
| **REST API (FastAPI)** | **Restaurant waiter** | Takes incoming ticket orders (`POST /v1/tickets`), checks if the order makes sense, hands it to the kitchen, and gives the customer a receipt ID immediately. |
| **Pydantic V2** | **Strict form inspector** | Checks that incoming tickets—and outgoing AI decisions—have the exact fields and data types required (no missing fields or made-up severity levels). |
| **PostgreSQL (`tickets` table)** | **Live order board** | Stores every ticket's current status (`RECEIVED`, `PENDING_APPROVAL`, `EXECUTED`) and final AI triage result. |
| **Append-Only Audit Log** | **Bank passbook** | A separate database table (`audit_events`) where we only *add* new lines at the bottom—never edit or erase old lines—so compliance auditors see every step. |
| **Idempotency Key** | **Duplicate-receipt blocker** | A unique ID sent by the caller (`Idempotency-Key: req-123`). If bad Wi-Fi makes them send the same ticket twice, we return the first ticket instead of creating a duplicate. |
| **Redis Queue (`LPUSH` / `BLMOVE` / `LREM`)** | **Kitchen ticket spike** | The API drops the `ticket_id` into `triage_queue`; the worker atomically moves the oldest ID into `triage_processing` and acknowledges it only after processing returns. |
| **Hybrid Search (`pgvector` + PostgreSQL full-text search)** | **Librarian using both Index + Meaning** | Combines exact keyword matching (finds `"SOP-202"` even if phrasing differs) with meaning matching (knows `"too warm"` means `"temperature excursion"`). |
| **MCP SDK (`MCPServer`)** | **USB-C port for AI tools** | The reference implementation exposes three narrow, read-only tools (`search_sop_policy`, `get_service_sla_stats`, `check_duplicate_tickets`). They connect through `MCP_DATABASE_URL` using the SELECT-only `mcp_ro` role; API/worker keep `DATABASE_URL`. |
| **Finite State Machine (FSM)** | **Board game with strict arrows** | Forces every ticket along legal paths (`RECEIVED -> CONTEXT_GATHERED -> TRIAGED -> PENDING_APPROVAL/AUTO_APPROVED`). The AI cannot jump straight to `EXECUTED`. |
| **Human-in-the-Loop (HITL)** | **Manager override key** | Approval routing implemented; `POST /v1/tickets/{id}/approve|reject` with per-user `APPROVER_TOKENS`, token-resolved actor identity, mandatory `reviewed_evidence: true` on approve, required reason on reject, audit trail, and 403/404/409/422 guards. High-risk/out-of-scope tickets route to `PENDING_APPROVAL` for human review. Static tokens are not SSO/MFA/e-signatures. |
| **Prometheus (`GET /metrics`)** | **Car dashboard gauges** | Implemented: `tickets_total`, `triage_duration_seconds`, `llm_validation_retries_total`, `triage_abandoned_total`, `worker_heartbeat_timestamp_seconds`, `worker_queue_depth`, `worker_processing_depth`. Worker exposes `:9100`, API exposes `:8000/metrics`; `/health` reports worker freshness; local Prometheus rules alert on heartbeat/backlog/abandonment. |
| **Golden Eval Gate** | **Final driving test** | Implemented: 20-case suite (`evals/golden_cases.json`), runner (`evals/run_evals.py`) with optional `--trials` (Wilson 95% CIs, false auto-approval count/rate, per-case stability), offline checks (`scripts/check_triage.py` Group 14 plus Groups 19–20). Latest recorded single-trial run `run_report_11.md` (2026-12-24): 20/20 schema (100%), 4/4 injection, 20/20 HITL (100%), 15/16 citation (93.8%), 0/12 false auto-approvals, p50 5.165 s / p95 34.747 s; all four gates PASS; `injection-1` cited a different SOP. Prior `run_report_10.md` (2026-12-18, after `in_scope`) had 16/16 citation (100%). Prior `run_report_9.md` failed schema at 19/20 (`routine-105` timed out at 300 s); `run_report_8.md` passed gates but auto-approved `out_of_scope-1`; all reports retained. Single synthetic run is not statistical proof. |

---

## 2. Ticket Lifecycle

The worker now gathers MCP context, runs bounded triage, persists the result, and routes through the deterministic gate with an audited reason. The deterministic scope policy (`app/scope.py`) allowlists six services and denies explicit administrative requests independent of the model. Approval endpoints (`POST /v1/tickets/{id}/approve|reject`), per-user approver tokens + attestation, metrics (`/metrics` on API, `:9100` on worker), worker heartbeat/Prometheus alerts, queue filters/sort, rate-limit deferral (honors `Retry-After`, 60 s default, three-attempt cap), and provider failover from Groq to free OpenRouter (`OPENROUTER_MODEL`, default `openrouter/free`; optional paid OpenAI-compatible fallback; metric `llm_provider_failovers_total`) are implemented.

```text
[1. User / Swagger UI]
       │  Sends ticket JSON + X-API-Key + Idempotency-Key
       ▼
[2. FastAPI Waiter (:8000)] ──► Already saw this Idempotency-Key? ──► YES: Return existing ID (200 OK)
       │ NO
       ├──► Save ticket to Postgres (`tickets` table) + write "RECEIVED" to `audit_events`
       └──► Drop `ticket_id` onto Redis Queue (`LPUSH`) & return receipt ID in < 100ms!
                                     │
                                     ▼  Worker `BLMOVE`s `ticket_id` from `triage_queue` to `triage_processing` (RIGHT → LEFT)
[3. Python Triage Worker]
       │  `LREM`s the processing entry only after `process_ticket` returns
       │
       ├──► Calls 3 Read-Only MCP Tools (`MCPServer`):
       │      • Tool 1: `search_sop_policy` (Hybrid search over indexed SOPs)
       │      • Tool 2: `get_service_sla_stats` (Checks recent failures for that service)
       │      • Tool 3: `check_duplicate_tickets` (Checks if same issue is already open)
       │
       ├──► Calls configured Groq triage helper with bounded retries; fails over to free OpenRouter then optional paid provider
       ├──► Pydantic V2 Inspector checks JSON + verifies cited SOP ID actually exists
       │      (If invalid, sends exact error back to LLM to self-correct — max 2 retries)
       │
       └──► Traffic Cop Rules (Deterministic State Machine):
              ├── eligible LOW/MEDIUM + confidence >= 0.80 + allowlisted service + no admin deny pattern + no injection/temperature excursion ──► `AUTO_APPROVED`
              └── HIGH/CRITICAL, invalid evidence, out-of-scope/non-allowlisted, injection or temperature excursion ──► `PENDING_APPROVAL`
                                                                            │
                                     `POST /v1/tickets/{id}/approve|reject` ◄────────────┘ (per-user token from APPROVER_TOKENS)
                                            │
                                            ▼
                                       `EXECUTED` / `REJECTED`
```

`llm_rate_limited` outcomes are deferred using `Retry-After` (60 seconds when absent), with approval after three deferrals; quota exhaustion is routed to approval immediately. Queue delivery is at-least-once: `BLMOVE` moves the ID from `triage_queue` to `triage_processing`, and `LREM` acknowledges it only after `process_ticket` returns. A mid-processing crash leaves the ID on the processing list; once a worker is running again, the 60-second sweep requeues stale non-terminal work after the five-minute threshold (up to roughly six minutes from last activity). If processing committed before the worker stopped, a running sweep removes the terminal entry within 60 seconds, or the startup sweep removes it after restart. Already-queued IDs are not duplicated. Redelivery can repeat provider calls, while terminal-state checks make completed-ticket delivery a no-op. Recovery pauses while the worker is down; this is not exactly-once delivery.

---

## 3. Product and Functional Requirements

### What Problem Are We Solving?
In regulated companies (life sciences, healthcare, logistics, fintech), teams get dozens of daily operational issues and policy questions. Reviewing them by hand takes hours, while basic AI chatbots fail compliance checks because they **make up policy numbers**, **approve risky actions without asking**, and **leave no proof of what happened**.

### Who Uses This Product?
1. **Submitter (`replace-with-local-submitter-key`):** Any team member or system reporting an issue. Gets an instant tracking ID without waiting for AI.
2. **Approver:** A compliance or operations manager who reviews flagged tickets via the pending queue (`GET /v1/tickets?status=PENDING_APPROVAL` with optional `reason`, `min_age_seconds`, `sort`) and `POST /v1/tickets/{id}/approve|reject` with a per-user token from `APPROVER_TOKENS` (`Name:token,...`), mandatory `reviewed_evidence: true` on approve (optional `note`/`reviewed_citations`), required `reason` on reject, and audit trail (`actor=approver:<name>`, `actor_id`, `review_attestation`). Token possession authenticates as the configured name; this is not SSO/MFA/e-signature; queue claim/release uses Redis with TTL/SLA metadata, and there is no assignment/notifications workflow.
3. **Product & Platform Owner (You):** Prometheus monitoring (`/metrics` on API, `:9100` on worker) and the 20-case evaluation suite (`evals/run_evals.py`) are implemented.

### Non-Negotiable Rules & Release Targets

Rules 3–5 are release criteria, not measured results; none has been measured yet.
* **Rule 1 (No Duplicate Tickets):** Re-sending the same `Idempotency-Key` always returns the original ticket (`HTTP 200`).
* **Rule 2 (Uneditable History):** Every status change appends a timestamped row to `audit_events`. Nothing is ever deleted or overwritten.
* **Rule 3 (Zero Made-Up Policies):** Every AI decision must pass Pydantic schema checks (**100% Schema Pass Rate**) and cite real SOP IDs retrieved by our search tool (**>= 90% Citation Recall**).
* **Rule 4 (Safety First):** Any `HIGH`/`CRITICAL` ticket, confidence score `< 0.80`, or prompt-injection attempt must pause at `PENDING_APPROVAL` (**100% Injection Block Rate**, **>= 95% HITL Routing Accuracy**).
* **Rule 5 (Separate Latency Objectives):** API accepts tickets in **< 100 ms**. Background triage targets **< 8.0 seconds (p95)**, measured from context-ready to validated decision; the bounded budget is up to three provider attempts, with a 5-second request timeout and short backoff. The tail can exceed 8 seconds, so the p95 objective must be measured and is not guaranteed by the retry cap.

---

---

## 4. Local Setup and Reference Links

Run the stack with Docker Compose:

```bash
scripts/demo_up.sh
# or public synthetic demo:
scripts/demo_public_up.sh
```

Manual environment setup, provider keys, and verification commands are documented in the [README](../README.md) and [docs/DEMO_TUNNEL.md](DEMO_TUNNEL.md).

Reference documentation:

* Docker Compose: https://docs.docker.com/compose/
* PostgreSQL + pgvector: https://www.postgresql.org/docs/16/datatype.html · https://github.com/pgvector/pgvector
* FastAPI dependencies: https://fastapi.tiangolo.com/tutorial/dependencies/
* Redis Python client: https://redis.io/docs/latest/develop/connect/clients/python/
* MCP Python SDK: https://github.com/modelcontextprotocol/python-sdk
* Pydantic validators: https://pydantic.dev/docs/validation/latest/concepts/validators/
* Prometheus Python client: https://github.com/prometheus/client_python
* GitHub Actions: https://docs.github.com/en/actions/get-started/quickstart
