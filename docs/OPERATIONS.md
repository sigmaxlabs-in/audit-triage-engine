# Operations overview

See [`RUNBOOK.md`](RUNBOOK.md) for exact commands. Summary:

| Concern | Local dev | Prod-sim |
|---|---|---|
| Start | `scripts/demo_up.sh` | `scripts/prod_sim_up.sh` |
| Verify | `scripts/verify_all.sh` | `scripts/verify_prod_sim.sh` |
| Console/API | `http://localhost:8000` | `https://localhost:18443` (Caddy TLS) |
| Auth | dev static keys | Keycloak OIDC; static keys rejected |
| Console gate | optional `CONSOLE_BASIC_AUTH` | Basic auth enabled in generated env |
| Persistence | Compose volumes | Compose volumes + separate WORM/anchor volumes |
| Alerts | Prometheus rules + Alertmanager -> alert-sink | same |
| Backups | manual `scripts/backup_db.sh` (prod-sim) | scripted, restore-verified |
| Retention | none (synthetic local data) | none (documented gap) |

## Health and metrics
- `GET /health`: DB/Redis connectivity and worker heartbeat freshness (`status: ok|degraded`).
- `GET /metrics`: Prometheus API metrics; worker metrics on :9100.
- Alert rules: `prometheus_alerts.yml` (heartbeat, queue backlog, abandonment).
- Alertmanager receiver: local `alert-sink` webhook at `/data/alerts.jsonl`; replace with real pager/on-call for production.

## SLO-like expectations
- Availability depends on API, worker, Postgres, Redis, and (for OIDC) Keycloak.
- OIDC JWKS fetch failure fails auth closed; provider LLM failure routes tickets to `PENDING_APPROVAL` rather than auto-approving.
- Worker delivery is at-least-once; duplicate provider calls possible on redelivery; terminal-state checks prevent double transitions.
- Recovery sweep + delayed queue use Lua membership checks; in-flight deferred retries are not requeued until stale.
