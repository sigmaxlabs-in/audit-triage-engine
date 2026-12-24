#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [ "$#" -lt 1 ]; then
  echo "usage: scripts/restore_db.sh <backup.sql> [--keep]" >&2
  exit 2
fi
BACKUP="$1"
KEEP="${2:-}"
[ -f "$BACKUP" ] || { echo "Backup not found: $BACKUP" >&2; exit 2; }
COMPOSE=(docker compose -p audit-prod-sim --env-file .env.prod.sim
  -f docker-compose.yml -f docker-compose.idp.yml -f docker-compose.prod.yml)

"${COMPOSE[@]}" exec -T db psql -U postgres -d postgres -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE IF EXISTS triage_restore" \
  -c "CREATE DATABASE triage_restore" >/dev/null
"${COMPOSE[@]}" exec -T db psql -U postgres -d triage_restore -v ON_ERROR_STOP=1 < "$BACKUP" >/dev/null

source_counts=$("${COMPOSE[@]}" exec -T db psql -U postgres -d triage -t -A -F ',' \
  -c "SELECT (SELECT count(*) FROM tickets), (SELECT count(*) FROM audit_events)" | tr -d '\r')
restore_counts=$("${COMPOSE[@]}" exec -T db psql -U postgres -d triage_restore -t -A -F ',' \
  -c "SELECT (SELECT count(*) FROM tickets), (SELECT count(*) FROM audit_events)" | tr -d '\r')
echo "source tickets,audit_events=$source_counts"
echo "restore tickets,audit_events=$restore_counts"
if [ "$source_counts" != "$restore_counts" ]; then
  echo "Restore count mismatch" >&2
  exit 1
fi
if [ "$KEEP" != "--keep" ]; then
  "${COMPOSE[@]}" exec -T db psql -U postgres -d postgres \
    -c "DROP DATABASE IF EXISTS triage_restore" >/dev/null
fi
echo "Restore verified."
