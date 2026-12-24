# Operations runbook

## Prod-sim stack lifecycle
```bash
scripts/prod_sim_up.sh       # generate .env.prod.sim/.prod-sim/realm, build, start, ingest SOPs
scripts/verify_prod_sim.sh   # TLS, console gate, OIDC/MFA/static rejection, WORM/anchor, alert, backup/restore
scripts/prod_sim_down.sh     # stop stack, keep volumes
scripts/prod_sim_down.sh --volumes  # stop and delete prod-sim volumes
```
Endpoints are localhost-bound: console/API `https://localhost:18443` (HTTP `http://localhost:18080` redirects), Keycloak `http://localhost:18081` (realm `triage`), Prometheus `http://localhost:19090`, Alertmanager `http://localhost:19093`. Generated secrets live in `.env.prod.sim` (mode 600); CA cert in `.prod-sim/caddy-root.crt`.

## Disable worker / manual fallback
```bash
docker compose -p audit-prod-sim --env-file .env.prod.sim \
  -f docker-compose.yml -f docker-compose.idp.yml -f docker-compose.prod.yml stop worker
```
Tickets remain queued in Redis/Postgres; manual reviewers can inspect `PENDING_APPROVAL` tickets via the API/console. Restart with `... start worker`. Rollback: stop stack, restore last verified DB backup, restart; audit volumes are preserved unless `--volumes` is used.

## Backup and restore
```bash
scripts/backup_db.sh                             # writes backups/prod-sim-<UTC>.sql
scripts/restore_db.sh backups/<file>.sql         # restores into triage_restore and verifies ticket/audit counts
scripts/restore_db.sh backups/<file>.sql --keep  # keep scratch DB for inspection
```
RPO is the last manual backup; RTO is restore time plus service restart; this local simulation has no automated backup schedule.

## Audit/WORM verification
The API export route writes signed bundles and appends chain-head/count records to `AUDIT_CHAIN_HEAD_ANCHOR` (`/var/lib/audit-anchor/head.jsonl`, separate volume from `/var/lib/audit-worm`). Verify with:
```bash
docker compose -p audit-prod-sim --env-file .env.prod.sim \
  -f docker-compose.yml -f docker-compose.idp.yml -f docker-compose.prod.yml \
  exec -T api python -c 'import os; from pathlib import Path; from app.audit_export import verify_worm_log; print(verify_worm_log(Path(os.environ["AUDIT_WORM_DIR"]), signing_key=os.environ["AUDIT_SIGNING_KEY"]))'
```
A missing/mismatched anchor or truncated/empty WORM log fails verification. In production, place the anchor path on separately controlled append-only storage; a local path is only as strong as its mount permissions.

## Token/secret rotation
- Static keys are rejected in `ENV=prod`; OIDC tokens are checked against the Redis revocation set (`app/auth.py`), which uses AOF persistence in Compose.
- Rotate Keycloak client/user secrets in `.env.prod.sim`, regenerate `.prod-sim/keycloak-realm.json` via `scripts/prod_sim_up.sh` after removing `.env.prod.sim` (or update realm/keycloak manually), and restart the stack.
- Rotate `AUDIT_SIGNING_KEY` only with a planned re-export/verification strategy; old bundles require the old key to verify.
- `mcp_ro` password rotation runs `ALTER ROLE` and terminates existing `mcp_ro` sessions at API startup (`init_db`).

## Incident procedure
1. Stop the worker to halt automated triage; leave API/console read-only for reviewers.
2. Preserve WORM/anchor volumes and recent DB backups; do not delete logs.
3. Check `/health`, `worker_heartbeat_age_seconds`, Prometheus alerts, and alert-sink `/data/alerts.jsonl`.
4. If provider/IdP outage: auth/triage fails closed (401 / PENDING_APPROVAL); restore provider/IdP or fall back to manual process.
5. Roll back code/config to last known-good commit, restore DB backup if data corruption is confirmed, verify WORM and counts, then restart.
6. Record timeline, affected ticket IDs, and follow-up actions in the pilot incident log.

## Known operational limits
- No automated backup/paging/on-call; alert-sink is local.
- Keycloak prod-sim maps `mfa_verified` from a user attribute for local testing, not real TOTP/WebAuthn enrollment.
- JWKS is fetched per validation by default (`OIDC_JWKS_CACHE_SECONDS=0`); IdP outage fails closed. Opt into a bounded cache only deliberately.
- No retention/deletion automation; raw ticket text stays in local Postgres for approvers/audit.
