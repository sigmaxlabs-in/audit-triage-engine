# Five-minute reviewer demo

## Start
```bash
scripts/demo_up.sh
```
If `.env` is missing this copies `.env.ci` (dummy local keys + `LLM_MOCK_MODE=1`, no provider calls). It starts Postgres, Redis, the API, and the worker, waits for `/health`, and ingests the SOP corpus.

Open `http://localhost:8000/console` and paste `SUBMITTER_API_KEY` plus an entry from `APPROVER_TOKENS` in `.env` into **API keys**.

Reset the local demo database when needed:
```bash
scripts/demo_reset.sh        # asks for confirmation; removes Docker volumes only
```

Gated sandbox: set a Basic auth credential before starting (e.g. `CONSOLE_BASIC_AUTH=tester:change-me scripts/demo_up.sh`). `/console` then returns 401 without matching Basic auth; expose through a tunnel/reverse proxy for testers. API endpoints remain key-protected; use a unique credential and remove it after the session.

Real local IdP (Keycloak): `docker compose -f docker-compose.yml -f docker-compose.idp.yml up -d keycloak` imports realm `triage` (`approver/approver-pass`, `submitter/submitter-pass`). For production-mode OIDC enforcement set `ENV=prod`, `MFA_REQUIRED_ROLES=approver,admin`, a 32+ char `AUDIT_SIGNING_KEY`, and point the API at `OIDC_ISSUER=http://keycloak:8080/realms/triage`, `OIDC_AUDIENCE=triage`, `OIDC_JWKS_URL=http://keycloak:8080/realms/triage/protocol/openid-connect/certs`; request tokens inside the compose network (`docker compose run --rm --no-deps -T api python ...`). Static submitter/approver keys are rejected in prod.

## Walkthrough (5 minutes)
1. **Start here (default):** explain the problem (GMP intake triage), the three-step flow, and the recorded proof card (20 golden cases + local readiness snapshot).
2. **Run a sample:** click **Routine calibration request**. Point out:
   - route verdict and plain-English meaning,
   - 5-stage path (`Ticket → Evidence → AI proposal → Safety gate → Route`),
   - five gate checks (scope, risk, confidence, citation, injection/excursion),
   - cited SOPs, evidence snapshot, and audit trail.
3. **Run the high-risk or injection sample:** it stops at `PENDING_APPROVAL`; nothing executes.
4. **Inspect & review:** open the pending ticket, show claim/release, the mandatory review-attestation checkbox, and approve/reject; show the new audit event with `approver:<name>`.
5. **Proof & cases:** show the read-only readiness report and the 20 recorded golden cases with the latest run summary.
6. **API tester:** show `/health`, `/metrics`, and the authenticated endpoints (all ten across nine paths).

## What the safety gates do
- Deterministic scope policy: allowlisted services only auto-approve; admin/out-of-scope patterns fail closed.
- Retrieval relevance floor + SOP citation verification: weak or hallucinated citations cannot auto-approve.
- Injection and temperature-excursion patterns force human review; context injection in retrieved evidence also forces HITL.
- Human approval requires `reviewed_evidence: true`; reject requires a reason; audit events are append-only.
- `AUTO_APPROVED` is a terminal decision state; only human approval moves a ticket to `EXECUTED`.

## Honest limits to say out loud
- Reference implementation, not production or compliance-certified; no customer pilot yet.
- Evaluated on synthetic golden/held-out cases; live-provider quality varies and real-provider held-out evaluation is a manual pre-release gate.
- Static per-user bearer tokens are dev/test only; production requires OIDC/MFA configuration and rejects static submitter/approver API keys.
- `/console` is an unauthenticated local demo; do not expose it publicly without an access gate.
- PII masking and injection detection are pattern-based with documented gaps.
- Readiness proof is local synthetic smoke/scale evidence, not deployed-production or 10M-document proof.
- Local WORM anchor requires an operator-controlled append-only path in production.

## Likely interviewer questions
- **Why not execute auto-approved tickets?** Execution adapters are out of scope; the engine is decision support and records an auditable decision.
- **How is unsafe auto-approval prevented?** Layered deterministic gates + validated citations + relevance floor + human-review routing; see `app/agent.py`, `app/scope.py`, `app/rag.py`.
- **What proves it works?** `scripts/verify_all.sh` (unit/integration, offline 33 groups, mock OIDC, readiness, Playwright) and the recorded eval reports; be clear that model quality is only synthetic so far.
- **How is the audit trail protected?** Append-only Postgres triggers plus signed/chained WORM export; production needs the external anchor path or object-locked bucket; see `docs/THREAT_MODEL.md`.
- **What would you do next?** Real OIDC/MFA, live held-out trials, PII minimization at the contract, intake/execution adapters, retention/object-lock, and the remaining security-audit findings triaged by reachability.
