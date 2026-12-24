# Test plan for the review fixes (local + free services only)

## ELI5
We already have fast unit tests for the fixes. This plan adds the real-service checks that were skipped: a real Postgres + pgvector, a real Redis, a real OIDC/JWKS handshake, and a real browser pass. Everything needed is either already in the repo's Docker Compose file or free/open-source. No paid service or signup is required for the core verification.

## Before → after
- Before: `pytest tests/` passes with fakes; 4 offline-check integration groups fail/skip because db/redis are not running; no live Redis revocation check; no OIDC JWKS handshake check; no browser run for the new `SKIPPED` badge.
- After: same unit suite passes with Postgres/Redis available; offline checker reaches 33/33; mock OIDC integration passes; legacy raw revocation is verified in real Redis; readiness CLI is exercised against real Postgres with a temp output path; browser/Playwright run is attempted against a current-code stack (or listed as remaining if the local stack cannot be safely recreated).

## Services needed (and cost)
- **PostgreSQL 16 + pgvector** — `pgvector/pgvector:pg16`, already in `docker-compose.yml` and already pulled locally. Free, no signup.
- **Redis 7** — `redis:7-alpine`, already in `docker-compose.yml` and already pulled locally. Free, no signup.
- **OIDC** — repo already includes `scripts/mock_oidc.py` + `scripts/test_oidc_integration.py` (local RSA/JWKS server). Free, no signup. Optional real IdP if wanted later: self-hosted Keycloak or Dex (free/OSS Docker); or Auth0 free developer tenant (freemium, requires account/network) — **not required** for these fixes.
- **Browser** — `/usr/bin/google-chrome` already installed; Playwright npm package is free (install to `/tmp`, no paid service).
- **LLM provider** — mock mode (`LLM_MOCK_MODE=1` in `.env.ci`) is free and deterministic; live golden eval is optional and needs free Groq/OpenRouter keys (already supported), **not required** for these fixes.
- **Audit anchor** — a second local directory/file path is free and enough to verify deletion/truncation detection. Optional MinIO/S3-compatible object-lock storage is OSS/free but not needed for local verification.
- **Paid services:** none needed.

## Day one
| Action | Frequency | Source | Feature | Route | First build | Check |
|---|---|---|---|---|---|---|
| Run unit suite with DB/Redis up | Before commit | `tests/` | Review fixes | Compose network | This change | `docker compose run ... pytest tests/ -q` |
| Run offline checker | Before commit | `scripts/check_triage.py` | Integration groups | Compose network | This change | 33/33 groups pass |
| Run mock OIDC integration | Before deploy | `scripts/test_oidc_integration.py` | JWT/JWKS handshake | Container | This change | script exits 0 |
| Run readiness CLI with temp output | Before release | `scripts/readiness_check.py` | Skipped/threshold reporting | CLI + Postgres | This change | exit 0 / skip-all exit 1 |
| Run Playwright console pass | UI changes | `scripts/test_console.cjs` | Reviewer console | Browser | This change | `ok: true` |

## Implementation plan
Use the existing compose services and repo scripts; add no new runtime dependencies. Start only `db` and `redis` (do not overwrite `.env` or existing volumes). Run commands that execute current local code by mounting `$PWD:/app` into a one-off `api` container (the image has dependencies; compose no longer bind-mounts). For the browser check, attempt to install Playwright under `/tmp/opencode` and run against a temporary current-code stack/override if it can be done without disturbing the existing stack; otherwise report it as not run with the exact remaining command.

### Steps
1. `docker compose up -d db redis`; wait until both healthy/running.
2. `docker compose run --rm --no-deps -T -v "$PWD:/app" -w /app api python -m pytest -p no:cacheprovider tests/ -q` → expect all pass; the scale integration test should now execute against Postgres instead of skip.
3. `docker compose run --rm --no-deps -T -v "$PWD:/app" -w /app api python scripts/check_triage.py` → expect 33/33.
4. `docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/app" -w /app audit-triage-engine-api python scripts/test_oidc_integration.py` → expect mock OIDC tests pass.
5. Real Redis legacy revocation check (isolated unique token key member added then removed): run an inline Python snippet in a one-off `api` container in the compose network; verify raw legacy token returns revoked and digest token returns revoked; clean up Redis member.
6. Readiness CLI: run `scripts/readiness_check.py --docs 1000 --output /tmp/opencode/readiness_report.json` inside compose network/current code; verify exit 0, canonical threshold keys only; run `--skip-prod --skip-scale --output /tmp/opencode/skip.json`; verify exit 1 and overall `fail`; confirm no historical `evals/readiness_report_*.json` modified.
7. Playwright: install free npm package to `/tmp/opencode/pw` (`npm install --prefix /tmp/opencode/pw playwright`), use `NODE_PATH` and `CHROME_PATH=/usr/bin/google-chrome`; run `LIVE_SUBMIT=0 node scripts/test_console.cjs` only if the served console is current code (otherwise spin a temporary compose project with `.env.ci`, override API port to avoid 8000 conflict, and mount/rebuild current code); clean up temp containers.
8. `git diff --check`; report results. Do not commit/push unless requested (no external side effects).

### Alternatives
- Full CI (GitHub Actions) instead of local: free for public/private within GitHub minutes, but slower and requires push; local compose gives faster feedback.
- Real hosted IdP (Auth0 free tier): more realistic but requires an account and network secrets; the repo's mock OIDC server proves the JWKS/JWT path offline.
- MinIO/S3 object-lock for the anchor: proves external immutability, but local second path already tests app-level detection; choosing external storage is a deployment decision, not a code test.

### Trade-offs
- Starting local `db`/`redis` uses existing compose volumes and may touch local demo data during offline checks (expected for this repo's checker).
- `check_triage.py` integration groups write/read local test tickets; acceptable in local dev stack.
- Playwright install adds a temporary npm download under `/tmp`, not repo dependencies.

### What can't be undone
- Starting/using the existing local compose stack writes test tickets and audit rows into the local Postgres volume; rerunning does not delete existing data, and no historical eval reports are overwritten (`--output` goes to `/tmp`).
- No paid signup, no production system, no push/commit.

### What's still uncertain
- Whether the existing local `.env` is configured for the current compose stack (it exists; contents are not printed).
- Whether the old API/worker containers on port 8000 are current enough for browser testing; if not, a temporary stack or rebuild is needed.
- Hosted IdP/OIDC account flows and S3 object-lock retention are out of scope unless the owner wants to add those external services.
