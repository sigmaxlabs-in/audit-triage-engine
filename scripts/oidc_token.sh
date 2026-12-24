#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [ "$#" -lt 2 ]; then
  echo "usage: scripts/oidc_token.sh <username> <password>" >&2
  exit 2
fi
COMPOSE=(docker compose -p audit-prod-sim --env-file .env.prod.sim
  -f docker-compose.yml -f docker-compose.idp.yml -f docker-compose.prod.yml)
"${COMPOSE[@]}" exec -T api python - "$1" "$2" <<'PY'
import os, sys, httpx
r = httpx.post(
    "http://keycloak:8080/realms/triage/protocol/openid-connect/token",
    data={
        "grant_type": "password",
        "client_id": "triage",
        "client_secret": os.environ["KC_CLIENT_SECRET"],
        "username": sys.argv[1],
        "password": sys.argv[2],
    },
    timeout=10,
)
r.raise_for_status()
print(r.json()["access_token"])
PY
