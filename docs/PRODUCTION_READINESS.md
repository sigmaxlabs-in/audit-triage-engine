# Production-readiness matrix

| Capability | Evidence / command | Status | Limit |
|---|---|---|---|
| Prod env guards (ENV aliases, OIDC, MFA, signing key, anchor) | `scripts/verify_prod_sim.sh`, `pytest tests/test_auth_prod.py tests/test_audit_worm.py` | Implemented + prod-sim verified | Local smoke only; no live IdP |
| TLS reverse proxy + HTTP redirect + console gate | `scripts/verify_prod_sim.sh` (Caddy CA, Basic auth) | Implemented + prod-sim verified | Local CA; requires front-door strategy for hosted public use |
| Local OIDC + MFA claim mapping | `scripts/verify_prod_sim.sh` (approver-mfa 200, approver-nomfa 403) | Prod-sim verified with local Keycloak | Attribute-mapped claim, not real TOTP/WebAuthn; demo credentials generated locally |
| Static keys rejected in prod | `scripts/verify_prod_sim.sh` | Implemented + verified | Dev/test still accepts static keys by design |
| WORM signing + chain + anchor | `scripts/verify_prod_sim.sh`, `tests/test_audit_worm.py` | Implemented + verified | Anchor file only as strong as mount/permissions; operator must use separate append-only storage |
| Audit export consistency | `tests/test_security_hardening.py` (REPEATABLE READ), prod-sim export verify | Implemented + verified | Single-node local DB |
| Alert delivery | `alertmanager.yml` -> `alert-sink`; prod-sim verify test alert | Implemented + verified | Local webhook sink; no real paging/on-call |
| API rate limiting | `app/rate_limit.py`, `tests/test_rate_limit.py`; `RATE_LIMIT_PER_MINUTE` | Implemented (opt-in) | Disabled by default; fail-open on Redis errors; edge/WAF limits still required for hosted prod |
| Structured logs + HTTP p95 | `app/logging_utils.py`, `app/metrics.py`, `prometheus_alerts.yml`; `tests/test_observability.py` | Implemented + unit verified | Worker logs still f-string messages; no OTel; dashboard/SLO not deployed |
| Timeouts | `app/db.py`, `app/main.py`, `app/auth.py`; `tests/test_timeouts.py` | Partial | DB/Redis connect timeouts + existing LLM/MCP timeouts; no global request/DB statement timeout |
| Pagination | `GET /v1/tickets?limit&offset`, `next_offset`/`has_more`; `tests/test_ticket_pagination.py` | Implemented (offset) | No keyset/cursor; offset scans on very large queues |
| Backup/restore | `scripts/backup_db.sh`, `scripts/restore_db.sh`; prod-sim verify | Implemented + verified | Manual schedule/RPO; no automated backups |
| Evaluation gates | `evals/run_report_11.md` live golden PASS; `scripts/verify_all.sh`; `scripts/run_heldout_gate.sh` | Golden implemented/verified; held-out trials-10 manual | Synthetic data; held-out trials-10 requires long provider run |
| Demo console / reviewer flow | Playwright E2E + `scripts/verify_all.sh` | Implemented + verified | Local-only unless gated |
| Pilot-lite intake webhook | `POST /v1/intake/webhook` HMAC + timestamp + idempotency; `tests/test_pilot_webhooks.py` | Implemented | No connector-specific schema/retry queue for inbound transport |
| Approval notification webhook | `NOTIFY_WEBHOOK_URL` queue/retry/DLQ; tests | Implemented | Local Redis DLQ; no email/Slack sender adapter |
| Downstream execution | `docs/MANUAL_EXECUTION.md` | Manual procedure only | No automatic execution adapter (intentional) |
| Branch protection / CI | `docs/BRANCH_PROTECTION.md`, GitHub Actions green | Enabled | Admin bypass allowed (`enforce_admins=false`) |
| Retention/deletion policy | `docs/DATA_HANDLING.md` | Documented gap | No deletion automation |
| Free public demo tunnel | `scripts/demo_public_up.sh`, `scripts/tunnel_up.sh`, `docs/DEMO_TUNNEL.md`; `tests/test_demo_tunnel.py` | Implemented (local + Cloudflare Quick Tunnel) | Temporary random URL; laptop must stay awake; demo mode uses mock/static demo keys, not production auth |
| Hosted public deployment | — | Not implemented | Requires cloud account/domain/TLS/access control |
| 10M scale / load test | — | Not implemented | Local 1,000-chunk synthetic readiness only |
| Real pilot / GxP validation | — | Not implemented | No customer data/pilot or third-party audit |

## Claim rule
Only mark a capability “implemented” when the linked command/test exists and passes. Everything else is labelled local emulation, manual, or not yet implemented in README/PRODUCT/PILOT.
