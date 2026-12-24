#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT="evals/heldout_report_${STAMP}.md"
LOG="evals/heldout_report_${STAMP}.log"
COMPOSE=(docker compose run --rm --no-deps -T -v "$ROOT:/app" -w /app api)
set +e
"${COMPOSE[@]}" python evals/run_evals.py \
  --cases evals/heldout_cases.json --trials 10 \
  --output "/app/$OUT" > "$LOG" 2>&1
code=$?
set -e
echo "Report: $ROOT/$OUT"
echo "Log:    $ROOT/$LOG"
echo "Exit:   $code"
exit "$code"
