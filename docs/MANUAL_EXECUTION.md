# Manual execution handoff

This engine is decision support. It does **not** execute downstream actions automatically; `AUTO_APPROVED` is terminal and human approval `PENDING_APPROVAL -> EXECUTED` records an audited decision only.

## Operator checklist after `EXECUTED`
1. Confirm the ticket ID, approver identity (`approver:<name>`), `review_attestation.reviewed_evidence=true`, and cited SOPs in the audit trail/export.
2. Perform the approved action in the downstream system using your normal SOP and change-control process.
3. Record the downstream reference (work order, change ID, timestamp) in the pilot log; do not write external credentials into ticket descriptions.
4. If the downstream action fails, do not rewrite audit history; open a follow-up incident record and use the runbook incident steps.

## Why no automatic adapter
The reference implementation intentionally avoids executing regulated actions without validated system-specific connectors, role approvals, and rollback controls. Any future execution adapter must:
- require human `EXECUTED` state and explicit per-system allowlist;
- carry idempotency keys and bounded retries;
- audit request/response metadata without storing secrets;
- have a tested rollback/compensation path and staging validation.
