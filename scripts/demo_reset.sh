#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ "${1:-}" != "--yes" ]; then
  echo "This resets the local demo by deleting Docker volumes (Postgres demo data and fastembed cache)."
  echo "Repository files and historical evals/ reports are not touched."
  read -r -p "Continue? [y/N] " answer
  case "$answer" in
    y|Y|yes|YES) ;;
    *) echo "Aborted."; exit 1 ;;
  esac
fi

docker compose down -v
exec "$ROOT/scripts/demo_up.sh"
