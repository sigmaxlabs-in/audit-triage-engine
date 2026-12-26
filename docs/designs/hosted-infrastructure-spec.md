# Hosted infrastructure spec: Render pilot vs AWS regulated pilot

Status: reference deployment specification (2026-12-27). This is a deployment specification, not a claim that the application is hosted, production-certified, or GxP validated.

Related: [`docs/PRODUCTION_READINESS.md`](../PRODUCTION_READINESS.md), [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md), [`docs/THREAT_MODEL.md`](../THREAT_MODEL.md), [`docs/OPERATIONS.md`](../OPERATIONS.md), [`docs/DATA_HANDLING.md`](../DATA_HANDLING.md), [`docs/designs/production-readiness-checklist-audit.md`](production-readiness-checklist-audit.md).

## 1. Decision summary

| Route | Use it for | Do not use it for |
|---|---|---|
| **A. Render + Cloudflare + managed Postgres** | Fast hosted pilot, interview demo, small design-partner trial; lowest ops burden | Regulated production requiring separate WORM/anchor volumes, zero-downtime disk-backed API, or independently object-locked chain-head anchor without code changes |
| **B. AWS ECS/Fargate + RDS pgvector + ElastiCache + S3 Object Lock** | Regulated/enterprise pilot; private networking, KMS, PITR, multi-AZ, audit evidence controls | A cheap demo; single-AZ baseline is materially more expensive and operationally heavier than Route A |

**Recommendation:** use **Route A** to get a real hosted pilot quickly, and **Route B** only when a buyer needs enterprise/regulated controls or when the app's audit-anchor/S3 gaps below are closed. Neither route is a full eQMS replacement; both keep the project positioned as an intake/triage/evidence gate beside an existing quality system.

## 2. Current application constraints that shape deployment

These are concrete gaps/adaptations, not hypothetical concerns:

1. **Cloud builds must solve the Dockerfile named contexts.** `Dockerfile` copies `docs`, `evals`, and `tests` via named BuildKit contexts supplied by `docker-compose.yml`. Render/ECS build systems will not provide those contexts. Either build in CI with Buildx named contexts and push the resulting image to a registry, or add a cloud Dockerfile/variant that includes those directories in the root context (and updates `.dockerignore`).
2. **Local WORM chain state needs durable storage.** `AUDIT_WORM_DIR` must survive restarts/deploys for chain continuity. Render persistent disks are single-instance, one disk per service, and block zero-downtime deploys. AWS Fargate can mount EFS, but concurrent export locking must be tested.
3. **Separate chain-head anchor is not automatically available on Render.** Render supports one persistent disk per service; the current app expects `AUDIT_WORM_DIR` and `AUDIT_CHAIN_HEAD_ANCHOR` to be independently controlled. A single Render disk does not meet that separation. AWS EFS can provide separate paths, but true independent immutability still needs a separate bucket/account or a code enhancement.
4. **S3 Object Lock checksum header is now implemented; live-bucket verification is still required.** `S3AuditSink` now sends `Content-MD5` (covered by `tests/test_audit_worm.py`); S3 Object Lock requires a checksum header for retained uploads. S3 default retention must be enabled on the bucket because the sink does not send per-object retention headers. Verify with a real Object Lock bucket during the hosted smoke.
5. **S3 credentials are static env vars.** `S3AuditSink` reads `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`; it does not use an ECS task role/credential chain. Use a dedicated IAM user limited to `s3:PutObject` on the audit prefix and rotate keys, or add task-role credential support.
6. **Managed Postgres role creation must be verified.** `init_db()` creates/alters the `mcp_ro` role and grants/revokes privileges. Confirm the managed Postgres user can create/alter roles; if not, pre-create the role/grants or add a migration path.
7. **No browser OIDC login flow in the console.** The console sends `X-API-Key`; the API accepts `X-API-Key: oidc:<jwt>` or `Authorization: Bearer <jwt>`. A user must obtain an OIDC token externally and paste `oidc:<jwt>` into the console key field. Tokens expire; there is no refresh or IdP redirect. This is acceptable for a demo/operator pilot, not a polished reviewer SSO experience.
8. **OIDC claim mapping is IdP-specific.** The validator requires `aud`, `exp`, `iss`, `sub`; reads roles from `roles`, `groups`, or `realm_access.roles`; and treats MFA as true only for `mfa_verified=true` or `amr` containing `mfa`. Cognito access tokens do not carry `aud` by default and use `cognito:groups`; use ID tokens or add a pre-token Lambda/claim mapping, and configure real MFA. Do not reuse the prod-sim attribute mapper as real MFA.
9. **Monitoring is not hosted by default.** The compose Prometheus/Alertmanager/alert-sink stack does not exist on Render or ECS unless deployed separately. Use provider metrics/logs plus an external uptime check; add Prometheus/Grafana/CloudWatch alarms for worker heartbeat, queue backlog, and abandonment.
10. **Verification is local-only today.** `scripts/verify_prod_sim.sh` targets the localhost prod-sim stack. A hosted smoke script/runbook is needed for TLS, origin restriction, OIDC/MFA, console, intake webhook, worker triage, approval, audit export, Object Lock retention, alerting, and restore drills.
11. **Cloudflare does not hide the Render origin by itself.** The Render `*.onrender.com` URL remains reachable unless restricted at the provider; test whether inbound IP rules are available on the selected plan. For strict origin lockdown, use Cloudflare Tunnel/cloudflared in front of a private service, or AWS with security groups restricted to Cloudflare IP ranges.
12. **No downstream execution, retention/deletion automation, real e-signature, or formal validation.** Keep these explicitly as limits/non-goals; `docs/MANUAL_EXECUTION.md` remains the handoff procedure.

## 3. Route A: Render + Cloudflare + managed Postgres

### 3.1 Topology

```text
Browser / API client
        |
        v
Cloudflare DNS + TLS + WAF/rate limit + Access (console gate)
        |
        v
Render Web Service (FastAPI, Docker) ---- Persistent disk (/var/lib/audit-worm + anchor path) [single instance]
        |   |                                      |
        |   +--> Render Key Value (Redis-compatible, TLS/auth, persistence)
        |   +--> Managed Postgres 16 + pgvector (Render Postgres, Neon, or Supabase)
        |   +--> S3 Object Lock bucket + KMS (signed audit bundle copies)
        +--> Render Background Worker (same image, `python -m workers.triage_worker`)
                    |
                    +--> MCP stdio subprocess (mcp_ro DB role) + LLM provider + notification webhook
External IdP (Entra/Okta/Auth0/Keycloak) --> OIDC issuer/JWKS for API auth
```

### 3.2 Services and sizing

| Component | Exact service | Pilot sizing / notes |
|---|---|---|
| Edge | Cloudflare Free or Pro | DNS, TLS Full (strict), proxy, WAF managed rules, rate limiting, Access for `/console`; origin lockdown caveat above |
| API | Render Web Service (Docker) | `1c-2g` ($25/mo) recommended; `0.5c-512mb` ($7/mo) for lean demo only. Health check `/health`. Single instance if disk attached. |
| Worker | Render Background Worker (Docker) | `1c-2g` ($25/mo) recommended; `0.5c-512mb` ($7/mo) lean. No inbound traffic. Start command `python -m workers.triage_worker`. |
| Queue/claims/revocation | Render Key Value | 256 MB paid ($10/mo) with disk-backed persistence; do not use free 25 MB in-memory for production |
| Database | Render Postgres | `0.5c-1g` $19/mo + 10 GB storage $3/mo; PITR window 7 days on Pro (verify current plan terms). Alternative: Neon Launch (usage-based; example ~$16/mo compute+storage; 7-day restore at $0.20/GB-mo) or Supabase Pro ($25/mo incl. Micro compute + daily backups; PITR add-on $100/mo for 7 days) |
| Durable WORM state | Render Persistent Disk | 1 GB minimum ($0.25/GB-mo); one disk only; mounts e.g. `/var/lib/audit-worm`; chain anchor path on same disk is **not independently separated** |
| Immutable audit copy | AWS S3 Object Lock bucket + KMS | Standard storage $0.023/GB-mo + KMS ~$1/key/mo; **requires checksum header code fix before use**; set bucket default retention matching records policy |
| Identity | Existing IdP (Entra ID/Okta/Auth0/Keycloak) | App validates OIDC tokens; configure issuer/audience/JWKS and real MFA for approver/admin |
| Observability | Render logs/metrics + uptime check; optional Grafana Cloud/private Prometheus | Worker heartbeat/backlog alerts are not automatic; add alerts before pilot |
| Secrets | Render environment/secret variables | Never commit `.env`; generate signing key, webhook secrets, DB/Redis credentials |

### 3.3 Cost estimate (USD/month, list prices checked 2026-12; exclude LLM usage, domain, IdP fees, tax)

| Line | Lean demo | Recommended pilot |
|---|---:|---:|
| Render workspace (Hobby / Pro) | $0 | $25 |
| API web service (`0.5c-512mb` / `1c-2g`) | $7 | $25 |
| Background worker (`0.5c-512mb` / `1c-2g`) | $7 | $25 |
| Render Postgres compute (`0.5c-1g`) | $19 | $19 |
| Postgres storage (5 GB / 10 GB × $0.30) | $1.50 | $3 |
| Render Key Value 256 MB | $10 | $10 |
| Persistent disk 1 GB × $0.25 | $0.25 | $0.25 |
| S3 Object Lock + KMS (small volume) | ~$2 | ~$2 |
| Cloudflare (Free / Pro) | $0 | $25 |
| Bandwidth/overage allowance | ~$0-5 | ~$0-10 |
| **Estimated total** | **~$47-52** | **~$134-145** |

Using Neon Launch instead of Render Postgres keeps the recommended pilot roughly in the same $130-150 range; Supabase Pro with PITR adds about $100/mo. LLM provider spend is variable and separate; budget for paid fallback/SLA/DPA if used beyond free tiers.

### 3.4 Deployment steps (Route A)

1. **Prepare cloud image:** either set up a CI build that runs `docker buildx build` with named contexts `docs`, `evals`, `tests` and pushes to a registry Render can pull, or add a cloud Dockerfile that copies those directories from the repository root.
2. **Create Cloudflare zone:** add domain, set nameservers, enable TLS Full (strict), proxy, WAF managed rules, rate limiting; create Cloudflare Access policy for `/console`; keep `/v1/intake/webhook` reachable by HMAC clients through WAF/rate limits.
3. **Provision Postgres:** create Render Postgres (or Neon/Supabase project), confirm `vector` extension and pgvector version, enforce TLS, enable backups/PITR, test restore into a scratch database. Verify the app DB user can create/alter `mcp_ro`; otherwise pre-create it.
4. **Provision Key Value:** create paid 256 MB instance with persistence/TLS; build `REDIS_URL` with auth token.
5. **Provision audit storage:** create S3 bucket with versioning + Object Lock + default retention + Block Public Access + SSE-KMS; create dedicated IAM user with only `s3:PutObject` on `audit-exports/*`; store keys in Render secrets. Apply the checksum-header code fix before enabling this sink.
6. **Configure IdP:** create OIDC app/client; add roles `submitter` and `approver` (optionally `admin`); require real MFA for approver; map claims to `roles`/`groups`/`realm_access.roles` and `mfa_verified` or `amr: ["mfa"]`; record issuer, audience, JWKS URL.
7. **Create Render services:** API web service (Docker, `/health`, persistent disk mounted for WORM), worker (same image, worker command), env/secrets from matrix below. Do not set `LLM_MOCK_MODE`, static API keys, or dev tokens in production.
8. **Bootstrap database and SOPs:** let API run `init_db()` once; run `scripts/reingest_sops.py` as a one-off/worker bootstrap; verify ticket submission and retrieval.
9. **Configure audit WORM:** ensure the disk mount is persistent; set WORM dir and anchor path; because Render has one disk, either accept same-disk anchor as a documented pilot limitation or use Route B/close the gap with separate immutable anchor support.
10. **Configure monitoring/alerting:** enable Render health checks/log alerts; add external uptime check on `/health`; optionally deploy a private Prometheus/Alertmanager service or Grafana Cloud agent; alert on stale worker heartbeat, backlog, and pending approvals past SLA.
11. **Run hosted smoke:** verify TLS/HSTS, Cloudflare Access, OIDC token roles/MFA, console with `oidc:<jwt>`, HMAC intake webhook, worker triage, approval/rejection, audit export, S3 Object Lock retention metadata, WORM verification, and backup restore.
12. **Cutover:** point DNS through Cloudflare; disable direct-origin access if plan permits; test bypass attempts; record RPO/RTO and restore evidence.

## 4. Route B: AWS ECS/Fargate + RDS pgvector + ElastiCache + S3 Object Lock

### 4.1 Topology

```text
Cloudflare (DNS/TLS/WAF/Access) or CloudFront + AWS WAF
        |
        v
ALB (HTTPS, ACM or Cloudflare origin cert; SG restricted to Cloudflare ranges if proxied)
        |
        v
ECS Fargate API service (Express Mode or standard ECS service) -- EFS (/var/lib/audit-worm + /var/lib/audit-anchor)
        |   |                                      |
        |   +--> RDS PostgreSQL 16 + pgvector (private subnets, KMS, PITR, Multi-AZ for prod)
        |   +--> ElastiCache Valkey/Redis (private subnets, TLS + auth token, persistence/backups)
        |   +--> S3 Object Lock audit-export bucket + KMS (dedicated IAM principal, checksum fix required)
        |   +--> Secrets Manager + KMS
        +--> ECS Fargate worker service (no ingress, same image)
                    |
                    +--> MCP stdio subprocess (mcp_ro RDS role) + LLM provider + notification webhook
CloudWatch Logs/Metrics/Alarms/SNS/PagerDuty; ECR; CloudTrail/GuardDuty/Security Hub optional enterprise add-ons
External IdP (Entra ID/Okta/Keycloak/Cognito) --> OIDC issuer/JWKS for API auth
```

### 4.2 Services and sizing

| Component | Exact service | Pilot sizing / notes |
|---|---|---|
| Edge | Cloudflare Free/Pro or CloudFront + AWS WAF | Prefer one WAF/edge layer; restrict ALB to Cloudflare IPs if proxied, or use CloudFront origin access |
| Ingress | ALB (ECS Express Mode creates one; can share ALB across Express services) | HTTPS listener; health check `/health`; $16.43/mo + ~$5.84/LCU + ~$7.30 for 2 public IPv4s |
| API compute | ECS Fargate (Express Mode for API, or standard ECS service + ALB) | 0.5 vCPU/1 GB ~$18.02/mo per task; run 2 tasks across AZs for HA. Express Mode initially lacks EFS UI setup; add EFS volume via custom task definition revision or use standard ECS service |
| Worker compute | Standard ECS Fargate service | 0.5 vCPU/1 GB ~$18.02/mo per task; no load balancer; command `python -m workers.triage_worker` |
| Database | RDS for PostgreSQL 16 with pgvector | `db.t4g.small` Single-AZ $23.36/mo + 20 GB gp3 $2.30; Multi-AZ `db.t4g.small` ~$46.72 + 20 GB ~$4.60. Confirm pgvector extension version and filtered ANN recall; enable automated backups/PITR, KMS encryption, private subnets |
| Queue/claims/revocation | ElastiCache for Valkey (preferred over Redis OSS for cost) | `cache.t4g.micro` Valkey ~$9.34/mo single; `cache.t4g.small` ~$14.97/mo; Multi-AZ doubles nodes. Enable encryption in transit/at rest, auth token, multi-AZ/backups; verify AOF/persistence behavior for queue/revocation keys |
| WORM/anchor filesystem | Amazon EFS | Encrypted, mount targets in private subnets, access point(s), transit encryption; ~$0.30/GB-mo, minimal pilot <$2/mo. Use separate access points/root paths for WORM and anchor; true independent immutability still needs separate account/bucket or code change |
| Immutable audit copy | S3 Object Lock bucket + KMS | $0.023/GB-mo + requests; create bucket with Object Lock/versioning/default retention; dedicated IAM user with `PutObject` only; apply checksum-header code fix; consider separate bucket/account for anchor once supported |
| Secrets | AWS Secrets Manager + KMS | $0.40/secret/mo; budget 8-10 secrets = ~$3-5/mo; inject into ECS task definition |
| Registry/build | ECR + GitHub Actions OIDC role | ECR $0.10/GB-mo; build image in CI with named contexts; pin digest; scan |
| Network | VPC 2 AZ, public/private subnets, NAT Gateway | NAT $32.85/mo per AZ + data; single NAT pilot ~$38-43; 2 NAT HA ~$76-86. Add VPC gateway endpoint for S3 (free) and consider interface endpoints vs NAT |
| Observability | CloudWatch Logs/Metrics/Alarms + SNS/PagerDuty; optional Prometheus/Grafana | Budget $10-20/mo logs/alarms for pilot; alert on worker heartbeat, backlog, 5xx, RDS/Redis health, audit export failures |
| Identity | Existing IdP (Entra/Okta) or Cognito | Real MFA; Cognito needs token/claim adaptation as noted above; existing enterprise IdP is lower-friction |
| Compliance add-ons | CloudTrail, Config, GuardDuty, Security Hub, Backup, WAF logs | Optional/likely for enterprise; budget +$50-150/mo and validate with security |

### 4.3 Cost estimate (USD/month, us-east-1 on-demand list prices checked 2026-12; exclude LLM usage, domain, IdP fees, tax, support)

| Line | Single-AZ pilot | Multi-AZ production-like pilot |
|---|---:|---:|
| Fargate API (0.5 vCPU/1 GB; 1 / 2 tasks) | $18.02 | $36.04 |
| Fargate worker (0.5 vCPU/1 GB; 1 task) | $18.02 | $18.02 |
| ALB + ~1 LCU + 2 public IPv4 | $29.57 | $29.57 |
| RDS PostgreSQL (`db.t4g.small`; Single-AZ / Multi-AZ) + 20 GB gp3 | $25.66 | $51.32 |
| ElastiCache Valkey (`cache.t4g.micro` / 2 × `cache.t4g.small`) | $9.34 | $29.94 |
| NAT Gateway (1 AZ / 2 AZ) + modest data | $37.85-42.85 | $75.70-85.70 |
| EFS (minimal) | $0.30 | $0.30 |
| S3 Object Lock + KMS + requests | ~$2-5 | ~$2-5 |
| Secrets Manager + KMS | ~$4.20 | ~$4.20 |
| CloudWatch Logs/metrics/alarms | $10-20 | $20 |
| ECR | $0.20 | $0.20 |
| Cloudflare Pro (optional; Free $0) | $0-25 | $25 |
| **Estimated total** | **~$155-190** | **~$295-360** |

Lean single-AZ variant with a `db.t4g.micro` and 0.25 vCPU/0.5 GB worker comes closer to $120-150/mo but has less headroom for pgvector/HNSW and embedding work. Add roughly $50-150/mo for enterprise security/compliance add-ons, plus LLM provider usage, domain, IdP, and third-party penetration testing/validation.

### 4.4 Deployment steps (Route B)

1. **Landing zone/IaC:** provision with Terraform or CloudFormation: VPC across 2 AZs, public/private subnets, route tables, single NAT (pilot) or NAT per AZ (HA), security groups, ECR repo, KMS keys, Secrets Manager secrets, S3 Object Lock bucket, EFS, RDS subnet/parameter groups, ElastiCache subnet group.
2. **Build image:** in GitHub Actions, run Buildx with `docs`, `evals`, `tests` named contexts, scan, push to ECR, pin image digest. Do not deploy unpinned latest.
3. **Provision RDS:** create PostgreSQL 16 with pgvector, private subnets, KMS encryption, automated backups/PITR, Multi-AZ for production; create `triage` DB and app user; verify `CREATE EXTENSION vector` and `mcp_ro` role creation; test restore.
4. **Provision ElastiCache:** create Valkey cluster in private subnets with TLS + auth token, multi-AZ/backups; store token in Secrets Manager; verify queue/revocation persistence behavior and memory policy (no eviction of queue/revocation keys).
5. **Provision EFS and S3:** create encrypted EFS with access points for `/var/lib/audit-worm` and `/var/lib/audit-anchor`; allow NFS from ECS task SG. Create S3 bucket with Object Lock/default retention/SSE-KMS/Block Public Access; create dedicated IAM writer user or add task-role support; apply checksum-header code fix; record retention mode/period with compliance.
6. **Provision IdP:** configure OIDC app, roles, MFA, claim mapping; store issuer/audience/JWKS in env. For Cognito, use ID tokens or pre-token mapping and test MFA claim behavior.
7. **Create ECS services:** API (ECS Express Mode or standard ECS service with ALB, EFS volume mount via task definition, desired count 2 for HA) and worker (standard ECS service, no ALB). Inject Secrets Manager values; set `ENV=prod`, `AUDIT_*`, `OIDC_*`, `REDIS_URL`, `DATABASE_URL`, LLM keys. No static keys/mock mode.
8. **Bootstrap DB/SOPs:** run app `init_db()` via one-off ECS task; ingest SOPs via one-off task; verify mcp_ro SELECT-only behavior and absence of `audit_events` access.
9. **Wire edge:** ALB HTTPS with ACM/Cloudflare origin cert; Cloudflare DNS/proxy/WAF/Access; restrict ALB SG to Cloudflare IP ranges if proxied; test origin bypass; enable HSTS/redirect.
10. **Observability/security:** CloudWatch log groups with retention; alarms for worker heartbeat, backlog, API 5xx, RDS/Redis/ALB health, audit export failures; SNS/PagerDuty; enable CloudTrail (and optionally GuardDuty/Security Hub/Config); record baseline.
11. **Backups/DR:** verify RDS PITR restore into scratch DB; test EFS/S3 audit export verification; document RPO/RTO; run backup/restore drill; verify S3 Object Lock retention via `HeadObject`.
12. **Hosted smoke and cutover:** test TLS, OIDC/MFA, console with `oidc:<jwt>`, submit/triage/approve/reject, audit export + Object Lock, WORM/anchor verification, alert delivery, and failed-start guard. Enable DNS; monitor first week; retain evidence.

## 5. Environment matrix

`Required` means required by `ENV=prod` startup/runtime. Use the provider's secret store; never commit values. Static dev keys and mock mode must be absent in hosted prod.

| Variable | Required | Purpose | Route A (Render) | Route B (AWS) | Notes |
|---|---|---|---|---|---|
| `ENV` | Yes | Production guards/auth mode | `prod` | `prod` | Rejects static keys, requires OIDC/MFA/signing key |
| `DATABASE_URL` | Yes | App DB connection | Render/Neon/Supabase URL with TLS | RDS endpoint URL with `sslmode=require`/`verify-full` | Secret Manager/Render secret; app user needs role-create or pre-created `mcp_ro` |
| `MCP_DATABASE_URL` | Yes | Read-only MCP DB connection | Same DB, `mcp_ro` role | Same RDS, `mcp_ro` role | Secret; must be `mcp_ro`, not app user |
| `MCP_RO_PASSWORD` | Yes | Creates/rotates `mcp_ro` role | Secret | Secrets Manager | If managed DB cannot create roles, pre-create and remove/disable this rotation path |
| `REDIS_URL` | Yes | Queue/claims/revocation/heartbeat | Render Key Value URL with auth/TLS | ElastiCache endpoint URL with auth/TLS | `rediss://...`; fail-closed revocation checks need Redis |
| `OIDC_ISSUER` | Yes | Token issuer | IdP issuer URL | IdP issuer URL | Must match token `iss` |
| `OIDC_AUDIENCE` | Yes | Token audience | IdP API audience/client ID | IdP API audience/client ID | Cognito access tokens need adaptation; ID tokens have `aud` |
| `OIDC_JWKS_URL` | Yes | Signing keys | IdP JWKS URL | IdP JWKS URL | Must be reachable from API/worker |
| `OIDC_JWKS_CACHE_SECONDS` | No | JWKS cache TTL | `0` (strict/fail closed) or short TTL | `0` or short TTL | `0` detects retired keys immediately but fails closed on IdP outage; document tradeoff |
| `MFA_REQUIRED_ROLES` | Yes | Roles requiring MFA claim | `approver,admin` (must include `approver`) | `approver,admin` | Startup guard rejects missing `approver` |
| `AUDIT_SIGNING_KEY` | Yes | HMAC for audit bundles/WORM | Generated 32+ char secret | Secrets Manager | Rotation requires re-export/verification plan; old bundles need old key |
| `AUDIT_WORM_ENABLED` | Yes | Append-only WORM JSONL | `true` | `true` | Persist directory |
| `AUDIT_WORM_DIR` | Yes | WORM log path | `/var/lib/audit-worm` (Render disk) | `/var/lib/audit-worm` (EFS) | Single API instance on Render; test concurrent export locks on EFS |
| `AUDIT_CHAIN_HEAD_ANCHOR` | Yes in prod with local WORM | Separate chain-head/count anchor file | `/var/lib/audit-anchor/head.jsonl` | `/var/lib/audit-anchor/head.jsonl` (EFS) | Render one-disk constraint means not independently separated; AWS EFS separate path still not independent account |
| `AUDIT_EXPORT_PROVIDER` | Yes if using object lock | Audit sink | `s3` | `s3` | `local` only for local WORM+anchor; for hosted use `s3` |
| `AUDIT_EXPORT_BUCKET` | Yes for s3 | Object Lock bucket | S3 bucket | S3 bucket | Bucket must have Object Lock default retention; code checksum fix required |
| `AUDIT_EXPORT_REGION` | Yes for s3 | S3 region | e.g. `us-east-1` | e.g. `us-east-1` | Match bucket region |
| `AUDIT_EXPORT_ENDPOINT` | No | S3-compatible endpoint | empty | empty | Only for non-AWS S3-compatible storage |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | Yes for current s3 sink | S3 SigV4 credentials | Secret | Secrets Manager or task-role code enhancement | Dedicated IAM user limited to `s3:PutObject` on prefix; do not use admin keys |
| `AUDIT_RETENTION_DAYS` | No | App retention default | `2555` or policy value | `2555` or policy value | App default 7 years; align S3 Object Lock default retention and records policy |
| `SUBMITTER_API_KEY` | No (must be unset/disabled) | Dev static auth | unset | unset | Static keys rejected in prod; keep absent |
| `APPROVER_TOKENS` | No (must be unset/disabled) | Dev approver tokens | unset | unset | Static tokens rejected in prod; keep absent |
| `CONSOLE_BASIC_AUTH` | No | Basic gate for `/console` | Random secret as defense-in-depth behind Cloudflare Access | Random secret behind WAF/Access if `/console` exposed | Console still needs OIDC token in API-key field (`oidc:<jwt>`) |
| `RATE_LIMIT_PER_MINUTE` | No | App-level Redis fixed-window per-client limit | e.g. `120` (or `0` if edge limit is the only limit) | e.g. `120` | `/health` and `/metrics` exempt; fail-open on Redis errors; use edge/WAF for hard limits |
| `DB_CONNECT_TIMEOUT_SECONDS` | No | DB connect timeout | `5` | `5` | Fails fast on DB outage; default 5 |
| `REDIS_CONNECT_TIMEOUT_SECONDS` / `REDIS_SOCKET_TIMEOUT_SECONDS` | No | API Redis timeouts | `5` / `5` | `5` / `5` | Worker keeps long `BLMOVE` wait; auth revocation client uses 2s |
| `INTAKE_WEBHOOK_SECRET` | Yes if webhook enabled | HMAC for `/v1/intake/webhook` | Secret | Secrets Manager | Require timestamp/idempotency; rotate plan |
| `NOTIFY_WEBHOOK_URL` | No | Approval notification target | Secret/config | Secrets Manager | Off if unset; verify egress/TLS |
| `NOTIFY_WEBHOOK_SECRET` | No (required with URL) | HMAC for notifications | Secret | Secrets Manager | Worker retries/DLQ |
| `GROQ_API_KEY` | Variable | Primary LLM | Render secret | Secrets Manager | Real provider needed for live triage |
| `OPENROUTER_API_KEY` / `OPENROUTER_MODEL` | Optional | Free/fallback LLM | Render secret/model | Secrets Manager/model | Failover behavior |
| `PAID_LLM_API_URL` / `PAID_LLM_API_KEY` / `PAID_LLM_MODEL` / `PAID_LLM_TIMEOUT_SECONDS` | Optional | Paid OpenAI-compatible fallback | Render secret | Secrets Manager | Data-processing/DPA review before enabling |
| `LLM_MOCK_MODE` | No (must be unset) | Deterministic mock | unset | unset | Refused in prod |
| `E_SIGNATURE_PROVIDER` | No | Placeholder hook | unset | unset | No real e-signature integration; do not claim it |
| `ALERT_SINK_FILE` | No | Local alert-sink path | n/a | n/a | Not used in hosted route unless deploying local alert-sink |

## 6. Deployment acceptance checklist (both routes)

- [ ] Image built from pinned commit/digest; no secrets in image, env files, or Git.
- [ ] `ENV=prod` startup succeeds only with OIDC/MFA/signing key; intentionally bad config fails closed.
- [ ] TLS/HSTS/redirect verified; origin bypass tested; `/console` gated; HTTP methods/limits checked.
- [ ] Edge/API rate limiting enabled for `/v1/intake/webhook`, auth failures, and console/API; direct origin restricted or documented.
- [ ] OIDC submitter vs approver roles; approver without MFA gets 403; static keys 401.
- [ ] Console works with `oidc:<jwt>` (document token acquisition/expiry; no refresh).
- [ ] Submit ticket -> worker triage -> expected route; injection/citation/HITL eval gate rerun against hosted URL.
- [ ] Approval requires `reviewed_evidence: true`; reject requires reason; audit rows recorded.
- [ ] Audit export signed; WORM chain + anchor verification passes; S3 object has retention metadata (Object Lock); tamper/truncation test fails as expected.
- [ ] Backups/PITR restore drill succeeds; RPO/RTO documented; automated backup schedule configured.
- [ ] Worker heartbeat/backlog/SLA alerts and HTTP p95 API latency alerts delivered to on-call/webhook; structured JSON logs with correlation IDs are searchable/redacted; retention set; OTel tracing or documented gap.
- [ ] Health-gated deploy + rollback/canary procedure tested (ECS deployment circuit breaker/previous task definition or Render rollback); schema/audit-key compatibility documented.
- [ ] Request/DB/Redis/edge timeouts configured; worker abandonment/retry bounds verified under timeout.
- [ ] Ticket list cursor pagination and Redis claim batching evaluated for pilot queue volume.
- [ ] MCP `mcp_ro` is SELECT-only and cannot read `audit_events` or write.
- [ ] Known limits recorded: synthetic evals, no automatic execution, no retention/deletion automation, no GxP validation, hosted anchor separation gap on Route A, static S3 keys/checksum gap until fixed, no horizontal API scaling while WORM/anchor is local state.

## 7. Pricing and source notes

List prices were checked on 2026-12-27 from vendor pages and 2026 comparisons; re-check before purchase. Key sources:

- Render pricing and persistent disk limits: <https://render.com/pricing>, <https://render.com/docs/disks>
- Neon pricing: <https://neon.com/pricing>; Supabase pricing: <https://supabase.com/pricing>
- AWS ECS Express Mode overview/customization: <https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-overview.html>, <https://docs.aws.amazon.com/AmazonECS/latest/developerguide/express-service-work.html>
- AWS Fargate/ALB/NAT/RDS/S3/ElastiCache price references and 2026 cost breakdowns (us-east-1 list prices; confirm with AWS Pricing Calculator): <https://aws.amazon.com/fargate/pricing/>, <https://aws.amazon.com/elasticache/pricing/>, <https://aws.amazon.com/s3/pricing/>
- S3 Object Lock upload/checksum and default retention: <https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock-managing.html>, <https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock-configure.html>
- ECS EFS task definition: <https://docs.aws.amazon.com/AmazonECS/latest/developerguide/specify-efs-config.html>
