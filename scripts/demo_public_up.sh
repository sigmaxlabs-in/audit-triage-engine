#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ "${1:-}" = "--help" ]; then
  cat <<'EOF'
Usage: scripts/demo_public_up.sh

Starts the public demo-only stack on 127.0.0.1:8010 (override DEMO_API_PORT
in .env.demo). Uses deterministic mock LLM decisions, synthetic SOP/ticket
data, demo-only static keys, Basic auth on /console, and rate limiting.
Never put real data or production secrets in .env.demo.
EOF
  exit 0
fi

if [ ! -f .env.demo ]; then
  cp .env.demo.example .env.demo
  chmod 600 .env.demo
  echo "Created .env.demo from .env.demo.example (demo-only values)."
fi

DEMO_API_PORT="${DEMO_API_PORT:-$(awk -F= '$1 == "DEMO_API_PORT" {print $2}' .env.demo | tail -n 1)}"
DEMO_API_PORT="${DEMO_API_PORT:-8010}"
COMPOSE=(docker compose -p triage-demo --env-file .env.demo
  -f docker-compose.yml -f docker-compose.demo.yml)

echo "Starting public demo stack on 127.0.0.1:${DEMO_API_PORT}..."
"${COMPOSE[@]}" up -d db redis api worker

echo "Waiting for demo API health..."
HEALTH_URL="http://127.0.0.1:${DEMO_API_PORT}/health"
for _ in $(seq 1 60); do
  if curl -sf "$HEALTH_URL" | grep -q '"status":"ok"'; then
    break
  fi
  if [ "$_" -eq 60 ]; then
    echo "Demo API did not become healthy in time. Recent logs:" >&2
    "${COMPOSE[@]}" logs --tail=40 api >&2 || true
    exit 1
  fi
  sleep 2
done

echo "Ingesting SOP corpus..."
"${COMPOSE[@]}" exec -T api python scripts/reingest_sops.py

echo
echo "Public demo stack is ready (synthetic demo only):"
echo "  Console:  http://127.0.0.1:${DEMO_API_PORT}/console"
echo "  Health:   ${HEALTH_URL}"
echo "  Basic auth and API demo keys: see .env.demo.example"
echo "  Stop:     scripts/demo_public_down.sh"
