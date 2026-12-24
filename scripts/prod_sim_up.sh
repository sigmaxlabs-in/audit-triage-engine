#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

COMPOSE=(docker compose -p audit-prod-sim --env-file .env.prod.sim
  -f docker-compose.yml -f docker-compose.idp.yml -f docker-compose.prod.yml)

if [ ! -f .env.prod.sim ]; then
  python3 - <<'PY'
import secrets
from pathlib import Path

root = Path.cwd()
values = {}
for line in (root / ".env").read_text().splitlines() if (root / ".env").exists() else []:
    if "=" in line and not line.strip().startswith("#"):
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")

def token(n=24):
    return secrets.token_urlsafe(n)

postgres_pw = token(24)
redis_pw = token(24)
mcp_pw = token(24)
signing_key = secrets.token_hex(32)
console_pw = token(18)
kc_client_secret = token(24)
approver_mfa_pw = token(18)
approver_nomfa_pw = token(18)
submitter_pw = token(18)
lines = [
    "ENV=prod",
    "POSTGRES_USER=postgres",
    f"POSTGRES_PASSWORD={postgres_pw}",
    "POSTGRES_DB=triage",
    f"REDIS_PASSWORD={redis_pw}",
    f"REDIS_URL=redis://:{redis_pw}@redis:6379/0",
    f"DATABASE_URL=postgresql://postgres:{postgres_pw}@db:5432/triage",
    f"MCP_RO_PASSWORD={mcp_pw}",
    f"MCP_DATABASE_URL=postgresql://mcp_ro:{mcp_pw}@db:5432/triage",
    f"AUDIT_SIGNING_KEY={signing_key}",
    "AUDIT_WORM_ENABLED=true",
    "AUDIT_WORM_DIR=/var/lib/audit-worm",
    "AUDIT_CHAIN_HEAD_ANCHOR=/var/lib/audit-anchor/head.jsonl",
    "OIDC_ISSUER=http://keycloak:8080/realms/triage",
    "OIDC_AUDIENCE=triage",
    "OIDC_JWKS_URL=http://keycloak:8080/realms/triage/protocol/openid-connect/certs",
    "OIDC_JWKS_CACHE_SECONDS=0",
    "MFA_REQUIRED_ROLES=approver,admin",
    f"KC_CLIENT_SECRET={kc_client_secret}",
    f"KC_APPROVER_MFA_PASSWORD={approver_mfa_pw}",
    f"KC_APPROVER_NOMFA_PASSWORD={approver_nomfa_pw}",
    f"KC_SUBMITTER_PASSWORD={submitter_pw}",
    f"CONSOLE_BASIC_AUTH=tester:{console_pw}",
    "SUBMITTER_API_KEY=static-prod-submitter-disabled",
    "APPROVER_TOKENS=Priya:static-prod-approver-disabled",
    "ALERT_SINK_FILE=/data/alerts.jsonl",
]
for key in ("GROQ_API_KEY", "OPENROUTER_API_KEY", "OPENROUTER_MODEL"):
    if values.get(key):
        lines.append(f"{key}={values[key]}")
path = root / ".env.prod.sim"
path.write_text("\n".join(lines) + "\n", encoding="utf-8")
path.chmod(0o600)
print("Generated .env.prod.sim (mode 600)")
PY
fi

mkdir -p .prod-sim
python3 - <<'PY'
import json
from pathlib import Path

env = {}
for line in Path(".env.prod.sim").read_text().splitlines():
    if "=" in line and not line.strip().startswith("#"):
        key, value = line.split("=", 1)
        env[key.strip()] = value.strip()

template = Path("deploy/keycloak/realm.prod.template.json").read_text()
realm = json.loads(template)
realm["clients"][0]["secret"] = env["KC_CLIENT_SECRET"]
passwords = {
    "approver-mfa": env["KC_APPROVER_MFA_PASSWORD"],
    "approver-nomfa": env["KC_APPROVER_NOMFA_PASSWORD"],
    "submitter": env["KC_SUBMITTER_PASSWORD"],
}
for user in realm["users"]:
    user["credentials"][0]["value"] = passwords[user["username"]]
Path(".prod-sim/keycloak-realm.json").write_text(
    json.dumps(realm, indent=2) + "\n", encoding="utf-8"
)
PY

echo "Starting prod-sim stack (project audit-prod-sim)..."
"${COMPOSE[@]}" up -d --build >/dev/null

echo "Waiting for Caddy/API health..."
for i in $(seq 1 90); do
  if curl -skf https://localhost:18443/health | grep -q '"status":"ok"'; then
    break
  fi
  if [ "$i" -eq 90 ]; then
    echo "API/Caddy did not become healthy" >&2
    "${COMPOSE[@]}" logs --tail=60 api caddy >&2 || true
    exit 1
  fi
  sleep 2
done
"${COMPOSE[@]}" exec -T caddy cat /data/caddy/pki/authorities/local/root.crt > .prod-sim/caddy-root.crt

echo "Waiting for Keycloak..."
for i in $(seq 1 90); do
  if "${COMPOSE[@]}" exec -T api python -c "
import httpx
httpx.get('http://keycloak:8080/realms/triage/.well-known/openid-configuration', timeout=5).raise_for_status()
" >/dev/null 2>&1; then
    break
  fi
  if [ "$i" -eq 90 ]; then
    echo "Keycloak did not become ready" >&2
    "${COMPOSE[@]}" logs --tail=60 keycloak >&2 || true
    exit 1
  fi
  sleep 2
done

echo "Ingesting SOP corpus..."
"${COMPOSE[@]}" exec -T api python scripts/reingest_sops.py >/dev/null

echo
echo "Prod-sim stack is ready:"
echo "  Console:  https://localhost:18443/console"
echo "  API docs: https://localhost:18443/docs"
echo "  Health:   https://localhost:18443/health"
echo "  Keycloak: http://localhost:18081 (realm triage)"
echo "  CA cert:  $ROOT/.prod-sim/caddy-root.crt"
echo "  Secrets:  $ROOT/.env.prod.sim (mode 600; do not commit)"
echo "  Verify:   scripts/verify_prod_sim.sh"
echo "  Stop:     scripts/prod_sim_down.sh"
