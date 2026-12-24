#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ ! -f .env ]; then
  cp .env.ci .env
  echo "Created .env from .env.ci (local dummy keys, deterministic mock LLM mode)."
fi

TMP_ROOT="${TMPDIR:-/tmp}/opencode-verify"
mkdir -p "$TMP_ROOT"
API_PORT="${VERIFY_API_PORT:-8011}"
RUN_API=(docker compose run --rm --no-deps -T -v "$ROOT:/app" -w /app api)

echo "==> Starting Postgres + Redis"
docker compose up -d db redis >/dev/null
for i in $(seq 1 30); do
  if "${RUN_API[@]}" python -c "
from app.db import get_conn
import os, redis
conn = get_conn(); conn.close()
assert redis.Redis.from_url(os.getenv('REDIS_URL', 'redis://redis:6379/0')).ping()
" >/dev/null 2>&1; then
    break
  fi
  if [ "$i" -eq 30 ]; then echo "Postgres/Redis not ready" >&2; exit 1; fi
  sleep 2
done

echo "==> Unit + integration tests"
"${RUN_API[@]}" python -m pytest -p no:cacheprovider tests/ -q

echo "==> Offline checker (33 groups)"
"${RUN_API[@]}" python scripts/check_triage.py

echo "==> Mock OIDC/JWKS integration"
"${RUN_API[@]}" python scripts/test_oidc_integration.py

echo "==> Readiness CLI (temp output, repo history untouched)"
"${RUN_API[@]}" python scripts/readiness_check.py --docs 1000 --output /tmp/readiness_report.json >/dev/null
"${RUN_API[@]}" sh -c 'python scripts/readiness_check.py --skip-prod --skip-scale --output /tmp/readiness_skip.json >/dev/null; test $? -eq 1'
echo "Readiness CLI passed and skip-all failed closed."

echo "==> Playwright console (current code, mock-safe LIVE_SUBMIT=0)"
docker rm -f audit-verify-api >/dev/null 2>&1 || true
cleanup() { docker rm -f audit-verify-api >/dev/null 2>&1 || true; }
trap cleanup EXIT
docker compose run --rm -d --name audit-verify-api --no-deps \
  -p "127.0.0.1:${API_PORT}:8000" \
  -v "$ROOT:/app" -w /app api \
  uvicorn app.main:app --host 0.0.0.0 --port 8000 >/dev/null
for i in $(seq 1 30); do
  if curl -sf "http://127.0.0.1:${API_PORT}/health" >/dev/null; then break; fi
  if [ "$i" -eq 30 ]; then echo "Temporary API did not become healthy" >&2; exit 1; fi
  sleep 1
done

PW_DIR="$TMP_ROOT/pw"
if ! NODE_PATH="$PW_DIR/node_modules" node -e "require('playwright')" >/dev/null 2>&1; then
  echo "Installing Playwright package into $PW_DIR (system Chrome is used)"
  PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install --prefix "$PW_DIR" playwright >/dev/null
fi
CHROME_PATH="${CHROME_PATH:-$(command -v google-chrome || command -v chromium || true)}"
if [ -z "$CHROME_PATH" ]; then echo "No Chrome/Chromium found; set CHROME_PATH" >&2; exit 1; fi
mkdir -p "$TMP_ROOT/shots"
SHOTS_DIR="$TMP_ROOT/shots" \
CONSOLE_URL="http://127.0.0.1:${API_PORT}/console" \
LIVE_SUBMIT=0 \
NODE_PATH="$PW_DIR/node_modules" \
CHROME_PATH="$CHROME_PATH" \
node scripts/test_console.cjs

echo "==> git diff check"
git diff --check
echo "All verification checks passed."
