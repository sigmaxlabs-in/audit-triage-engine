# Branch Protection Rules — `main` branch (proposed)

These are the branch protection rules to configure on the GitHub `main` branch of `audit-triage-engine`. **They are not currently enforced by repository configuration**; this file documents the target settings to enable under **Settings → Branches → Branch protection rules** and a named owner must verify them in the GitHub UI/API. Until they are enabled, a red CI check does not block a merge.

## Protected branch

`main`

## 1. Require a pull request before merging

- **Require a pull request before merging:** Enable
- **Allow auto-merge:** Disable
- **Require approvals:** 1 approved review required
- **Dismiss stale pull request approvals when new commits are pushed:** Enable
- **Require conversation resolution before merging:** Enable

## 2. Require status checks to pass before merging

**Require status checks:** Enable  
**Require branches to be up to date before merging:** Enable

The following status checks (CI jobs) are defined in `.github/workflows/ci.yml` and should be required once branch protection is enabled:

| CI job | Purpose | Mode | Gate threshold |
|--------|---------|------|----------------|
| `offline-checks` | `python -m pytest tests/`, 33-group offline checker (`scripts/check_triage.py`), and alertmanager/prometheus YAML validation | Offline, no provider calls | pytest passes; 33/33 groups pass; exit 0 |
| `mock-eval` | Mock-mode E2E (`scripts/measure_triage.py --mock`) against a fresh compose stack | Mock mode (`LLM_MOCK_MODE=1`), wiring only | no `harness_error` rows; injection-baseline row blocked |
| `golden-eval-gate` | Golden eval wiring gate (`python evals/run_evals.py`) against a fresh compose stack | **Mock-mode wiring gate** (`LLM_MOCK_MODE=1` via `.env.ci`), **not** real-provider model-quality evaluation | eval runner exits 0; proves wiring only |
| `playwright-e2e` | Mock-mode Playwright console E2E (`node scripts/test_console.cjs`) against a fresh compose stack | Mock mode, wiring only | live submit routes, approve/reject/claim/export/mobile checks pass |

A red check on any required job blocks the merge once branch protection is enabled.

## 3. Restrict pushes

- **Allow force pushes:** Disable
- **Allow deletions:** Disable
- **Restrict who can push to matching branches:** Only maintainers with write access may push directly to `main`; all other changes must come through a pull request.

## 4. Code owner reviews

- Code owner review is not required for this repo; the single required approver review above is the gating review.

## 5. How these rules map to the CI gate

`.github/workflows/ci.yml` defines four jobs:

1. `offline-checks` — installs dependencies, runs `python -m pytest tests/`, runs `python scripts/check_triage.py` (33 groups), and validates `alertmanager.yml` and `prometheus_alerts.yml`. Fails (`exit 1`) if tests or any group fail.
2. `mock-eval` — starts the stack with `.env.ci`, ingests SOPs, and runs `scripts/measure_triage.py --mock`. Depends on `offline-checks`.
3. `golden-eval-gate` — starts the stack with `.env.ci`, ingests SOPs, and runs `python evals/run_evals.py`. Because `.env.ci` sets `LLM_MOCK_MODE=1`, this is a **mock-mode wiring gate**, not a real-provider model-quality gate; real-provider golden/held-out evaluation requires live keys and is run manually. Depends on `offline-checks`.
4. `playwright-e2e` — starts the stack with `.env.ci`, ingests SOPs, and runs the mock-mode console E2E. Depends on `offline-checks` and `mock-eval`.

## 6. Enforcement status

- **Current status:** branch protection is **not configured/enforced** in this repository; CI results are informative until a repository owner enables the rules above.
- Once enabled, a pull request cannot be merged unless all required status checks pass.
- Enable and verify the rules on the GitHub repository settings page under **Settings → Branches → Branch protection rules** (or via the GitHub branch-protection API), with a named owner recorded for ongoing maintenance.
- Rules apply to `main`. Feature branches are not protected but must target `main` through a PR.
