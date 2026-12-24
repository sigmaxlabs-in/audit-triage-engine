# Threat Model — Audit-Ready Agentic Intake & Triage Engine

**Status:** local prototype threat model, updated 2026-12-23 (local readiness CLI/synthetic scale benchmark and read-only console **Proof & cases** Readiness card; prior PII precision allowlist, docs/CI reconciliation, Day 6 mock-mode CI and Day 7 SOP re-ingest CI workflow). This is an engineering working document, not a certification, penetration test, or compliance attestation. No customer pilot or third-party security assessment has run.

## 1. System scope and assumptions

In scope:

- FastAPI intake and console (`app/main.py`, `app/console.html`), approver auth (`app/auth.py`), deterministic routing/scope policy (`app/agent.py`, `app/scope.py`), worker (`workers/triage_worker.py`), MCP read-only tools (`app/mcp_server.py`), SOP retrieval (`app/rag.py`), local readiness smoke/benchmark (`scripts/readiness_check.py`, `scripts/scale_benchmark.py`), PII masking (`app/pii.py`), Postgres schema/audit (`app/db.py`), Prometheus metrics/alerts (`app/metrics.py`, `prometheus_alerts.yml`), and the local Docker Compose deployment.
- Local/single-tenant operation with synthetic or explicitly approved test data. The stack is not hardened for hostile multi-tenant internet exposure.

Key assumptions and deployment boundaries:

- `.env` and runtime secrets are local, gitignored, and never served by `/console` or embedded in HTML. `.env.ci` is tracked for CI with dummy non-secret credentials only and sets `LLM_MOCK_MODE=1`; `LLM_MOCK_MODE` is refused when `ENV=prod` or `production` and makes no provider calls. The SOP re-ingest CI workflow (`.github/workflows/sop-reingest.yml`) also copies `.env.ci` to `.env`, starts a fresh ephemeral Postgres, initializes the database schema, runs `scripts/reingest_sops.py`, and requires `scripts/reingest_sops.py --check` to report `fresh`; it reads tracked SOP files and dummy credentials only, touches no production DB secrets, and is cleaned up with `docker compose down -v`. Production would need a secret manager and rotation/revocation procedure.
- The API/worker Postgres role (`DATABASE_URL`) is trusted application infrastructure. `mcp_ro` is least-privilege hardening for the MCP tool path, not protection from a DBA or superuser.
- `/console` is an **unauthenticated local demo page**. It exposes only synthetic fixtures, the latest eval report, and the latest local readiness report (config/auth smoke results and synthetic benchmark metrics; no secrets or deployed-production claims), and all mutating calls still require API credentials, but it must sit behind an access gate if ever hosted.
- Free/paid LLM providers are external processors. Only masked ticket/context data is sent; the provider boundary and retention terms are not certified by this repo.

## 2. Assets and security objectives

| Asset | Objective |
|---|---|
| Ticket decisions and state transitions | Integrity: only valid FSM transitions, no unauthorized auto-approval or execution. |
| Evidence/citations and `triage_result` | Integrity and availability: decisions must be reconstructable from bounded evidence and SOP version. |
| Audit trail (`audit_events`) | Integrity and append-only evidence: who did what, when, from which evidence, with what attestation. |
| Approver and submitter credentials | Confidentiality and attribution: no leaked tokens, no shared approver credential, token maps to configured actor. |
| Ticket/context data and PII | Confidentiality/minimization at the external LLM boundary; no raw prompts or other tickets' descriptions in the persisted evidence snapshot. |
| Worker/queue availability | Liveness and backlog visibility; bounded retry/deferral and at-least-once recovery. |
| SOP corpus | Integrity/freshness: decisions name the corpus version; only reviewed SOP updates are ingested. |

## 3. Actors, entry points, and trust boundaries

| Actor / boundary | Capabilities | Trust level |
|---|---|---|
| Submitter (`SUBMITTER_API_KEY`) | `POST /v1/tickets`, `GET /v1/tickets*`, `GET /health`, `GET /metrics`; cannot approve/reject (403). | Authenticated low-privilege API client. |
| Approver (`APPROVER_TOKENS` entry) | All submitter reads plus `POST /approve` / `POST /reject`; approval requires `reviewed_evidence: true`. | Authenticated human operator; static bearer token maps to configured actor name. |
| Local console browser | Holds keys in `sessionStorage`; calls existing endpoints; no bypass routes or direct DB. | Local demo user; unauthenticated page, no SSO/MFA. |
| External LLM provider (Groq, free OpenRouter, optional paid OpenAI-compatible) | Receives masked ticket/context and returns untrusted JSON text. | Untrusted output; external data processor. |
| MCP tool subprocess (`mcp_ro` / `MCP_DATABASE_URL`) | `SELECT` on `sop_chunks`, `tickets`, and `sop_versions`; read-only transaction; no `audit_events` access. | Least-privilege internal tool boundary. |
| Redis / Postgres / Prometheus | Queue, state, audit, metrics/alerts. | Trusted local infrastructure; not multi-tenant hardened. |
| Ticket text, SOP text, duplicate-ticket context | Untrusted content that may contain prompt injection or PII. | Untrusted data, never instructions. |

## 4. Threats, controls, and residual risk

| # | Threat | Implemented controls | Residual risk / gap |
|---|---|---|---|
| T1 | Prompt injection in ticket or retrieved context causes unsafe auto-approval | Deterministic gate requires LOW/MEDIUM, `in_scope`, confidence >=0.80, valid citations, allowlisted service, no admin deny pattern, no detected injection/temperature excursion. Context injection is sanitized; ticket description is scanned after zero-width normalization. Pattern classes cover English/French instruction override, severity downgrade, citation suppression, and approval bypass; the four previously-measured euphemism/French bypasses now route to `PENDING_APPROVAL` (offline Group 31). `EXECUTED` is human-only. | Pattern-based detection still misses novel phrasing/euphemisms; model can still misclassify severity/scope. Bounded control, not an unbreakable detector. A benign invoice correction phrase remains a known false positive. |
| T2 | Model misclassifies out-of-scope or administrative request as safe | `TriageDecision.in_scope` + fail-closed missing/non-bool handling; deterministic `app/scope.py` service allowlist and explicit admin deny patterns independent of the model. | Unknown requests that avoid deny patterns can still rely on model `in_scope`; retrieval relevance remains lexical/vector hybrid without a learned relevance signal. |
| T3 | Hallucinated or stale SOP citation | Strict Pydantic schema; cited IDs must exist in retrieved SOPs; self-correction capped at 3 total attempts; `sop_version` stamped; SOP ingest is idempotent/advisory-locked and removes stale chunks; keyword search uses OR tsquery terms so long ticket descriptions still match relevant SOP chunks (verified in Group 31). | Retrieval near-ties can still omit the best SOP; human review remains required for uncertain/high-risk cases. |
| T4 | Unauthorized or unattributed approval | Shared approver key and asserted actor header removed. `APPROVER_TOKENS` (`Name:token,...`) uses timing-safe comparisons; token resolves to configured actor name; approve requires `reviewed_evidence: true`; audit stores `actor_id` + `review_attestation`; 403/404/409/422 guards. | Static bearer tokens can be shared/leaked; no SSO/OIDC, MFA, e-signature, rotation/revocation automation, or two-person approval. Token possession authenticates as that name. |
| T5 | Concurrent approvers overwrite or duplicate a decision | FSM/status guards return 409 on non-pending tickets; audit trigger is append-only. Redis claim/release endpoints carry TTL/SLA metadata, prevent concurrent claims with 409 and release only by the claimant; both list and `GET /v1/tickets/{id}` expose current claim info (offline Group 21, mock-mode Playwright with two approvers). | Claim is advisory UI coordination, not a two-person approval policy; another approver with a valid token can still approve/reject a pending ticket, and concurrent approve/reject races resolve with 409. No assignment or notifications; reviewer sees updates only on refresh. |
| T6 | Audit tampering or deletion | Postgres trigger rejects UPDATE/DELETE on `audit_events`; monotonic `seq`; audit includes evidence snapshot and attestation; `/v1/tickets/{id}/audit-export` signs bundles with HMAC-SHA256 (key required when `ENV=prod` or `production`, case-insensitive), chains exports into an append-only WORM JSONL log (`verify_worm_log` detects edits/deletions), anchors each appended chain head/count to the `AUDIT_CHAIN_HEAD_ANCHOR` file when configured (verification fails on missing/mismatched anchor or empty log), and can upload to an S3-compatible or GCS sink. | Application superuser/DBA can disable triggers or alter roles; local WORM is an append-only file, not object-locked storage; the anchor file is only as tamper-resistant as the operator's mount/path controls; no retention/deletion policy. |
| T7 | Secret leakage via console, repo, or logs | Keys stay in `sessionStorage`; served HTML never embeds env keys (offline check); `.env` is gitignored; no real keys in `.env.example` or tracked `.env.ci` (dummy CI values only); logs avoid secrets. | Local browser/session compromise or misconfigured hosting can expose tokens; no secret manager, rotation, or revocation workflow. |
| T8 | PII sent to LLM provider | `app/pii.py` masks email addresses, `EMP-`/`EMPLOYEE-` IDs, US/international phones, SSNs, Luhn-valid cards, honorific/labelled/prose person names (with stoplist + domain-phrase allowlist), non-Latin CJK/Hangul names, and exact person-key fields on copies before the outbound payload; counts persisted in `pii_masked`; evidence snapshot stores bounded metadata/snippets, not raw prompts or other tickets' descriptions. | Pattern-based masking misses names under unknown keys, arbitrary ID formats, other scripts, and prose names outside the pattern; the domain allowlist trades recall for domain-term precision. Raw ticket text remains in Postgres at rest (and audit evidence) for approvers/audit; masking applies only at the provider boundary, with no retention/deletion policy. Paid fallback, if enabled, is an additional external processor. |
| T9 | Unbounded/failed LLM or provider outage leaves tickets stuck or misrouted | 5 s primary timeout, bounded retries/backoff, 20 s free OpenRouter fallback, opt-in paid fallback, `llm_rate_limited` deferral (3 cap, `Retry-After`), quota/auth/timeout reasons, failure-to-human routing, `triage_abandoned_total`. | Free tiers rate-limit and vary in quality; a fully failed ticket routes to `PENDING_APPROVAL`; worst-case provider chain can exceed latency targets. |
| T10 | Worker crash/backlog goes unnoticed | Redis heartbeat (`worker:heartbeat`, TTL 180 s) + `worker_heartbeat_timestamp_seconds`, queue/processing gauges; `/health` reports worker freshness; local Prometheus rules for missing/stale heartbeat, backlog, abandonment; compose includes Alertmanager wired to Prometheus and a local alert-sink webhook receiver. | No real external paging/on-call destination is configured (local alert-sink only); heartbeat can go stale during a long fallback chain; recovery pauses while worker is down. |
| T11 | Duplicate delivery or crash mid-processing causes repeated work/lost ticket | `BLMOVE` to processing list; `LREM` only after processing; stale non-terminal sweep requeues after 5 min; terminal-state checks make completed redelivery a no-op; rate-limit sorted set. | At-least-once delivery, not exactly-once; redelivery can repeat provider calls. |
| T12 | MCP tool or DB overreach | MCP uses `MCP_DATABASE_URL` as `mcp_ro` with SELECT only on `sop_chunks`/`tickets`/`sop_versions`, read-only default, no `audit_events`; tool errors captured in `tool_errors`; MCP timeout; approval-notification webhook optional with bounded retries/DLQ; intake webhook optional with HMAC/timestamp/idempotency; both off by default. | Application superuser can alter roles; tool failures reduce context and can force human review; no per-tool rate limit. |
| T13 | Unauthenticated console/public hosting exposes fixtures or enables UI abuse | Console is documented local-only; no real keys in HTML; all API calls still auth-protected. | No front-door auth/rate limiting; do not expose without an access gate. |
| T14 | Evaluation overclaims safety from one synthetic run | Offline checks assert schema/gate behavior; eval runner supports `--trials`, Wilson 95% CIs, false auto-approval count/rate, per-case stability; earlier failed/variant reports retained; README/PILOT label synthetic/single-run limits. CI `mock-eval` and `playwright-e2e` are deterministic mock-mode wiring gates, not real-provider model-quality evidence; real-provider golden/held-out evaluation is a manual pre-release gate. | 20 synthetic cases, no real pilot or held-out production data; LLM/provider variance remains; mock decisions prove integration only; not a guarantee. |
| T16 | Test-only mock LLM mode hides provider calls or ships to production | `LLM_MOCK_MODE` returns deterministic schema-valid decisions from the masked request/context and first retrieved SOP without any provider HTTP call; it raises `LLMConfigurationError` when `ENV=prod` or `production`; offline Group 32 checks deterministic decisions, injection still routing to `PENDING_APPROVAL`, prod refusal, and `.env.ci`/CI workflow wiring; CI uses dummy credentials only. | If a deployment mislabels production as `ENV=dev` and explicitly enables `LLM_MOCK_MODE`, triage would return deterministic placeholder decisions; operator must enforce `ENV=prod` and flag hygiene. |
| T17 | Local readiness report overclaims production or 10M-document scale | `scripts/readiness_check.py` labels prod-profile checks as local smoke (ENV=prod guard, static-token rejection, MFA, fail-closed revocation, Dockerfile/compose/alertmanager invariants) and the scale section as a synthetic local-corpus benchmark in a temporary schema; timestamped reports are preserved, the console is read-only with no run endpoint, and failures exit non-zero. | Local smoke is not a deployed-production or real-IdP test; the synthetic benchmark measures the metadata/filter/ANN seam at local N, not 10M throughput or multilingual retrieval quality; default embedder remains English-focused. |

## 5. Security-relevant implementation notes

- **Routing:** `app/scope.py` + `decide_next_state` in `app/agent.py`; service allowlist is `{cold-storage, engineering, it, manufacturing, procurement, quality}` with explicit admin deny patterns. Missing/unknown services and deny matches fail closed to `PENDING_APPROVAL`.
- **Authentication:** `app/auth.py` parses `APPROVER_TOKENS`; validates token length (>=16), distinct names/tokens, and separation from submitter key; compares tokens with `secrets.compare_digest`; returns the configured actor name to approval handlers.
- **Approval contract:** `app/main.py` requires JSON body with `reviewed_evidence: true`; optional `note` and `reviewed_citations`; audit details store `actor_id` and `review_attestation`. Rejection requires non-empty `reason`.
- **Audit:** `audit_events` append-only trigger in `app/db.py`; `log_audit_event` inserts inside caller transaction; no update/delete endpoints.
- **Worker liveness:** `workers/triage_worker.py` publishes heartbeat and gauges; `app/heartbeat.py` evaluates freshness; `app/main.py` `/health` returns `status`, `worker`, and `worker_heartbeat_age_seconds`; `prometheus_alerts.yml` holds four alert rules.
- **Paid fallback:** `app/agent.py` tries Groq, then free OpenRouter, then optional paid OpenAI-compatible provider only when `PAID_LLM_API_URL`, `PAID_LLM_API_KEY`, and `PAID_LLM_MODEL` are all configured. It is off by default. See Section 4.15 for paid-fallback data flow and operator enable checklist.
- **Eval honesty:** `evals/run_evals.py` supports `--trials` and Wilson intervals; historical `evals/run_report_*.md` files are preserved and never overwritten.
- **Readiness honesty:** `scripts/readiness_check.py` writes timestamped `evals/readiness_report_*.json` files without overwriting history and exits non-zero on any failed check; the scale benchmark runs in an isolated temporary schema and is labelled synthetic/local, and the console **Proof & cases** Readiness card is read-only with no benchmark execution endpoint.
- **Queue claim/locking:** `app/queue.py` provides claim/release endpoints with Redis TTL/SLA tracking; claim race returns 409, release requires the claimant, and idle claims auto-release. Both `GET /v1/tickets` and `GET /v1/tickets/{id}` include claim metadata for `PENDING_APPROVAL` tickets. Playwright E2E verifies auto-claim, a second approver seeing the claim, and release restoring the Claim button.
- **Mock LLM mode:** `LLM_MOCK_MODE` in `app/agent.py` returns deterministic schema-valid JSON derived from the masked ticket/context and first retrieved SOP ID without provider calls; it refuses `ENV=prod`/`production`. CI copies `.env.ci` (dummy credentials + mock flag) to `.env`, ingests SOPs, and runs mock eval + Playwright E2E gates; offline Group 32 checks behavior and wiring.
- **Audit export:** `app/audit_export.py` provides HMAC-SHA256-signed audit bundles (`AUDIT_SIGNING_KEY` required in prod), hash-chained append-only WORM JSONL storage (`AUDIT_WORM_ENABLED`, `AUDIT_WORM_DIR`), and optional S3-compatible (`AUDIT_EXPORT_PROVIDER=s3`) or GCS (`AUDIT_EXPORT_PROVIDER=gcs`) upload sinks.
- **OIDC/MFA integration points:** `app/auth_oidc.py` validates OIDC JWTs against JWKS (required `aud`/`exp`/`iss`/`sub`, per-validation JWKS freshness by default, revocation check), enforces MFA for approver roles, and rejects static API keys in `ENV=prod`/`production`; e-signature verification remains a stub. Not yet verified against a live IdP.

## 4.15 Paid-fallback threat detail (T15)

| Aspect | Detail |
|---|---|
| **Trigger condition** | Groq primary fails (429/quota/timeout/5xx/auth) → free OpenRouter fails (same) → paid fallback attempted **only if** all three `PAID_LLM_*` env vars are set |
| **Data leaving perimeter** | Masked ticket description, masked SOP snippets (top 3), masked duplicate-ticket context (sample rows including masked descriptions), SLA count, `pii_masked` counts, `sop_version`, `in_scope` flag. **Never** raw prompts, unmasked PII, or internal context. Raw ticket text stays in local Postgres at rest for approvers/audit; masking applies only to the outbound payload. |
| **Transport** | HTTPS/TLS to configured `PAID_LLM_API_URL` (OpenAI-compatible chat completions). Timeout: `PAID_LLM_TIMEOUT_SECONDS` (default 20 s). |
| **Provider boundary** | External OpenAI-compatible API. Data retention, logging, and sub-processor terms per provider's DPA. Not certified by this repo. |
| **Masking assurance** | Same `app/pii.py` masker as primary/fallback. Coverage: emails, `EMP-\d{4,6}` / `EMPLOYEE-\d+`, US/international phones, SSNs, Luhn-valid cards, honorific/labelled/prose person names (with stoplist + domain-phrase allowlist), CJK/Hangul name runs, and person-key fields. **Edge cases**: names under unknown keys, arbitrary ID formats, other scripts, and prose names that do not match the two-Title-Cased-word rule are **not masked**, sent as-is. Domain phrases such as Change Control, Maintenance Schedule, Deviation Report, and Quality Approver are deliberately preserved. |
| **Operator enable checklist** | 1. Review provider DPA & data processing agreement. 2. Confirm masking test harness passes on held-out edge cases (see `evals/heldout_cases.json` edge cases). 3. Log data flow in audit trail (provider name, timestamp, ticket ID). 4. Set `PAID_LLM_TIMEOUT_SECONDS` ≤ 30 s. 5. Monitor `llm_provider_failovers_total` for paid fallback invocations. |
| **Residual risk** | Masking is precision-first, not exhaustive. Paid provider may have different retention than free tiers. No contractual guarantee of data deletion. Operator must assess provider risk before enabling. |

### Mermaid data-flow diagram (paid fallback)

```mermaid
flowchart LR
    A[Worker: process_ticket] --> B{call_llm}
    B -->|1. Primary| C[Groq API]
    C -->|fail| D[Free OpenRouter]
    D -->|fail| E{PAID_LLM_* configured?}
    E -->|no| F[Return error → PENDING_APPROVAL]
    E -->|yes| G[Paid OpenAI-compatible API]
    G --> H[Return decision]
    H --> I[decide_next_state]
    I -->|auto| J[AUTO_APPROVED]
    I -->|human| K[PENDING_APPROVAL]
    style G fill:#fff3cd,stroke:#ffc107
    style F fill:#f8d7da,stroke:#dc3545
```

## 4.16 PII masking verification table (T8 detail)

| Edge case | Input example | Masked? | Notes |
|---|---|---|---|
| Email | `user@example.com` | ✅ | `EMAIL_PATTERN` |
| Employee ID (standard) | `EMP-12345` | ✅ | `EMP-?\d{4,6}` |
| Employee ID (alt format) | `EMPLOYEE-12345` | ✅ | `EMPLOYEE-\d+` |
| Person name (honorific) | `Dr. Sarah Johnson` | ✅ | honorific + one or two following name words → `Dr. [REDACTED_NAME]` |
| Person name (prose) | `Sarah Johnson reviewed the batch` | ✅ | two Title-Cased words; first not in stoplist and phrase not in domain allowlist |
| Person name (label) | `employee name: Jane Doe` / `reporter: ...` | ✅ | labelled prefixes (`employee name`, `reporter`, `requested by`, `contact`, `patient`) and exact `NAME_KEYS` fields; `Reviewed by: Sarah Johnson` is caught by the prose rule |
| Non-Latin name | `田中太郎` | ✅ | CJK/Hangul runs of 2+ characters |
| Phone number | `+1-555-123-4567`, `(555) 123-4567` | ✅ | US and international phone patterns |
| SSN | `123-45-6789` | ✅ | 3-2-4 with digit boundaries |
| Credit card | `4111 1111 1111 1111` | ✅ | 13–19 digit candidate + Luhn checksum; Luhn-invalid numbers are preserved |
| Domain phrase | `Change Control`, `Maintenance Schedule`, `Deviation Report`, `Quality Approver` | ❌ (preserved) | Stoplist/domain-phrase allowlist keeps operational terms intact for triage |
| Unknown key / arbitrary ID / other script | free-form name under an unrecognized key | ❌ (not masked) | Documented precision-first regex limit; not NER |

**Raw-ticket-at-rest decision**: raw ticket text remains in Postgres `tickets` (and in audit/evidence as designed) because approvers need it to act and the audit trail needs it; PII masking is applied only to outbound LLM payload copies. There is no retention/deletion policy or field-level encryption. **Future hardening**: add a structured identifier field to the ticket schema (never serialized to the prompt) so exposure is limited to free text only, and replace regex prose detection with a calibrated NER/allowlist approach.

## 6. Explicit gaps / not implemented

- OIDC/SSO, MFA, verified subject claims, token rotation/revocation automation, e-signature, two-person approval policy.
- Queue assignment/fair distribution and reviewer notifications/SLA escalation; real Alertmanager paging receiver/on-call routing (compose includes an Alertmanager service routed to a local alert-sink webhook; optional approval-notification webhook exists but no external email/Slack adapter).
- Hosted staging, external access gate for `/console`, real ITSM/email/Slack intake, execution adapters after approval.
- Retention/deletion policy, object-lock enforcement on the external audit sink, operator-managed append-only/anchor storage guarantees for the WORM chain head, DBA/superuser separation, formal GxP validation or compliance certification.
- Larger held-out/real-ticket evaluation, pilot evidence, and third-party penetration test/SAST/DAST procurement package.

## 7. Review triggers

Re-review this threat model when any of the following changes: authentication/identity model, approval policy, external provider configuration (especially enabling paid fallback), `/console` hosting/access, queue semantics, audit storage/retention, SOP ingestion automation (including its CI workflow), or before any customer pilot or production deployment.
