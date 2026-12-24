#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ ! -f .env ]; then
  cp .env.ci .env
  echo "Created .env from .env.ci (local dummy keys, deterministic mock LLM mode)."
fi

echo "Starting local demo stack..."
docker compose up -d db redis api worker
echo "Waiting for API health..."
for i in $(seq 1 60); do
  if curl -sf http://127.0.0.1:8000/health | grep -q '"status":"ok"'; then
    break
  fi
  if [ "$i" -eq 60 ]; then
    echo "API did not become healthy in time. Recent logs:" >&2
    docker compose logs --tail=40 api >&2 || true
    exit 1
  fi
  sleep 2
done

echo "Ingesting SOP corpus..."
docker compose exec -T api python scripts/reingest_sops.py

echo
echo "Demo stack is ready:"
echo "  Console:  http://localhost:8000/console"
echo "  API docs: http://localhost:8000/docs"
echo "  Health:   http://localhost:8000/health"
echo
echo "Paste SUBMITTER_API_KEY and an APPROVER_TOKENS entry from .env into the console's API keys panel."
echo "Use scripts/demo_reset.sh for a clean database (repo files and evals/ reports are untouched)."
