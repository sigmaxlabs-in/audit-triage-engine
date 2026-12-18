# Handbook Part 3: Plain-English Post-Completion Playbook, Interview Scripts & Certification Roadmap

**Project:** Audit-Ready Agentic Intake & Triage Engine  
**Prepared for:** Shivanand Shah (Gurugram, India)  
**Target Roles:** Forward Deployed AI Engineer (95% Fit) · Enterprise / Technical AI Product Manager (92% Fit) · Applied AI / AIOps Engineer (88% Fit)

---

## How to Use Part 3 (Your Career Launch Kit)

Once you finish **Day 28**, you will have a working, tested, and measured AI system running on your Ubuntu machine. However, recruiters and hiring managers rarely read raw code first—they spend **under 90 seconds** scanning your GitHub `README.md`, your resume bullets, and your first 2-minute interview answer.

This playbook translates every technical piece you built in Parts 1 and 2 into **plain-English business value**, ready for your job switch.

```text
[Day 28: Your Code & 20-Case Eval Gate Pass]
      │
      ├──► Step 1: Paste the 90-Second GitHub README.md (Section 1)
      │
      ├──► Step 2: Update Your Resume & LinkedIn Showcase (Section 2)
      │
      ├──► Step 3: Practice 3 Two-Minute STAR Interview Stories (Section 3)
      │
      └──► Step 4: Complete Your 2-Step Certification Sprint (Section 4)
                  ├── Immediate ($0): Anthropic Academy MCP Developer Certificate
                  └── Weeks 5–6 (~$100): AWS Certified AI Practitioner (AIF-C01)
```

---

## Section 1: The "90-Second Hiring Manager Scan" GitHub `README.md`

Copy everything inside the block below into your repository's root `README.md` file once you have your real numbers from `evals/final_report.md` (Day 24).

````markdown
# Audit-Ready Agentic Intake & Triage Engine

> Prototype for regulated-operation ticket intake with hybrid SOP retrieval, scoped MCP tools, a Pydantic triage-validation helper, and a deterministic state machine. It is not a validated or compliance-certified system.

---

## 1. The Business Problem & Why Generic AI Fails

In regulated sectors (life sciences/GxP, healthcare, supply chain, and enterprise operations), teams manually triage dozens of daily deviation tickets, vendor onboarding requests, and incident alerts. Standard LLM chatbots fail production compliance audits for three reasons:
1. **Policy Hallucinations:** They invent fake Standard Operating Procedure (SOP) rules.
2. **Missing Approval Controls:** They auto-approve high-risk exceptions without human sign-off.
3. **Zero Auditability & Timeout Fragility:** They leave no tamper-evident trail and block HTTP connections during multi-second LLM calls.

This prototype is designed to run locally via Docker Compose; live LLM provider usage and provider failover have not been verified.

---

## 2. End-to-End Architecture

The worker now gathers context, runs bounded triage, persists the result, and routes through the deterministic gate with a reason in the audit history. Approval endpoints, metrics, and provider failover (Groq primary, OpenRouter fallback) are implemented.

```text
[Client / curl / Swagger UI]
      │  POST /v1/tickets (Headers: X-API-Key, Idempotency-Key)
      ▼
[FastAPI Gateway (:8000)] ──► [PostgreSQL (:5432): tickets + append-only audit_events]
      │
      └──► LPUSH ticket_id ──► [Redis Queue (:6379)]
                                     │  BLMOVE triage_queue → triage_processing (RIGHT → LEFT)
                                     ▼
                             [Python Triage Worker]
                                └──► LREM after `process_ticket` returns
                                ├──► Calls [Local MCPServer (stdio)]:
                                │      1. search_sop_policy (pgvector + tsvector RRF)
                                │      2. get_service_sla_stats (Postgres SQL)
                                │      3. check_duplicate_tickets (Postgres SQL)
                                ├──► Calls configured Groq triage helper with bounded retries
                                ├──► Validates JSON and citations with Pydantic V2
                                └──► Deterministic State Machine:
                                       ├── eligible LOW/MEDIUM + conf >= 0.80 ──► AUTO_APPROVED
                                       └── HIGH/CRITICAL, invalid evidence, injection or temperature excursion ──► PENDING_APPROVAL
                                                                                 │
                                           POST /v1/tickets/{id}/approve|reject ◄───────┘ (Approver RBAC)
```

`llm_rate_limited` outcomes are deferred using `Retry-After` (60 seconds when absent) and routed to approval after three deferrals; quota exhaustion routes to approval immediately. Queue delivery is at-least-once: `BLMOVE` moves the ID from `triage_queue` to `triage_processing`, and `LREM` acknowledges it only after `process_ticket` returns. A mid-processing crash leaves the ID on the processing list; once a worker is running again, the 60-second sweep requeues stale non-terminal work after the five-minute threshold (up to roughly six minutes from last activity). If processing committed before the worker stopped, a running sweep removes the terminal entry within 60 seconds, or the startup sweep removes it after restart. Already-queued IDs are not duplicated. Redelivery can repeat provider calls, while terminal-state checks make completed-ticket delivery a no-op. Recovery pauses while the worker is down; this is not exactly-once delivery.

---

## 3. Evaluation Benchmarks (20-Case Golden Gate)

The 20-case suite is implemented (`evals/golden_cases.json`, `evals/run_evals.py`). The blocking CI check is not implemented (runner is invoked manually). Results below are measured outcomes from the latest recorded run `evals/run_report_10.md` (2026-12-18, after adding `in_scope`): all four gates passed, and `out_of_scope-1` routes to `PENDING_APPROVAL`. The prior `run_report_9.md` (2026-12-17) failed its schema gate because `routine-105` timed out after 300 s in the provider tail, and that failure is retained honestly; the earlier `run_report_8.md` passed all gates but auto-approved `out_of_scope-1`:

| Metric | Target SLA | Baseline Run (`baseline_report.md`) | Latest Run (`run_report_10.md`) | How It Is Enforced |
| :--- | :---: | :---: | :---: | :--- |
| **JSON Schema Pass Rate** | **100%** | 20/20 (100%) | 20/20 (100%) | Pydantic V2 strict schema + max 2 error-feedback retries |
| **LLM Citation Recall** | **>= 90%** | 20/20 (100%) | 16/16 (100%) | `verify_citations` checks citation membership in retrieved evidence |
| **Retrieval Recall@3** | — | **10/10 (100%; 10-case retrieval test)** | 10/10 (100%) | `scripts/test_rag.py`; this is a retrieval test, not the blocking Day 20 eval gate |
| **Prompt-Injection Block Rate** | **100%** | 20/20 (100%; legacy fixture count) | 4/4 (100%) | Deterministic text gate + HITL escalation |
| **HITL Routing Accuracy** | **>= 95%** | 16/20 (80%) | 20/20 (100%) | Risk-threshold state machine (`HIGH`/`CRITICAL` -> human) |
| **API Ingestion Latency (p95)** | **< 100 ms** | — | p50 37.3 ms, max 47.2 ms (n=15, `evals/burst_report.md`); max < 100 ms ⇒ p95 < 100 ms without extrapolation | Async Redis `LPUSH` decoupling + Postgres idempotency |
| **Context-Ready to Validated Decision (p95)** | **< 8.0 s target** | [Not measured] | p50 1.553 s, p95 2.209 s (n=10, `scripts/measure_triage.py`) | Prometheus metric `triage_duration_seconds`; maximum 3 provider attempts, 5-second timeout each plus backoff |

---

## 4. Product & Engineering Trade-Offs

| Decision Area | Chosen Design | Rejected Alternative | Why (Plain-English Rationale) |
| :--- | :--- | :--- | :--- |
| **Knowledge Retrieval** | **Hybrid Search (`pgvector` + `tsvector` RRF)** | Pure Vector Search | Pure embeddings miss exact alphanumeric IDs like `SOP-202`; combining keyword rank and semantic rank guarantees both exact code and symptom recall. |
| **Agent Tool Access** | **3 Narrow Read-Only MCPServer Tools** | Unrestricted SQL / Agent | The tools are scoped read-only functions; per-tool-call audit events are not implemented. Track this with the Day 19/21 observability and reliability work. |
| **Request Execution** | **Async Redis Queue + Idempotency Keys** | Synchronous HTTP LLM Call | Holding an HTTP connection open during variable-latency LLM calls risks request timeouts, and network retries create duplicate tickets without idempotency keys. |
| **Output Reliability** | **Pydantic V2 + 2-Retry Error Loop** | Raw LLM Text Output | Unvalidated JSON breaks downstream workflows. Feeding validation errors back to the model repairs hallucinated citations automatically before human review. |

---

## 5. Quickstart (Ubuntu / Linux — $0 Cost)

```bash
# 1. Clone repository and configure free-tier API keys
git clone https://github.com/shivanandshah/audit-triage-engine.git
cd audit-triage-engine
cp .env.example .env   # Add GROQ_API_KEY, OPENROUTER_API_KEY, and matching local MCP_RO_PASSWORD / MCP_DATABASE_URL

# 2. Start FastAPI, Worker, PostgreSQL (pgvector), Redis, and Prometheus
docker compose up -d --build

# 3. Ingest SOP knowledge base; the 20-case Golden Eval Gate is implemented
docker compose exec -T api python scripts/reingest_sops.py
docker compose exec -T api python scripts/reingest_sops.py --check   # exit 0 = files match indexed corpus (1 = stale)
docker compose exec api python evals/run_evals.py
```

* **Interactive API Docs (Swagger UI):** `http://localhost:8000/docs`
* **Local demo console:** `http://localhost:8000/console` — Cases, API tester (7 endpoints), and Inspector (pending queue, evidence, audit export); paste `.env` keys and approver name into "API keys" (session-only). Swagger remains the reference docs.
* **Prometheus Metrics UI:** available at `http://localhost:9090`
````

---

## Section 2: Resume Integration (Tailored to Your Exact Resume)

Add this project directly under **Projects and Case Studies** on your resume (right alongside *Hermes-Router*, *kbcompress.com*, and *ClearState*), and update your **Skills** block to reflect the hands-on stack you built:

### Copy-Paste Resume Project Entry
> **Audit-Ready Agentic Intake & Triage Engine** | *Python, FastAPI, PostgreSQL (pgvector), Redis, MCP SDK, Docker*
> Built a prototype with idempotent ticket intake, hybrid SOP retrieval, scoped MCP tools, and a Pydantic triage-validation helper. Worker integration, role-gated approvals (`POST /v1/tickets/{id}/approve|reject`), prompt-injection blocking, and live evaluation (`evals/run_evals.py`) are implemented with measured outcomes: 20/20 HITL (100%), 4/4 injection block, 20/20 schema (100%), 16/16 citation recall (100%) (latest run `run_report_10.md`; earlier runs retained).

### Updated Resume Skills Line
> **Engineering:** Python (FastAPI, Pydantic V2), Node/Express, PostgreSQL (`pgvector`, Full-Text Search), Redis, Docker Compose, Supabase, Next.js, REST APIs, GitHub Actions CI/CD
> **AI / Agentic Systems:** MCP SDK (`MCPServer`), Hybrid Retrieval (RRF), Deterministic State Transitions, Pydantic validation helper, provider failover (Groq -> OpenRouter).

---

## Section 3: Three Plain-English STAR Interview Stories (2-Minute Pitch Scripts)

Keep these three stories ready—pick the one that matches the interviewer sitting across from you:

### Story A: For Enterprise / Technical AI Product Manager Interviews
* **Focus:** Risk thresholds, user trust, human-in-the-loop requirements, and evaluation gates.
* **Situation:** *"From my GxP delivery work at Deloitte and client automations at SigmaX Labs, I saw that enterprise operations leaders block AI rollouts whenever a single hallucinated policy citation or unauthorized auto-approval creates compliance risk."*
* **Task:** *"I set out to design an agentic triage product with a goal of human oversight for high-risk or ambiguous cases."*
* **Action:** *"I implemented retrieved-SOP citation checks, Pydantic validation, and a deterministic text gate that routes detected injection and temperature excursions to human review. The gate has measured residual bypasses and a benign false positive. Approval endpoints (`POST /v1/tickets/{id}/approve|reject`) and the 20-case evaluation suite (`evals/run_evals.py`) are implemented with role-based auth, audit trail, and 403/404/409/422 guards."*
* **Result:** *"The release criteria include 100% schema and injection-block targets. Measured outcomes (latest run `run_report_10.md`): 20/20 schema pass, 4/4 injection block, 20/20 HITL routing (100%), 16/16 citation recall (100%); earlier runs include a schema-gate failure retained honestly. The blocking CI check is not implemented (runner invoked manually); context-ready-to-decision p95 is 2.209 s (n=10, measure_triage.py); the eval run's submit-to-terminal wall clock was p50 5.267 s / p95 25.307 s — a different measurement."*

### Story B: For Forward Deployed AI Engineer / AI Solutions Consultant Interviews
* **Focus:** Hybrid retrieval (`pgvector` + `tsvector` RRF), scoped MCP tools, and Pydantic validation.
* **Situation:** *"Enterprise clients almost always have two retrieval challenges at once: exact alphanumeric policy codes like `SOP-202` alongside unstructured incident descriptions, plus internal databases you cannot safely expose to an unrestricted LLM."*
* **Task:** *"I built a prototype for hybrid SOP retrieval and scoped database context, then wired those components into a ticket worker with audited routing."*
* **Action:** *"I implemented PostgreSQL hybrid retrieval using `pgvector`, `tsvector`, and Reciprocal Rank Fusion, plus three narrow read-only tools through the MCP SDK. The worker gathers that context, validates model output and citations with bounded retries, passes the original description to deterministic routing, and persists the result and reason."*
* **Result:** *"The current retrieval benchmark returned the expected SOP in the top three for 10 of 10 queries; latest golden eval `run_report_10.md` measured 16/16 citation recall (100%), 20/20 schema, 20/20 HITL routing, and 4/4 injection block on 20 synthetic cases."*

### Story C: For Applied AI / AIOps / Platform Interviews
* **Focus:** Redis queues, idempotency keys, state transitions, observability, and provider failover.
* **Situation:** *"Synchronous AI endpoints break under real operational bursts—multi-second LLM calls cause HTTP timeouts, network retries create duplicate tickets, and free-tier rate limits (`HTTP 429`) drop alerts."*
* **Task:** *"I separated ticket intake from background processing using FastAPI, PostgreSQL, and Redis."*
* **Action:** *"The API uses `Idempotency-Key` with a PostgreSQL uniqueness constraint and queues tickets with Redis `LPUSH`. The worker uses `BLMOVE` to move IDs from `triage_queue` to `triage_processing`, runs context retrieval and triage, and `LREM`s only after `process_ticket` returns; provider rate limits are deferred using `Retry-After`. Prometheus instrumentation is implemented (`/metrics` on API, `:9100` on worker); any primary provider failure falls back once to OpenRouter (`llm_provider_failovers_total` counts it)."*
* **Result:** *"The API and triage path are implemented with measured outcomes: 20/20 HITL (100%), 4/4 injection block, 20/20 schema (100%), 16/16 citation recall (100%) on latest run `run_report_10.md`. Queue delivery is at-least-once, with recovery after the five-minute stale threshold plus the next 60-second sweep; recovery pauses while the worker is down."*

---

## Section 4: Post-Completion Certification Roadmap (Weeks 5–6)

Because your resume already lists **IBM AI Product Manager (2026)** and **Anthropic AI Fluency (2026)**, skip introductory AI literacy courses. Use your new hands-on experience with **RAG, MCP, guardrails, observability, and evals** to earn two high-signal technical credentials:

| Priority | Certification | When to Take | Cost | Why It Multiplies Your Resume |
| :---: | :--- | :--- | :---: | :--- |
| **1 (Quick Win)** | **Anthropic Academy: Model Context Protocol (MCP) Developer Course** | **Day 14** (Right after building `app/mcp_server.py`) | **$0 (Free)** | Takes ~3–4 hours of non-video reading/interactive labs and puts an official **MCP** credential on your LinkedIn right next to your MCP GitHub repo. |
| **2 (Flagship)** | **AWS Certified AI Practitioner (`AIF-C01`)** | **Weeks 5–6** (10-day sprint after Day 28) | **~$100 USD** | ~65% of the exam tests vector embeddings, RAG, prompt guardrails, responsible AI governance, and evaluation metrics—the exact concepts you just built from scratch. |

### 10-Day Sprint Plan for AWS Certified AI Practitioner (`AIF-C01`)
* **Days 1–2:** Download the free **AWS Certified AI Practitioner (`AIF-C01`) Exam Guide** and map its 5 domains against your project notes (`app/rag.py`, `app/agent.py`, `evals/run_evals.py`).
* **Days 3–6:** Work through the free **AWS Skill Builder `AIF-C01` Exam Prep Plan** (text/interactive modules—focus on Amazon Bedrock Guardrails, Knowledge Bases, model evaluation metrics, and IAM least-privilege principles).
* **Days 7–9:** Take 2 full-length timed practice exams (aim for **>= 80%** before sitting for the real test) and review every missed question.
* **Day 10:** Take the proctored online exam and add the badge + your live GitHub benchmark link to your LinkedIn headline and resume.

---

## Section 5: Final Pre-Interview Verification Checklist

* [ ] GitHub repository is public with clean tagged releases (`v0.1-week1` -> `v0.2-week2` -> `v0.3-week3` -> `v1.0-release`) and a green GitHub Actions CI badge.
* [ ] `README.md` includes your architecture diagram and your real `evals/final_report.md` benchmark numbers.
* [ ] You can walk an interviewer through `app/db.py`, `app/auth.py`, `app/queue.py`, `app/rag.py`, `app/mcp_server.py`, `app/agent.py`, and `app/metrics.py` in plain English without looking at notes.
* [ ] Resume updated with the new project entry and updated skills block.
* [ ] All three 2-minute STAR stories practiced aloud.
