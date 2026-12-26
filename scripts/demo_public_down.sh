#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ENV_FILE=".env.demo"
[ -f "$ENV_FILE" ] || ENV_FILE=".env.demo.example"
COMPOSE=(docker compose -p triage-demo --env-file "$ENV_FILE"
  -f docker-compose.yml -f docker-compose.demo.yml)
if [ "${1:-}" = "--volumes" ]; then
  "${COMPOSE[@]}" down -v
else
  "${COMPOSE[@]}" down
fi
