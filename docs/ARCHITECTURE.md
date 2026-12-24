# Architecture

```text
Browser / API client
        |
        v  HTTPS :18443 (prod-sim) or http://localhost:8000 (dev)
   Caddy (TLS, HTTP->HTTPS)  [prod-sim only]
        |
        v
   FastAPI API  ---> Postgres 16 + pgvector (tickets, audit_events, sop_chunks, sop_versions)
     |   |                     ^
     |   +--> Redis 7 (queue, claims, revocation set AOF, heartbeat, delayed/notify queues)
     |   +--> Keycloak (OIDC issuer/JWKS) [prod-sim/manual profile]
     |   +--> WORM JSONL + separate chain-head anchor volume
     |
     +--> worker process (BLMOVE triage_queue -> triage_processing)
             +--> MCP stdio subprocess (mcp_ro role: SELECT on sop_chunks, tickets, sop_versions)
             |       +--> hybrid SOP retrieval (pgvector HNSW + GIN tsvector)
             +--> LLM chain: Groq -> optional free OpenRouter -> optional paid fallback
             +--> deterministic safety gates (scope, severity, confidence, citations, injection)
             +--> optional approval-notification webhook (bounded retries + DLQ)
             +--> audit_events (append-only trigger) and triage_result persistence

Prometheus ---> API /metrics, worker :9100/metrics
     |
     v
Alertmanager ---> alert-sink webhook (local verification; replace for real paging)
```

## Trust boundaries
- Public/testers enter through Caddy (TLS) or localhost only. `/console` can be gated with `CONSOLE_BASIC_AUTH`.
- Production-profile API/worker require OIDC, reject static API keys, require `AUDIT_SIGNING_KEY` and chain-head anchor for local WORM.
- `mcp_ro` is read-only application-path hardening; a DB superuser/DBA can still alter roles/triggers.
- LLM providers are external processors receiving masked ticket/context copies and SOP snippets only; raw ticket text stays in Postgres for approvers/audit.
- WORM anchor file is only tamper-resistant if placed on separately controlled append-only storage; local paths are simulated.

## Flows
1. Intake: `POST /v1/tickets` (or HMAC-signed `/v1/intake/webhook`) -> ticket RECEIVED -> Redis queue.
2. Triage: worker BLMOVE -> context gather via MCP -> mask/sanitize -> LLM decision -> strict schema/citation validation -> deterministic routing -> `AUTO_APPROVED` or `PENDING_APPROVAL`.
3. Review: approver claims/reads evidence/audit; approve requires `reviewed_evidence: true`; reject requires reason; non-requester enforced; audit appended.
4. Export: signed HMAC bundle, WORM JSONL append, optional chain-head anchor append; verifier checks chain + metadata + signature + anchor.
