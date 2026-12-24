# Interviewer / tester demo guide

## Fast path
```bash
scripts/prod_sim_up.sh       # prod-profile stack, TLS, Keycloak, WORM/anchor, generated secrets
scripts/verify_prod_sim.sh   # one-command assertion suite
# or dev demo:
scripts/demo_up.sh
```
Open `https://localhost:18443/console` (Basic auth credentials in `.env.prod.sim`, user `tester`) or `http://localhost:8000/console` (dev). For dev API keys use `SUBMITTER_API_KEY` / `APPROVER_TOKENS` from `.env`; for prod-sim use OIDC tokens via `scripts/oidc_token.sh`.

## 5-minute narrative
1. Problem: regulated operations intake needs fast triage without unsafe auto-approval.
2. Architecture: FastAPI + worker + Postgres/pgvector + Redis + MCP read-only + Keycloak OIDC + WORM/anchor; see `docs/ARCHITECTURE.md`.
3. Run a sample in **Start here**; show route meaning, 5-stage path, five gate checks, cited SOP, evidence, audit trail.
4. Run high-risk/injection sample -> `PENDING_APPROVAL`; inspect queue, claim, attestation, approve/reject; show audit event.
5. Show **Proof & cases**: golden cases, latest eval report (`run_report_11`), readiness report; run `scripts/verify_prod_sim.sh`/`scripts/verify_all.sh`.
6. State limits honestly: synthetic cases, no live pilot, no automatic execution, PII/injection pattern limits.

## Likely questions and answers
- **What prevents unsafe auto-approval?** Layered deterministic gates (scope allowlist/deny, injection/temperature, citation existence/relevance, severity/confidence) plus strict schema; ambiguous/failed cases route to humans.
- **How do you know it works?** 20-case live golden run passes all gates (`run_report_11.md`); 33-group offline checker; 150+ pytest tests; mock OIDC; Playwright E2E; prod-sim verification for TLS/OIDC/MFA/WORM/anchor/alerts/backup. Held-out `--trials 10` is a manual long-running provider gate using `scripts/run_heldout_gate.sh`.
- **What is emulated vs real?** Local Keycloak simulates IdP/MFA claim mapping; prod-sim uses generated secrets/local TLS/local anchor; no cloud hosting/paging/retention automation/pilot data.
- **What happens if the LLM fails?** Bounded retries/failover; failures route to `PENDING_APPROVAL`; provider limits are deferred up to 3 then routed to human; Retry-After clamped.
- **How is audit protected?** Append-only trigger, signed WORM bundles, metadata-bound signatures, chain-head anchor verification, separate volumes.
- **What would you do before production?** Real IdP enrollment/MFA, hosted gated deployment, object-locked audit storage, retention policy, live held-out eval, load/scale test, paging/on-call, pilot baseline/sign-off.
