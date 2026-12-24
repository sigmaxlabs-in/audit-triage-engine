# Branch Protection Rules — `master` branch (enabled)

These branch protection rules are configured on the GitHub `master` branch of `audit-triage-engine` (enabled 2026-12-24 via the branch-protection API). A red required check blocks merges from pull requests.

## Protected branch

`master`

## 1. Require a pull request before merging

- **Require a pull request before merging:** Enabled
- **Require approvals:** 1 approved review required
- **Dismiss stale pull request approvals when new commits are pushed:** Enabled
- **Require conversation resolution before merging:** Enabled
- **Allow force pushes:** Disabled
- **Allow deletions:** Disabled
- **Enforce for administrators:** Off (`enforce_admins: false`; an admin can still bypass in an emergency)

## 2. Require status checks to pass before merging

**Require status checks:** Enabled
**Require branches to be up to date before merging:** Enabled

The following status checks (CI jobs) are defined in `.github/workflows/ci.yml` and are required:

| CI job | Purpose | Mode | Gate threshold |
|--------|---------|------|----------------|
| `offline-checks` | `python -m pytest tests/`, 33-group offline checker (`scripts/check_triage.py`; service-dependent groups skip visibly when Redis/Postgres are absent), and alertmanager/prometheus YAML validation | Offline, no provider calls | pytest passes; 33/33 groups pass; exit 0 |
| `mock-eval` | Mock-mode E2E (`scripts/measure_triage.py --mock`) against a fresh compose stack | Mock mode (`LLM_MOCK_MODE=1`), wiring only | no `harness_error` rows; injection-baseline row blocked |
| `playwright-e2e` | Mock-mode Playwright console E2E (`node scripts/test_console.cjs`) against a fresh compose stack | Mock mode, wiring only | live submit routes, approve/reject/claim/export/mobile checks pass |

Real-provider golden/held-out evaluation (`evals/run_evals.py` with live keys) is a **manual pre-release gate**, not a mock-mode CI job: mock decisions cannot satisfy its model-quality thresholds.

## 3. Code owner reviews

- Code owner review is not required for this repo; the single required approver review above is the gating review.

## 4. How these rules map to the CI gate

`.github/workflows/ci.yml` defines three jobs:

1. `offline-checks` — installs dependencies, runs `python -m pytest tests/`, runs `python scripts/check_triage.py` (33 groups), and validates `alertmanager.yml` and `prometheus_alerts.yml`. Fails (`exit 1`) if tests or any group fail.
2. `mock-eval` — starts the stack with `.env.ci`, ingests SOPs, and runs `scripts/measure_triage.py --mock`. Depends on `offline-checks`.
3. `playwright-e2e` — starts the stack with `.env.ci`, ingests SOPs, and runs the mock-mode console E2E. Depends on `offline-checks` and `mock-eval`.

Real-provider golden/held-out evaluation (`python evals/run_evals.py` with live provider keys) is run manually as a pre-release gate; it is not a mock-mode CI job because mock decisions cannot satisfy its model-quality thresholds.

## 5. Enforcement status

- **Current status:** enabled on `master` with required checks `offline-checks`, `mock-eval`, and `playwright-e2e`; force pushes and deletions are disabled; 1 approving review and conversation resolution are required.
- Feature branches are not protected but must target `master` through a pull request once merged.
- Verify or adjust under **Settings → Branches → Branch protection rules** (or via the GitHub branch-protection API) with a named owner for ongoing maintenance.
