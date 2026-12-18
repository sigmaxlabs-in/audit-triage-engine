# Engineering notes and known limits

Detailed rationale and risk notes kept out of the README front page. For the product overview, quickstart, and current verification results, start with [`README.md`](../README.md).

## SOP updates and automation seam

Nothing runs automatically today: updating `docs/sops/*.md` is a manual `scripts/reingest_sops.py` run. The script is the *plug point* a future watcher, cron job, or CI step calls; the trigger is not implemented.

What the script guarantees to any trigger:

| Guarantee | Why a watcher/worker needs it |
|---|---|
| Idempotent — unchanged files return `"status":"unchanged"` with no embedding and no writes | Safe to poll every few seconds or double-fire on rapid saves |
| `--check` — no writes; exit `0` fresh, `1` stale, `2` error | Watch-loop polls cheaply and syncs only on `1` |
| `pg_advisory_xact_lock` on the ingest transaction | Watcher + manual run (or two replicas) serialize; the second ends as `unchanged` |
| Exit codes (`0` ok/fresh, `1` stale, `2` error) | Cron/monitoring treats non-zero as failure → alert or retry |
| Single-line JSON stdout (`status`, `corpus_hash`, `previous_hash`, `chunk_count`, `embedded`) | Logs or a future metric |
| No local state (skip check compares against Postgres `sop_versions`) | Any replica / ephemeral container works |

Deployment shapes it supports without code changes:

- **Watcher sidecar** — same image, `.env`, and `docs/sops` mounted; loop the check and only sync when stale:
  ```yaml
  sop-watcher:
    build: .
    env_file: .env
    depends_on: [db]
    volumes: ["./docs/sops:/app/docs/sops:ro"]
    command: >
      sh -c 'while true; do
        python scripts/reingest_sops.py --check || python scripts/reingest_sops.py;
        sleep 15; done'
  ```
- **Cron / systemd timer / Kubernetes CronJob** — run the sync per schedule; `--check` can run separately in alert-only mode.
- **CI / deploy step** — after a reviewed merge touching `docs/sops/**`, the deploy job runs `reingest_sops.py` against the deployed DB. Today's GitHub Actions CI stays offline (no Postgres) by design.
- **Queue-based ingest worker** — call `ingest_sops(force=False)` directly; the advisory lock keeps it safe beside manual runs.

Deployment gotchas:

- A file watcher only sees edits in **its own container**: dev bind-mounts `.:/app` see live edits; in a baked production image files change only on redeploy, so the trigger there is usually the CI/deploy step.
- No staleness metric/endpoint exists yet; `--check` exit code is the raw signal. A future Prometheus gauge (e.g. `sop_corpus_stale`) is a small follow-up.
- If you edit an SOP and forget to run the script, the database keeps serving the old text until a sync runs; `--check` detects the drift.

## Design decisions

- **Schema gate vs prompt KPI:** release-gate pass means every golden case yields a validated `TriageDecision` within three attempts; a `None` result fails the case and is reason-coded so no-evidence is not mislabeled as a schema failure. First-attempt pass rate is tracked separately as a prompt-quality KPI. Pre-registered prompt-review trigger: below **80%** first-attempt pass rate on the golden set (an initial target to reassess against measured results, not a release gate).
- **Fenced JSON:** reject Markdown fences and spend a retry; log the `fence` reason. If fences appear, fix the prompt rather than silently stripping them.
- **Provider retry budget:** a triage call has at most three total attempts shared by transport and validation retries; a 5-second request timeout plus bounded backoff can exceed the 8-second p95 target in the tail.
- **Visible triage abandonment:** `triage_abandoned_total{reason=...}` counts tickets that have no validated decision; the worker being up is not proof that triage is succeeding. Prometheus scrapes API metrics at `api:8000/metrics` and worker-owned triage metrics at `worker:9100/metrics`.
- **`dict_row` in psycopg:** result fields are self-describing and stay associated with their columns if a query's selected column order changes.
- **Strict request models (`extra="forbid"`):** reject unexpected ticket fields instead of silently accepting misspelled or unsupported input.
- **Timing-safe API-key comparisons:** use `secrets.compare_digest` for key checks.
- **Conditional aggregates:** `COUNT(*) FILTER (WHERE ...)` computes the total and severity count in one aggregate scan.
- **Honest duplicate counts:** `COUNT(*) OVER ()` retains the full matching total alongside the limited sample; audit details label sample size and total separately.
- **One MCP session for three calls:** avoids spawning and initializing a subprocess for each context tool.
- **Bounded, visible failures:** MCP calls have a timeout; failed tools are captured in `tool_errors`, allowing callers to handle incomplete context rather than losing all successful results.
- **Transaction ownership:** `log_audit_event` inserts but does not commit; the calling operation controls the transaction boundary.
- **Context-injection sanitization, not routing:** retrieved context (including other tickets' descriptions returned by `check_duplicate_tickets`) is scanned with `INJECTION_PATTERNS`; matched spans are replaced with `[REDACTED_CONTEXT_INJECTION:<name>]` before PII masking and prompt construction. Matched names are recorded on `TriageOutcome.context_injection` and persisted as `triage_result.context_injection`. Routing is deliberately unchanged by context matches: an earlier version routed these tickets to `PENDING_APPROVAL`, and a golden run showed one flagged ticket could poison every later ticket on the same `service_name` through the duplicate-check context (4 routine cases flipped to `PENDING_APPROVAL`). The ticket's own description is still scanned deterministically and still routes to approval (`prompt_injection:<names>`).
- **Provider failover to OpenRouter:** `call_llm` tries Groq first (`openai/gpt-oss-120b`); if that raises `LLMTransportError` (429/quota, timeout, transport, 5xx, auth, terminal) or the primary key is missing, it retries the same request once against OpenRouter (`OPENROUTER_API_URL`, model `OPENROUTER_MODEL` default `openrouter/free`) when `OPENROUTER_API_KEY` is set. `llm_provider_failovers_total` counts failovers. If both providers fail, the surfaced error is the fallback's (so a bad fallback key is not hidden behind a Groq 429), with the primary reason noted in the message. The primary call keeps its 5-second timeout; the fallback call uses `OPENROUTER_TIMEOUT_SECONDS` (default 20 s) because free OpenRouter models are slower. Offline checks cover primary-429 fallback success (including both timeouts), both-fail reporting, and missing-primary-key fallback.
- **SOP corpus sync + version stamp:** `ingest_sops()` syncs `sop_chunks` to `docs/sops` in one advisory-locked transaction: upsert current chunks, delete chunk IDs no longer parsed (removed sections/files), and insert a `sop_versions` row (`corpus_hash` = sha256 over sorted `chunk_id:content`, `chunk_count`, `embedding_model`, `ingested_at`) only when the hash changes or `--force` is passed. An unchanged re-run returns `unchanged` without embedding or writing. Triage persistence stamps `triage_result.sop_version` with the first 12 chars of the latest `corpus_hash` (null-safe), so a decision names the SOP corpus it used. `scripts/reingest_sops.py` is the automation seam: a watcher, cron job, or CI step can call it and read the single-line JSON summary plus exit codes (0 ok/fresh, 1 stale, 2 error); no scheduler is implemented. Per-chunk hashing to skip re-embedding only changed sections is skipped: 20 chunks embed in under a second; upgrade trigger is > ~1000 chunks or > 5 s embedding.
- **Local demo console renders real data only:** `GET /console` is a single inline HTML/CSS/JS page (no new dependency or build chain). The handler injects `evals/golden_cases.json` and the latest `evals/run_report_*.md`; the browser calls only the existing seven endpoints with keys typed by the user (`sessionStorage`, never embedded). One-click approve/reject uses the same approver key, asserted approver name (`X-Actor-Id`), and audited endpoints as curl; the pending queue uses `GET /v1/tickets?status=PENDING_APPROVAL&limit=50`. Offline checks live in Group 17; the Playwright test (`scripts/test_console.cjs`) is test-time only. The page itself is unauthenticated — do not expose it publicly without an access gate.
- **PII masking at the LLM boundary:** `run_triage_with_retries` masks copies of the ticket and context before the outbound LLM payload is built; the original ticket and context are untouched (the worker still needs the raw description for routing). Masking counts are merged onto `TriageOutcome.masked` and copied into `triage_data["pii_masked"]` by the worker. Masking runs regardless of outcome, so a ticket that never reached the provider still reports its would-be mask counts.

## Residual risks

- **Out-of-scope is model-classified.** `TriageDecision` now requires `in_scope: bool`, and the deterministic gate routes `PENDING_APPROVAL` with `out_of_scope` when it is false (missing/non-bool fails closed as `invalid_in_scope`). `run_report_9.md` and `run_report_10.md` routed all four out-of-scope cases to `PENDING_APPROVAL`, but the model can still incorrectly report `in_scope: true`; a retrieval relevance signal remains future hardening.
- **Citation recall depends on retrieval.** An earlier run's `injection-1` missed its expected SOP-104 (cosine 0.715) because SOP-202 scored 0.718 — a near-tie. This is a retrieval ranking edge case, not a schema failure.
- **Worker crashes have no liveness alert.** A crash leaves the container exited and `triage_abandoned_total` never fires (no ticket fails, they simply wait); detection currently requires checking `docker compose ps` or the logs. The compose file sets `restart: unless-stopped` on the worker, which covers process self-exits but not API-initiated `docker kill`.
- **Provider rate limits:** the Groq free tier (100 req/day) is primary; when it is exhausted, `call_llm` falls back to OpenRouter's free ``OPENROUTER_MODEL`` (`openrouter/free` by default), which auto-routes across free models (`z-ai/glm-5.3:free` was measured upstream-congested, 0/5), has its own rate limits, roughly 4–10 s latency, and a different model quality profile per request. Failover is best-effort, not a guarantee: if both providers fail, the error is reported as a triage failure and the ticket routes to `PENDING_APPROVAL`.
- **Approval attribution is asserted, not verified.** The shared approver API key plus caller-supplied `X-Actor-Id` records a name (`approver:<name>`) in the audit row, but the caller can assert any name; it is not SSO, authentication, or an e-signature. Real compliance needs a verified identity (user ID/SSO subject) and approval policy.
- **MCP role separation is application-path hardening, not DBA protection.** `mcp_ro` has SELECT-only grants and a read-only default, but the API/worker superuser (`DATABASE_URL`) can alter roles and a DBA can disable the audit trigger. `MCP_RO_PASSWORD` must be set for API startup to create/update the role; if `MCP_DATABASE_URL` is missing, MCP tools fail closed and the worker records tool errors and routes to approval.
- **Burst-test fixtures consume quota.** `service_name='burst-test'` tickets are load-test fixtures; filter them out of any analytics, and they consume quota when the worker drains them.
- **Context-injection scan is pattern-based.** Retrieved text that does not match `INJECTION_PATTERNS` reaches the model unchanged. The architectural constraints still bound the blast radius: `EXECUTED` is human-only, citations must match real SOP IDs, and auto-approval requires LOW/MEDIUM plus confidence >= 0.80.
- **PII masking recall limit is declared.** The masker catches `@`-shaped tokens, `EMP-\d{4,6}`, and person names only on an exact person key, an honorific, or an explicit label. It misses names in prose with no signal, employee IDs in other formats, non-Latin scripts, and identifiers under keys not in the person-key list. Raw text is stored anyway because the approver needs it to act and the audit trail needs it; the provider is the only party outside the perimeter. This is a tested, precision-first control with a documented gap, not a compliance certification. Next hardening: minimize at the contract — an optional structured identifier field that is never serialized into the prompt, so exposure drops to free text only.
