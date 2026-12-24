#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
COMPOSE=(docker compose -p audit-prod-sim --env-file .env.prod.sim
  -f docker-compose.yml -f docker-compose.idp.yml -f docker-compose.prod.yml)
if [ "${1:-}" = "--volumes" ]; then
  "${COMPOSE[@]}" down -v
else
  "${COMPOSE[@]}" down
fi
