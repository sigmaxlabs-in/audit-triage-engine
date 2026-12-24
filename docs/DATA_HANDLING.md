# Data handling and privacy boundary

## What is stored
- `tickets` stores raw `description`, `idempotency_key`, `service_name`, status, and bounded `triage_result` (decision fields, evidence snapshot metadata/snippets, masking counts, routing reason).
- `audit_events` is append-only (Postgres trigger rejects UPDATE/DELETE) and stores actor, state transition, attestation/note/reason, and bounded context details.
- WORM audit exports live in the local JSONL directory plus the separate chain-head anchor path (prod-sim volumes `audit_data`, `audit_anchor`).

## What leaves the perimeter
- Only masked ticket/context copies and retrieved SOP snippets go to the configured LLM provider (Groq → optional free OpenRouter → optional opt-in paid fallback). PII masking is precision-first regex (emails, employee IDs, phones, SSNs, Luhn-valid cards, honorific/labelled/prose/non-Latin names, exact person keys) with documented gaps; it is not NER and not a compliance certification.
- API responses: approvers receive full ticket description/audit/evidence; non-approvers receive redacted descriptions, no audit events, and no model free-text (`reasoning`, `recommended_action`).

## Rules for testers
- Use synthetic data only. Do not paste customer PII, real patient/employee data, credentials, or production exports into the demo/sandbox.
- `.env`, `.env.prod.sim`, `.prod-sim/`, backups, and runtime volumes are gitignored; never commit them.
- Delete local volumes with `scripts/prod_sim_down.sh --volumes` when done; this does not touch repository files or historical `evals/` reports.

## Retention and deletion
No automated retention/deletion policy is implemented. Local data persists in Docker volumes until explicitly removed. A production deployment needs a documented retention period, deletion workflow, backup expiration, and data-processing agreement with the chosen LLM/IdP providers.
