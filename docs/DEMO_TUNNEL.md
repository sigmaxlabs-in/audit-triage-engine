# Free public demo via Cloudflare Quick Tunnel

This is the zero-cost Option 2 demo path: run a local stack and expose it through a free Cloudflare Quick Tunnel (`https://*.trycloudflare.com`). It is for portfolio/interview demos, not a stable production endpoint.

## Demo mode (recommended for public links)

```bash
scripts/demo_public_up.sh   # starts public demo stack on 127.0.0.1:8010
scripts/tunnel_up.sh        # starts the stack if needed, then opens Quick Tunnel
```

The public demo profile uses:

- `ENV=dev`
- `LLM_MOCK_MODE=1` (deterministic mock decisions)
- demo-only static keys
- `CONSOLE_BASIC_AUTH=demo:demo-console-password-change-me`
- `RATE_LIMIT_PER_MINUTE=60`
- synthetic SOP/ticket data only

Demo values are in `.env.demo.example`; the first start creates `.env.demo` (gitignored). Never put real data, real customer content, or real provider keys in `.env.demo`.

Stop the stack with:

```bash
scripts/demo_public_down.sh
# or remove demo volumes:
scripts/demo_public_down.sh --volumes
```

## Production-profile simulation mode

```bash
scripts/tunnel_up.sh --mode prod-sim
```

This starts `scripts/prod_sim_up.sh` (TLS/Caddy + Keycloak OIDC/MFA claim + WORM/anchor) and tunnels `https://localhost:18443 --no-tls-verify`. This mode rejects static keys and needs a local Keycloak OIDC token as documented in [`DEMO_SCRIPT.md`](DEMO_SCRIPT.md); use it for private walkthroughs, not anonymous public demos.

## Requirements and options

- `cloudflared` is detected from `CLOUDFLARED_BIN`, then `PATH`, then Docker (`cloudflare/cloudflared:latest` with Linux host networking).
- `--no-start` uses an already-running stack.
- `--dry-run` prints the target and command without starting anything.
- `--help` lists options.

Quick Tunnel URLs change every run and require your laptop to stay awake. There is no Cloudflare WAF/Access in front of Quick Tunnel, so the public demo relies on demo Basic auth, demo API keys, synthetic data, and the app rate limit.

## Later: Option 1 and Option 3

- **Option 1 (Oracle Cloud Always Free VM):** add a VM Compose/Caddy/env profile, parameterized backup/restore, systemd backup timer, and parameterized hosted smoke test; preserves the real WORM/anchor architecture.
- **Option 3 (Render Free + Neon + Redis + Backblaze B2):** needs a cloud Dockerfile, single-process API+worker launcher, Neon role fallback, free-Redis tuning/compatibility, B2 S3/Object Lock verification, and a demo-only Render profile.
