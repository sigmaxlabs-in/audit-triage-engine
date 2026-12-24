# Contributing

1. Branch from `master`; keep changes small and scoped.
2. Do not commit `.env`, `.env.prod.sim`, `.prod-sim/`, backups, real API keys, or customer data.
3. Run before opening a PR:
   ```bash
   scripts/verify_all.sh
   scripts/verify_prod_sim.sh   # when touching prod-sim/compose/auth/audit/alerting
   ```
4. Preserve historical `evals/` reports; never overwrite earlier evidence.
5. Update README/docs when behavior, limits, or claims change.
6. PRs require green `offline-checks`, `mock-eval`, and `playwright-e2e` checks and one approving review.
7. Never bypass branch protection or commit generated secrets; use the PR template checklist.
