# Security policy

This repository is a reference implementation and production-profile simulation, not a certified production system.

## Reporting a vulnerability
Use GitHub private Security Advisories for this repository. Do not include live secrets, customer data, or exploit details in public issues.

## Scope
Security-relevant areas: auth/OIDC/MFA, input validation, PII masking, prompt-injection/evidence handling, audit export/WORM/anchor, MCP `mcp_ro` boundary, secrets handling, CI/supply-chain, and deployment configuration. See `docs/THREAT_MODEL.md` and `docs/SECURITY.md` for controls and known limits.

## Supported versions
Reference implementation; no released production support window. Fixes land on `master` through PRs with required CI checks.
