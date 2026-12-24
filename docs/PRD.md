# Audit-Ready Agentic Intake & Triage Engine
## Zero-Jargon Beginner Build & Learn Handbook (Part 1 of 3: Strategy, Blueprint & Ubuntu Setup)

* **Who this is for:** A beginner builder who wants to code every line themselves—without hunting through dozens of dense external docs—so you can explain *how* and *why* the system works in interviews.
* **Daily Pace:** 28 Days @ 1 Hour/Day (15-min Plain-English Mini-Lesson -> 40-min Micro-Steps -> 5-min Check).
* **Cost:** **$0** (Runs 100% locally on Ubuntu/Linux using Docker + free Groq & OpenRouter API tiers).
* **Canonical Standards Locked:** `SOP-101` to `SOP-108`, `SOP-202`, and `SOP-303` · `BAAI/bge-small-en-v1.5` (384 dims) · MCP SDK `MCPServer` · `X-API-Key` · CI Eval Gate targets (`100%` Schema, `100%` Injection Block, `>=95%` HITL Routing, `>=90%` Citation Recall).

---

## 1. Plain-English Glossary (Every Technical Term Translated)

Before writing a single line of code, read this table once. Every "scary" engineering term in this project maps to an everyday tool you already understand:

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
| **MCP SDK (`MCPServer`)** | **USB-C port for AI tools** | The prototype exposes three narrow, read-only tools (`search_sop_policy`, `get_service_sla_stats`, `check_duplicate_tickets`). They connect through `MCP_DATABASE_URL` using the SELECT-only `mcp_ro` role; API/worker keep `DATABASE_URL`. |
| **Finite State Machine (FSM)** | **Board game with strict arrows** | Forces every ticket along legal paths (`RECEIVED -> CONTEXT_GATHERED -> TRIAGED -> PENDING_APPROVAL/AUTO_APPROVED`). The AI cannot jump straight to `EXECUTED`. |
| **Human-in-the-Loop (HITL)** | **Manager override key** | Approval routing implemented; `POST /v1/tickets/{id}/approve|reject` with per-user `APPROVER_TOKENS`, token-resolved actor identity, mandatory `reviewed_evidence: true` on approve, required reason on reject, audit trail, and 403/404/409/422 guards. High-risk/out-of-scope tickets route to `PENDING_APPROVAL` for human review. Static tokens are not SSO/MFA/e-signatures. |
| **Prometheus (`GET /metrics`)** | **Car dashboard gauges** | Implemented: `tickets_total`, `triage_duration_seconds`, `llm_validation_retries_total`, `triage_abandoned_total`, `worker_heartbeat_timestamp_seconds`, `worker_queue_depth`, `worker_processing_depth`. Worker exposes `:9100`, API exposes `:8000/metrics`; `/health` reports worker freshness; local Prometheus rules alert on heartbeat/backlog/abandonment. |
| **Golden Eval Gate** | **Final driving test** | Implemented: 20-case suite (`evals/golden_cases.json`), runner (`evals/run_evals.py`) with optional `--trials` (Wilson 95% CIs, false auto-approval count/rate, per-case stability), offline checks (`scripts/check_triage.py` Group 14 plus Groups 19–20). Latest recorded single-trial run `run_report_11.md` (2026-12-24): 20/20 schema (100%), 4/4 injection, 20/20 HITL (100%), 15/16 citation (93.8%), 0/12 false auto-approvals, p50 5.165 s / p95 34.747 s; all four gates PASS; `injection-1` cited a different SOP. Prior `run_report_10.md` (2026-12-18, after `in_scope`) had 16/16 citation (100%). Prior `run_report_9.md` failed schema at 19/20 (`routine-105` timed out at 300 s); `run_report_8.md` passed gates but auto-approved `out_of_scope-1`; all reports retained. Single synthetic run is not statistical proof. |

---

## 2. How a Ticket Moves Through Your System (Target Blueprint)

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

## 3. Product & Functional Blueprint (PRD + FRD in Plain English)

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

## 4. Ubuntu / Linux Zero-Cost Setup Guide (Do This Once Before Day 1)

Open your Ubuntu terminal (`Ctrl + Alt + T`) and run these three setup blocks:

### Step A: Install Git, Python Tools & Docker Engine
```bash
# 1. Update Ubuntu and install basic tools
sudo apt update && sudo apt install -y git curl ca-certificates python3 python3-pip python3-venv

# 2. Install Docker & Docker Compose
curl -fsSL https://get.docker.com -o get-docker.sh
sudo sh get-docker.sh
rm get-docker.sh

# 3. Allow your user to run Docker without typing 'sudo' every time
sudo usermod -aG docker $USER
# Tip: Log out of Ubuntu and log back in once so this group change applies everywhere!

# 4. Confirm everything installed cleanly
docker --version && docker compose version && python3 --version
```

### Step B: Get Your Two Free LLM API Keys ($0 Cost)
1. **Primary Fast LLM (Groq):** Go to `console.groq.com`, sign up for a free account, create an API key, and save it as `GROQ_API_KEY` (we will use `openai/gpt-oss-120b`; verify availability with `GET /openai/v1/models`). When using `response_format=json_object`, include “JSON” in the messages.
2. **Backup Provider (OpenRouter):** Create a free key at `openrouter.ai` and save it as `OPENROUTER_API_KEY`. When set, `call_llm` falls back to OpenRouter (`OPENROUTER_MODEL`, default `openrouter/free`) after any primary Groq failure. The primary call keeps the 5-second timeout; the fallback call uses `OPENROUTER_TIMEOUT_SECONDS` (default 20 s) because free OpenRouter models are slower. An optional paid OpenAI-compatible fallback (`PAID_LLM_API_URL`, `PAID_LLM_API_KEY`, `PAID_LLM_MODEL`, `PAID_LLM_TIMEOUT_SECONDS`) is tried only after both free providers fail and only when configured; when enabled, masked ticket/context data goes to that provider.

### Step C: Create Your Project Folder & Empty Files
```bash
# Create project folders
mkdir -p ~/projects/audit-triage-engine/{app,workers,docs/sops,evals,scripts}
cd ~/projects/audit-triage-engine
git init

# Create empty Python & config files (you will fill these in day by day)
touch docker-compose.yml Dockerfile requirements.txt .env .env.example README.md prometheus.yml
touch app/__init__.py app/main.py app/auth.py app/db.py app/queue.py app/rag.py app/mcp_server.py app/agent.py app/metrics.py
touch workers/__init__.py workers/triage_worker.py
touch evals/golden_cases.json evals/run_evals.py

# Tell Git never to upload your secret API keys
printf ".env
__pycache__/
*.pyc
.venv/
" > .gitignore

# Create your environment template
cat << 'EOF' > .env.example
DATABASE_URL=postgresql://postgres:postgres@db:5432/triage
REDIS_URL=redis://redis:6379/0
SUBMITTER_API_KEY=replace-with-local-submitter-key
APPROVER_TOKENS=Priya:replace-with-long-random-token,Sam:replace-with-another-long-random-token
GROQ_API_KEY=paste_your_groq_key_here
OPENROUTER_API_KEY=paste_your_openrouter_key_here
OPENROUTER_MODEL=openrouter/free
# Optional paid OpenAI-compatible fallback after Groq and free OpenRouter fail
# PAID_LLM_API_URL=https://api.openai.com/v1/chat/completions
# PAID_LLM_API_KEY=paste_your_paid_key_here
# PAID_LLM_MODEL=gpt-4.1-mini
# PAID_LLM_TIMEOUT_SECONDS=20
EOF

cp .env.example .env
```
*(Open `.env` in any text editor and paste your actual `GROQ_API_KEY` and `OPENROUTER_API_KEY`.)*

---

## 5. How to Use the Daily Roadmap (Part 2) Without Getting Stuck
1. **Zero External Doc Hunting:** Every day in Part 2 starts with a **15-Minute Plain-English Mini-Lesson** that teaches you the exact concept and Python syntax patterns right on the page.
2. **Write Every Line Yourself:** You will see exact function names, inputs, and step-by-step instructions—never copy-paste boilerplate—so you truly own the code.
3. **The 15-Minute Rule:** If you hit a Python error or Docker issue and cannot solve it in 15 minutes, stop guessing and ask for a targeted diagnosis of that exact error message.
* **All Plain-English Cheat Sheets:** https://nicnonac.com/guides/
* **Day 1 (Docker Compose):** https://docs.docker.com/compose/
* **Day 2 (Postgres & pgvector):** https://www.postgresql.org/docs/16/datatype.html · https://github.com/pgvector/pgvector
* **Day 3–4 (FastAPI Headers & Dependencies):** https://fastapi.tiangolo.com/tutorial/header-params/ · https://fastapi.tiangolo.com/tutorial/dependencies/
* **Day 5–7 (Redis Python Client):** https://redis.io/docs/latest/develop/connect/clients/python/
* **Day 8–11 (Hybrid RAG & Postgres FTS):** https://github.com/pgvector/pgvector-python · https://www.postgresql.org/docs/16/textsearch-controls.html
* **Day 12–14 (FastMCP & MCP Python SDK):** https://github.com/PrefectHQ/fastmcp · https://github.com/modelcontextprotocol/python-sdk
* **Day 15–18 (Pydantic V2 Validators):** https://pydantic.dev/docs/validation/latest/concepts/validators/
* **Day 19–21 (Prometheus Python Client):** https://github.com/prometheus/client_python
* **Day 22–28 (GitHub Actions CI & AWS AIF-C01):** https://docs.github.com/en/actions/get-started/quickstart · https://aws.amazon.com/certification/certified-ai-practitioner/
