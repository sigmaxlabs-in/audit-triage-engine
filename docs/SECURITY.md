# Security overview

This is a hardened reference implementation, not a certification or third-party audited production system. See [`THREAT_MODEL.md`](THREAT_MODEL.md) for asset/threat detail and residual gaps.

## Implemented controls
- **Authn/authz:** dev/test static per-user approver tokens; production (`ENV=prod|production`) requires OIDC JWTs (`aud`/`exp`/`iss`/`sub` required, per-validation JWKS freshness by default, revocation checked) and MFA for approver roles; static submitter/approver keys rejected.
- **Review integrity:** approve requires `reviewed_evidence: true`; reject requires reason; non-requester guard; claims cleared on terminal transitions; append-only `audit_events` trigger.
- **Input/runtime safety:** bounded request fields, injection/PII Unicode normalization, Retry-After clamped, non-retryable provider errors don't trip shared circuit breakers, logs/table output control-character sanitized, context-injection duplicate marker stripped.
- **Data boundaries:** non-approver GET strips description/audit/model free-text; MCP uses `mcp_ro` SELECT-only on `sop_chunks`/`tickets`/`sop_versions`; mask before external LLM; mcp_ro sessions terminated on rotation.
- **Audit export:** metadata-bound HMAC signatures, chain continuity, fail-closed signing key requirement, WORM append + separate anchor verification, REPEATABLE READ snapshot.
- **Eval honesty:** fail-closed vacuous gates; historical reports preserved; scope policy validated for golden/heldout.
- **Supply-chain/CI:** pinned Python dependencies, pinned GitHub Actions SHAs, pinned Playwright version, branch protection with required checks.

## Known limits
- OIDC/MFA verified against local Keycloak with an attribute-mapped claim, not live TOTP/WebAuthn enrollment or a hosted IdP.
- PII/injection detection is pattern-based with documented gaps (not NER/LLM-classified); no field-level encryption or retention automation.
- `/console` Basic auth is optional/local; public hosted access needs TLS + front-door access control not included.
- `AUDIT_CHAIN_HEAD_ANCHOR` local file is only as strong as its mount/permission controls.
- No third-party penetration test or formal GxP validation; see audit closure summary in `docs/ENGINEERING_NOTES.md`.

## Reporting
Open a private GitHub Security Advisory for this repository; do not include real secrets or customer data in public issues.
