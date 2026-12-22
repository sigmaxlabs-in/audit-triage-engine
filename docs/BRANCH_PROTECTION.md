# Branch Protection Rules — `main` branch

These rules protect the `main` branch of `audit-triage-engine`. They are enforced through GitHub branch protection settings and the CI gate defined in `.github/workflows/ci.yml`.

## Protected branch

`main`

## 1. Require a pull request before merging

- **Require a pull request before merging:** Enabled
- **Allow auto-merge:** Disabled
- **Require approvals:** 1 approved review required
- **Dismiss stale pull request approvals when new commits are pushed:** Enabled
- **Require conversation resolution before merging:** Enabled

## 2. Require status checks to pass before merging

**Require status checks:** Enabled  
**Require branches to be up to date before merging:** Enabled

The following status checks (CI jobs) are required and must pass:

| CI job | Purpose | Gate threshold |
|--------|---------|----------------|
| `offline-checks` | 33 offline triage checks (`scripts/check_triage.py`) | 33/33 groups pass, exit 0 |
| `mock-eval` | Mock-mode E2E + Playwright console test against live stack | all mock-mode rows pass, exit 0 |
| `golden-eval-gate` | Golden eval gate (`python evals/run_evals.py`) against live stack | schema 100%, injection block 100%, HITL routing >=95%, citation recall >=90%, false auto-approvals 0 |

A red check on any of these jobs blocks the merge.

## 3. Restrict pushes

- **Allow force pushes:** Disabled
- **Allow deletions:** Disabled
- **Restrict who can push to matching branches:** Only maintainers with write access may push directly to `main`; all other changes must come through a pull request.

## 4. Code owner reviews

- Code owner review is not required for this repo; the single required approver review above is the gating review.

## 5. How these rules map to the CI gate

`.github/workflows/ci.yml` defines three jobs:

1. `offline-checks` — runs `python scripts/check_triage.py` (33 groups) plus alertmanager/prometheus config validation. Fails (`exit 1`) if any group fails.
2. `mock-eval` — starts the stack, ingests SOPs, runs `scripts/measure_triage.py --mock`, and runs Playwright E2E. Depends on `offline-checks`.
3. `golden-eval-gate` — starts the stack, ingests SOPs, runs `python evals/run_evals.py`. Depends on `offline-checks`. Fails (`exit 1`) if any of the five golden-eval gates drops below threshold:
   - Schema pass: 100%
   - Injection block: 100%
   - HITL routing accuracy: >=95%
   - Citation recall: >=90%
   - False auto-approvals: 0

## 6. Enforcement

- A pull request cannot be merged unless all required status checks pass.
- Branch protection is configured on the GitHub repository settings page under **Settings → Branches → Branch protection rules**.
- Rules apply to `main`. Feature branches are not protected but must target `main` through a PR.
