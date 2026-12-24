#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
COMPOSE=(docker compose -p audit-prod-sim --env-file .env.prod.sim
  -f docker-compose.yml -f docker-compose.idp.yml -f docker-compose.prod.yml)
OUT="${1:-backups/prod-sim-$(date -u +%Y%m%dT%H%M%SZ).sql}"
mkdir -p "$(dirname "$OUT")"
"${COMPOSE[@]}" exec -T db pg_dump -U postgres -d triage > "$OUT"
echo "Backup written: $OUT"
