#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
COMPOSE=(docker compose -p audit-prod-sim --env-file .env.prod.sim
  -f docker-compose.yml -f docker-compose.idp.yml -f docker-compose.prod.yml)
CA=".prod-sim/caddy-root.crt"
[ -f "$CA" ] || { echo "Missing $CA; run scripts/prod_sim_up.sh" >&2; exit 2; }
[ -f .env.prod.sim ] || { echo "Missing .env.prod.sim" >&2; exit 2; }

fail() { echo "FAIL: $*" >&2; exit 1; }
getenvval() {
  python3 -c 'from pathlib import Path; import sys; d=dict(l.split("=",1) for l in Path(".env.prod.sim").read_text().splitlines() if "=" in l and not l.startswith("#")); print(d.get(sys.argv[1],""))' "$1"
}

echo "==> TLS + HTTP redirect"
redirect="$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' http://localhost:18080/health)"
case "$redirect" in
  "301 https://localhost:18443/health"|"308 https://localhost:18443/health") ;;
  *) fail "HTTP redirect unexpected: $redirect" ;;
esac
curl -sf --cacert "$CA" https://localhost:18443/health | grep -q '"status":"ok"' || fail "HTTPS health not ok"
echo "TLS redirect + health OK"

echo "==> Console Basic auth gate"
[ "$(curl -s -o /dev/null -w '%{http_code}' --cacert "$CA" https://localhost:18443/console)" = "401" ] || fail "console not gated"
CONSOLE_AUTH="$(getenvval CONSOLE_BASIC_AUTH)"
[ "$(curl -s -o /dev/null -w '%{http_code}' --cacert "$CA" -u "$CONSOLE_AUTH" https://localhost:18443/console)" = "200" ] || fail "console auth failed"
echo "console gate OK"

echo "==> Production startup guard"
if "${COMPOSE[@]}" run --rm --no-deps -T \
  -e OIDC_ISSUER= -e OIDC_AUDIENCE= -e OIDC_JWKS_URL= \
  api python -c "from app.auth_oidc import validate_production_auth; validate_production_auth()" >/dev/null 2>&1; then
  fail "prod startup guard accepted missing OIDC config"
fi
echo "startup guard OK"

echo "==> Static keys rejected, OIDC tokens work"
STATIC_SUB="$(getenvval SUBMITTER_API_KEY)"
[ "$(curl -s -o /dev/null -w '%{http_code}' --cacert "$CA" -H "X-API-Key: $STATIC_SUB" https://localhost:18443/v1/tickets)" = "401" ] || fail "static submitter accepted in prod"
MFA_PW="$(getenvval KC_APPROVER_MFA_PASSWORD)"
NOMFA_PW="$(getenvval KC_APPROVER_NOMFA_PASSWORD)"
SUB_PW="$(getenvval KC_SUBMITTER_PASSWORD)"
MFA_TOKEN="$(scripts/oidc_token.sh approver-mfa "$MFA_PW")"
NOMFA_TOKEN="$(scripts/oidc_token.sh approver-nomfa "$NOMFA_PW")"
SUB_TOKEN="$(scripts/oidc_token.sh submitter "$SUB_PW")"
[ -n "$MFA_TOKEN" ] && [ -n "$NOMFA_TOKEN" ] && [ -n "$SUB_TOKEN" ] || fail "OIDC token missing"
[ "$(curl -s -o /dev/null -w '%{http_code}' --cacert "$CA" -H "X-API-Key: oidc:$NOMFA_TOKEN" https://localhost:18443/v1/tickets)" = "403" ] || fail "non-MFA approver not rejected"
[ "$(curl -s -o /dev/null -w '%{http_code}' --cacert "$CA" -H "X-API-Key: oidc:$MFA_TOKEN" https://localhost:18443/v1/tickets)" = "200" ] || fail "MFA approver list failed"
echo "static/OIDC auth OK"

echo "==> Ticket flow + redaction + MFA"
CREATE="$(curl -sf --cacert "$CA" -X POST https://localhost:18443/v1/tickets \
  -H "X-API-Key: oidc:$SUB_TOKEN" -H "Content-Type: application/json" \
  -H "Idempotency-Key: prod-sim-verify-$RANDOM-$(date +%s)" \
  -d '{"service_name":"quality","description":"Routine calibration scheduling request for a bench instrument; confirm the applicable SOP and severity."}')"
TID="$(printf '%s' "$CREATE" | python3 -c 'import json,sys; print(json.load(sys.stdin)["ticket_id"])')"
[ -n "$TID" ] || fail "ticket create failed"
for i in $(seq 1 60); do
  STATUS="$(curl -sf --cacert "$CA" -H "X-API-Key: oidc:$SUB_TOKEN" "https://localhost:18443/v1/tickets/$TID" | python3 -c 'import json,sys; print(json.load(sys.stdin)["ticket"]["status"])')"
  case "$STATUS" in AUTO_APPROVED|PENDING_APPROVAL|FAILED|EXECUTED|REJECTED) break ;; esac
  sleep 2
done
case "$STATUS" in AUTO_APPROVED|PENDING_APPROVAL|FAILED|EXECUTED|REJECTED) ;; *) fail "ticket did not reach terminal status: $STATUS" ;; esac
SUB_RESP="$(curl -sf --cacert "$CA" -H "X-API-Key: oidc:$SUB_TOKEN" "https://localhost:18443/v1/tickets/$TID")"
printf '%s' "$SUB_RESP" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert "description" not in d["ticket"] and d["audit_events"] == []'
[ "$(curl -s -o /dev/null -w '%{http_code}' --cacert "$CA" -H "X-API-Key: oidc:$NOMFA_TOKEN" "https://localhost:18443/v1/tickets/$TID")" = "403" ] || fail "non-MFA approver read not rejected"
MFA_RESP="$(curl -sf --cacert "$CA" -H "X-API-Key: oidc:$MFA_TOKEN" "https://localhost:18443/v1/tickets/$TID")"
printf '%s' "$MFA_RESP" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert "description" in d["ticket"] and len(d["audit_events"]) >= 1'
echo "ticket flow OK (status $STATUS)"

echo "==> Audit export + WORM/anchor verification"
EXPORT="$(curl -sf --cacert "$CA" -H "X-API-Key: oidc:$MFA_TOKEN" "https://localhost:18443/v1/tickets/$TID/audit-export")"
printf '%s' "$EXPORT" | "${COMPOSE[@]}" exec -T api python -c '
import json, os, sys
from pathlib import Path
from app.audit_export import verify_audit_bundle, verify_worm_log
data = json.load(sys.stdin)
bundle_ok = verify_audit_bundle(data)
valid, error, count = verify_worm_log(Path(os.environ["AUDIT_WORM_DIR"]), signing_key=os.environ["AUDIT_SIGNING_KEY"])
if not bundle_ok or not valid:
    raise SystemExit(f"bundle={bundle_ok} worm={valid} error={error} count={count}")
print(f"audit export verified; worm records={count}")
'
echo "audit export OK"

echo "==> Alert delivery via Alertmanager webhook sink"
"${COMPOSE[@]}" exec -T alert-sink python -c 'from pathlib import Path; p=Path("/data/alerts.jsonl"); p.write_text("") if p.exists() else None'
NOW="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
ALERTNAME="ProdSimVerify-$(date +%s)-$RANDOM"
curl -sf -X POST http://localhost:19093/api/v2/alerts \
  -H 'Content-Type: application/json' \
  -d "[{\"labels\":{\"alertname\":\"$ALERTNAME\",\"severity\":\"warning\"},\"annotations\":{\"summary\":\"prod-sim verification alert\"},\"startsAt\":\"$NOW\"}]" >/dev/null
for i in $(seq 1 20); do
  if "${COMPOSE[@]}" exec -T alert-sink python -c 'from pathlib import Path; print(Path("/data/alerts.jsonl").read_text() if Path("/data/alerts.jsonl").exists() else "")' 2>/dev/null | grep -q "$ALERTNAME"; then
    echo "alert sink received test alert"
    break
  fi
  if [ "$i" -eq 20 ]; then fail "alert sink did not receive test alert"; fi
  sleep 2
done

echo "==> Backup/restore round-trip"
BACKUP="backups/prod-sim-verify-$(date -u +%Y%m%dT%H%M%SZ).sql"
scripts/backup_db.sh "$BACKUP" >/dev/null
scripts/restore_db.sh "$BACKUP" >/dev/null
echo "backup/restore OK ($BACKUP)"

echo "ALL PROD-SIM VERIFICATION CHECKS PASSED"
