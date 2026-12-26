#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

usage() {
  cat <<'EOF'
Usage: scripts/tunnel_up.sh [--mode demo|prod-sim] [--no-start] [--dry-run]

Starts a local stack (unless --no-start) and exposes it through a free
Cloudflare Quick Tunnel (https://*.trycloudflare.com). The URL changes per run;
this is for demos, not a stable production endpoint.

Modes:
  demo      (default) Public synthetic demo: mock LLM, demo keys, Basic auth,
            rate limit, localhost:8010. Uses scripts/demo_public_up.sh.
  prod-sim  Local TLS/OIDC/WORM production-profile simulation on
            https://localhost:18443. Uses scripts/prod_sim_up.sh.

Options:
  --no-start  Do not start the local stack.
  --dry-run   Print the tunnel target/command without starting anything.
  --help      Show this help.

Cloudflared lookup: CLOUDFLARED_BIN, then PATH, then Docker
(cloudflare/cloudflared:latest with Linux host networking).
EOF
}

MODE="demo"
NO_START=0
DRY_RUN=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --mode)
      [ "$#" -ge 2 ] || { echo "--mode requires a value" >&2; exit 2; }
      MODE="$2"
      shift 2
      ;;
    --no-start) NO_START=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

case "$MODE" in
  demo)
    DEMO_API_PORT="${DEMO_API_PORT:-}"
    if [ -z "$DEMO_API_PORT" ] && [ -r .env.demo ]; then
      DEMO_API_PORT=$(awk -F= '$1 == "DEMO_API_PORT" {print $2}' .env.demo | tail -n 1)
    fi
    if [ -z "$DEMO_API_PORT" ] && [ -r .env.demo.example ]; then
      DEMO_API_PORT=$(awk -F= '$1 == "DEMO_API_PORT" {print $2}' .env.demo.example | tail -n 1)
    fi
    DEMO_API_PORT="${DEMO_API_PORT:-8010}"
    TARGET="http://127.0.0.1:${DEMO_API_PORT}"
    ORIGIN_FLAGS=()
    ;;
  prod-sim)
    TARGET="https://localhost:18443"
    ORIGIN_FLAGS=(--no-tls-verify)
    ;;
  *) echo "Unsupported mode: $MODE (use demo or prod-sim)" >&2; exit 2 ;;
esac

if [ -n "${CLOUDFLARED_BIN:-}" ]; then
  [ -x "$CLOUDFLARED_BIN" ] || { echo "CLOUDFLARED_BIN is not executable: $CLOUDFLARED_BIN" >&2; exit 1; }
  CF_CMD=("$CLOUDFLARED_BIN")
elif command -v cloudflared >/dev/null 2>&1; then
  CF_CMD=(cloudflared)
elif command -v docker >/dev/null 2>&1; then
  if [ "$(uname -s)" != "Linux" ]; then
    echo "cloudflared not found. Install it or run on Linux for the Docker fallback." >&2
    exit 1
  fi
  CF_CMD=(docker run --rm --network host cloudflare/cloudflared:latest)
else
  echo "cloudflared not found and Docker is unavailable. Install cloudflared first." >&2
  exit 1
fi

CMD=("${CF_CMD[@]}" tunnel --url "$TARGET" "${ORIGIN_FLAGS[@]}")

if [ "$DRY_RUN" = "1" ]; then
  printf 'target=%s\n' "$TARGET"
  printf 'command='
  printf '%q ' "${CMD[@]}"
  printf '\n'
  exit 0
fi

if [ "$NO_START" != "1" ]; then
  if [ "$MODE" = "demo" ]; then
    scripts/demo_public_up.sh
  else
    scripts/prod_sim_up.sh
  fi
fi

echo "Tunnel target: $TARGET"
echo "Public URL appears below as https://*.trycloudflare.com (changes each run)."
if [ "$MODE" = "demo" ]; then
  echo "Demo-only Basic auth/API keys are documented in .env.demo.example."
else
  echo "prod-sim uses local Keycloak/OIDC; obtain tokens as documented in docs/DEMO_SCRIPT.md."
fi
echo "Press Ctrl-C to stop the tunnel."
exec "${CMD[@]}"
