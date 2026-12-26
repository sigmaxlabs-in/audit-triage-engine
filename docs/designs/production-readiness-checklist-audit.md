# Production-readiness checklist audit (Instagram-reel 32 prompts)

Status: assessment only (2026-12-27). Source is a generic Hindi/English reel: “Claude, mere app ko production ready bana do” with 32 prompts across fast / good-looking / secure / scalable / reliable. This document maps each prompt to the actual repository; it does not claim any item is implemented unless evidence exists.

Rating legend:
- **Implemented** — code/test exists and is exercised by local checks.
- **Partial** — useful behavior exists but has a material gap.
- **Gap** — not implemented; relevant to hosted/regulated pilot.
- **N/A** — does not fit this application or should not be added naively.
- **Harmful if naive** — sounds good generically but conflicts with audit/safety requirements here.

## Summary verdict

The reel is a reasonable **generic web-app checklist**, not a production-readiness standard. It is strongest on basics (job queue, idempotency, API-key handling, SQL injection, integration tests, timeouts, backups). It misses the things that matter most in this project: **evidence integrity, fail-closed gates, audit trails, human approval, threat modeling, restore drills, deployment rollback, and honest limits**. Its closing advice (“secure + backups first, fast next, scale last”) is directionally right, but production readiness is evidence + operations, not a prompt checklist.

## 32-point mapping

| # | Reel prompt | Project status | Beneficial for this project? | Where the project stands / action |
|---:|---|---|---|---|
| 1 | Redis caching to make app fast | Partial / N/A for decisions | **Only with strict scope** | Redis is already used for queue, claims, revocation, heartbeat, notify retries/DLQ. There is no response/triage cache. Caching LLM decisions or ticket results across tickets is **harmful** for audit/evidence unless keyed by ticket + SOP version + model and still audited. Safe caching: JWKS (already optional TTL), SOP retrieval/embeddings keyed by corpus hash/filter, or Redis pipelining for claims. Do not cache approvals/audit responses. |
| 2 | Debounce search box | N/A | No (for now) | Console has filters/refresh, not a type-ahead search box. If ticket search is added later, debounce + pagination. |
| 3 | Lazy-load images | N/A | No | Console is an inline HTML app with no image gallery; screenshots are only in docs. |
| 4 | Convert photos to WebP | N/A | No | No user photo upload/storage. If attachments are added later, convert/resize and keep evidence originals. |
| 5 | Paginate API results | **Implemented (offset) / cursor still future** | **Yes** | `GET /v1/tickets` now accepts `offset` (max 1,000,000) and returns `offset`, `next_offset`, `has_more`; `count` is page size. Keyset/cursor pagination remains future work for very large queues. |
| 6 | Fix N+1 queries | Partial / low DB risk | Minor | No ORM; ticket list is one SQL query. It does call Redis `get_claim` in a loop up to 100 times for pending tickets; pipeline/batch those Redis reads if queue grows. Not a database N+1. |
| 7 | Enable Brotli compression | **Implemented (Caddy zstd/gzip; edge-dependent)** | Yes (low effort) | `deploy/caddy/Caddyfile` now enables `encode zstd gzip` (Caddy lacks native Brotli); Cloudflare/Render may provide Brotli at the edge. Verify `Content-Encoding` against the actual hosted proxy. |
| 8 | Skeleton loaders | Partial / low priority | Minor | Console has loading text/spinner/disabled buttons and empty states; no skeleton blocks. Skeleton loaders are optional polish, not production readiness. |
| 9 | Optimistic UI for likes | N/A / Harmful if naive | **No for approvals** | Console waits for server confirmation on approve/reject/claim/release and then refreshes. Optimistic approval UI would be wrong: the audit event and server state are the source of truth. |
| 10 | Prevent layout shift | Partial / likely okay | Minor | Static console layout, no images; Playwright mobile checks passed. No formal CLS measurement; add only if UI changes cause jumps. |
| 11 | Responsive layout | **Implemented** | Yes | Console has responsive CSS and Playwright desktop/mobile coverage; latest run had no mobile overflow. Continue rechecking after UI changes. |
| 12 | Proper empty states | **Implemented / partial** | Yes | Empty inspector/readiness/audit states exist; keep checking queue and API-error states. |
| 13 | Smooth page transitions | N/A / low priority | No | Single-page tabs; transitions do not affect safety/audit. Respect `prefers-reduced-motion` (already partly handled). |
| 14 | Argon2id password hashing | N/A | **No local passwords** | App has no local password database. Production auth is OIDC; login passwords belong to the IdP, which should use its own strong hashing/MFA. Dev static tokens are high-entropy tokens, not user passwords; revocation stores SHA-256 digests, which is appropriate there. Do not add local passwords just for this checklist item. |
| 15 | Keep API keys server-side | **Implemented** | Yes | Dev keys come from env; prod rejects static keys and requires OIDC; console does not embed secrets (user-pasted tokens live in `sessionStorage`; dev keys never embedded in HTML). Keep secrets in platform secret store; do not log them. Caveat: S3 sink currently needs static AWS keys (see infra spec). |
| 16 | Implement RBAC | **Partial** | Yes, but scoped | Roles: submitter (redacted view) vs approver (full view/approve/reject/claim/export), with MFA claim required for approver in prod. No admin/auditor/viewer roles, tenant isolation, or SCIM. Add finer roles only when a buyer requires them. |
| 17 | Prevent SQL injection | **Implemented** | Yes | Raw psycopg queries use parameters; dynamic `ORDER BY` comes from an allowlisted mapping; `reason`/status filters are parameterized; tests cover validation. Keep reviewing any new dynamic SQL. |
| 18 | Rate limiting for bots | **Implemented (optional app limiter) + edge in spec** | **Yes** | Redis fixed-window per-client limiter is enabled by `RATE_LIMIT_PER_MINUTE` (disabled by default; `/health`/`/metrics` exempt; fails open on Redis errors). Hosted spec still requires Cloudflare/WAF edge limits and direct-origin protection; fail-open app limiter is not a hard security boundary. |
| 19 | Secure cookies | N/A | No cookie auth | App uses bearer/X-API-Key tokens, not session cookies. IdP/Cloudflare cookies are configured by those services. If local sessions are ever added, use `Secure; HttpOnly; SameSite` and rotation. |
| 20 | Horizontal scaling | **Partial / constrained** | **Yes, after state fix** | API/worker share Postgres + Redis, but API audit WORM/anchor uses local files and the worker has a local fastembed cache. Render disk pins API to one instance; AWS EFS may allow multiple API tasks but export lock/concurrency must be tested. Move chain state/anchor to a shared, immutable object store or DB-backed design before claiming stateless horizontal scaling. Worker scaling is closer to safe (BLMOVE), but verify claim/retry semantics under concurrency. |
| 21 | Heavy work in job queue | **Implemented** | Yes | Intake writes ticket + Redis queue; worker uses BLMOVE, processing list, heartbeat, retries/abandonment, notify queue/DLQ. This is a real strength. |
| 22 | Keep servers stateless | **Partial** | Yes, same constraint as #20 | DB/Redis externalize most state; local WORM + anchor and fastembed cache are the exceptions. Fastembed cache is performance-only; WORM/anchor is correctness/audit-critical. |
| 23 | Add load balancing | **Out of app; in hosted spec** | Yes for hosted | Render/Cloudflare or AWS ALB provide LB; app has `/health` and `/metrics`. Need hosted smoke and `/health` semantics under worker degradation. Not needed for localhost demo. |
| 24 | Circuit breakers | **Implemented (LLM)** | Yes | `app/agent.py` has per-provider circuit breakers for Groq/OpenRouter/paid with failover metrics; timeouts and retryable errors exist. No generic DB/Redis/HTTP circuit breaker; Redis revocation is fail-closed by design. |
| 25 | Idempotency keys | **Implemented** | Yes | `POST /v1/tickets` and `/v1/intake/webhook` require idempotency keys; replay returns existing ticket with marker. Payment double-charge scenario is N/A; approval state transitions are guarded. |
| 26 | Automated backups | **Partial / Gap** | **Yes, highest priority** | Local repo has `scripts/backup_db.sh`/`restore_db.sh` and prod-sim verified manual round-trip, but no scheduled automated backups/PITR in the local stack. Cloud spec uses Render Postgres PITR or RDS automated backups/PITR, but must be configured and restore-drilled; document RPO/RTO. Audit/WORM/anchor backups also need copy/retention. |
| 27 | Structured logging | **Implemented / partial** | **Yes** | Shared `JsonFormatter` now emits valid JSON for API and worker; API request middleware logs `event`, `request_id`, method, bounded route, status, duration_ms. Worker messages are still f-strings and correlation IDs are not propagated into worker logs; add field-based worker logging/redaction later. |
| 28 | OpenTelemetry tracing | **Gap** | Yes (medium priority) | No OTel SDK/instrumentation. Correlation ID header and JSON request logs only. Add OTel for FastAPI, httpx/LLM calls, psycopg, Redis, and worker/MCP spans with trace-ID propagation; export to cloud OTLP collector. Valuable for diagnosing worker/LLM latency and hosted ops. |
| 29 | API timeouts | **Partial / improved** | Yes | LLM HTTP calls, MCP tool, JWKS (10s), S3 (30s) already had timeouts; DB connect timeout (`DB_CONNECT_TIMEOUT_SECONDS`, default 5) and API Redis connect/socket timeouts (`REDIS_*`, default 5) plus auth revocation 2s are now explicit. Still no global API request timeout, DB statement timeout, or documented edge timeout policy; configure at proxy/DB and verify worker abandonment. |
| 30 | Integration tests | **Implemented (strong)** | Yes | pytest, 33-group offline checker, mock eval, Playwright E2E, prod-sim verify, backup/restore smoke, held-out runner. Gaps: hosted smoke, real IdP/LLM/S3 contract tests, and automated restore drill in CI. Keep historical eval reports. |
| 31 | Automated rollbacks | **Gap** | **Yes for hosted** | No deployment/CD pipeline yet. Add health-gated deploys, canary/blue-green or ECS deployment circuit breaker + previous task definition rollback, Render deploy rollback, migration/rollback policy, and audit-signing-key compatibility plan. App behavior rollback alone is not enough if schema/audit format changes. |
| 32 | Monitor p95 API latency | **Implemented / partial** | **Yes** | `http_request_duration_seconds` histogram labels bounded method/route/status; API middleware records every request; `TriageApiP95LatencyHigh` alert fires above 2s for 5m. Still need a hosted dashboard/SLO and worker/LLM latency panels; avoid high-cardinality IDs in labels. |

## Closing advice assessment

> “Don’t put everything in on day one. Secure + backups first, then fast, and scale when users grow. Done — app is production ready.”

- **Beneficial:** prioritizing security and backups before micro-optimizations is right; delaying horizontal scaling until load/evidence demands it is right; shipping a focused slice beats overbuilding.
- **Incomplete/risky:** “secure + backups” is not enough to be “production ready.” For this project, **audit evidence, fail-closed gates, human approval, restore drills, deployment rollback, monitoring, and documented limits** are day-one requirements, not later optimizations. Security is continuous, not a one-time phase. Performance work should follow measurement, not reflexively add caches.
- **Correct order for this repo:** (1) deployment + secrets + OIDC/MFA + rate limiting + audit storage + backups/restore drill; (2) structured logs + p95/metrics + alerting + rollback; (3) pagination/Redis pipelining/compression and other performance work after real load measurements; (4) horizontal scaling only after removing local WORM/anchor state or proving shared EFS locks.

## Priority actions derived from the audit

Implementation status after the 2026-12-27 hardening increment:

1. **Done in code:** S3 Object Lock checksum header (`Content-MD5`), offset pagination + `next_offset`/`has_more`, optional Redis app rate limiter, structured JSON logging + request correlation/duration logs, HTTP p95 histogram + Prometheus alert, DB/Redis connect/socket timeouts, Caddy zstd/gzip compression.
2. **Still infrastructure work:** managed-DB role creation check, cloud image build, hosted smoke script, automated backups/PITR + restore drill, deployment rollback/canary, direct-origin protection, live Object Lock bucket verification, static S3 credentials/task-role support.
3. **Still code/roadmap:** OTel tracing and worker correlation/field logs; worker/LLM latency dashboard; cursor/keyset pagination and Redis claim batching; global API request/DB statement timeouts; stateful WORM/anchor remains the blocker for true horizontal API scaling.
4. **Leave N/A/UI-polish items out** unless a concrete requirement appears: lazy images, WebP, skeleton loaders, optimistic approvals, Argon2 local passwords, cookies, page transitions.
