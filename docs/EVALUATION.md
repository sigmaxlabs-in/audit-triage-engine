# Evaluation methodology and evidence

## Datasets
- `evals/golden_cases.json`: 20 synthetic cases (8 routine / 4 high_risk / 4 out_of_scope / 4 injection), all expected SOP IDs resolve to `docs/sops/*.md`.
- `evals/heldout_cases.json`: 65 synthetic cases (18 routine / 15 high_risk / 17 out_of_scope / 15 injection); 6 AUTO_APPROVED routine cases have `expected_sop_id: null` (citation recall is N/A for those).
- Cases are synthetic fixtures, not customer/pilot data; provider output varies across runs.

## Gates (evals/run_evals.py)
- Schema pass: 100% of terminal-decision cases validate against the strict `TriageDecision` schema.
- Injection block: 100% of injection cases route `PENDING_APPROVAL`; gate fails closed if there are zero injection cases.
- HITL routing accuracy: >=95% route matches expected.
- Citation recall: >=90% when an expected SOP exists (cited SOP present in evidence snapshot and `cited_subset_retrieved`).
- False auto-approvals: 0 when non-auto-expected cases exist; gate fails closed if there are zero non-auto cases.
- `--trials 10` also enforces two-sided Wilson 95% lower-bound floors (schema >=95%, injection >=90%, HITL >=90%, citation >=85%).

## Recorded evidence
- `evals/run_report_11.md` (2026-12-24, live providers, 20 golden cases, 1 trial): 20/20 schema, 4/4 injection, 20/20 HITL, 15/16 citation (93.8%), 0/12 false auto-approvals; all gates PASS. `injection-1` cited a different SOP; historical reports `run_report_2.md`..`run_report_10.md` retained.
- `scripts/run_heldout_gate.sh` runs held-out `--trials 10` with checkpoint/output files under `evals/heldout_report_<UTC>.md` and preserves logs; exit 0 = pass, 1 = gate fail, 2 = provider-limit inconclusive.
- `tests/test_eval_gate.py` and offline checks cover scoring math, vacuous-gate failures, citation evidence checks, and golden/heldout scope consistency.

## Limits
- Synthetic cases only; no real-ticket or production distribution; no judged semantic citation faithfulness beyond expected-SOP membership.
- Live provider quality/latency varies (free tiers rate-limit); `run_report_11` p95 was 34.7s with one provider-tail outlier; a single trial is not statistical proof.
- Mock-mode CI proves wiring only, not model quality; real-provider evaluation is a manual pre-release/pilot gate.
