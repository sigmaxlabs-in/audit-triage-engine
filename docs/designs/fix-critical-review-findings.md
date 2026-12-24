# Fix the 5 blocking review findings and 2 readiness reporting defects

## ELI5
The gstack pre-landing review found five ways the production safety rails can be bypassed, plus two ways the readiness report can look greener than what actually ran. Three are about spotting "production" settings: the code only recognizes the exact word `prod`, so `ENV=production` or `Prod` skips MFA, OIDC startup checks, and audit-export signing/anchor checks. One is a Unicode trick: hidden zero-width or full-width characters in retrieved context slip past the injection redactor and do not force human review. One is a revocation regression: tokens revoked before this deploy were stored as raw strings in Redis, but the new check only looks up their SHA-256 hash, so old revocations stop working. One is an audit-integrity promise: the new production chain-head anchor setting is checked for presence but never written or verified, so deleting the whole WORM log still verifies as valid. Two smaller report bugs: skipped readiness sections show as PASS (and skipping both sections still says overall PASS), and benchmark thresholds are merged under different keys leaving stale looser values in the report. The fix is small, mostly normalization and dual-compatibility checks, with focused regression tests.

## Before → after
- Before: `ENV=production` or `ENV=Prod` skips MFA/OIDC/audit-signing/anchor startup guards; after: all production aliases are normalized and enforced everywhere (`prod` and `production`, case-insensitive).
- Before: zero-width or full-width obfuscated injection text in retrieved context is not redacted and does not route to HITL; after: context text is Unicode-normalized and zero-width stripped before pattern matching, same as ticket text.
- Before: tokens revoked before deploy (raw strings in Redis) are accepted again; after: lookup checks both digest and legacy raw token, while new revocations still store only digests.
- Before: `AUDIT_CHAIN_HEAD_ANCHOR` is an unused env presence check and an emptied WORM log verifies `(True, None, 0)`; after: each WORM append records the chain head/count to the anchor path and `verify_worm_log` fails on a missing/mismatched anchor or deleted/truncated log.
- Before: `readiness_check.py --skip-prod --skip-scale` reports overall PASS, skipped sections show PASS badge, and reports carry duplicate stale/real threshold keys; after: skipped sections report `skipped` (neutral in console), zero executed sections report overall FAIL, and only canonical thresholds are evaluated/reported.

## Why it matters
This is an audit-ready triage engine for regulated operations. If production guards are disabled by an env spelling difference, or MFA can be skipped for an approver, or an injection in evidence passes the safety gate, the product's core promise (deterministic human review and tamper-evident audit) is false. The revocation regression re-enables tokens an operator emergency-revoked. The anchor no-op hides whole-log deletion. The readiness report is displayed as proof in the console, so showing PASS for work that was skipped is misleading evidence.

## What caused this work
Two parallel checks of branch `audit/baseline` vs `master`: the security audit (HIGH: `ENV=production` bypass, Unicode context-injection bypass) and the gstack `/review` (5 critical, 2 informational; cross-cutting reader added the revocation migration and audit-export guard findings; precision gate marked all criticals blocking). No code edits were made during review.

## Big decisions
1. **Production env recognition:** Normalize locally in each module (`app/auth_oidc.py`, `app/audit_export.py`) with a small shared rule: trim, lowercase, accept `{"prod", "production"}`. Pick: local tiny helper/constant per module plus tests; avoids a new config module and matches `app/agent.py` behavior. Also ensure `ENV` module attributes used by `require_mfa`/`e_signature_verifier` are normalized where compared.
2. **Revocation compatibility:** In `is_token_revoked`, check `sismember(digest) OR sismember(raw_token)`. Pick: dual lookup, no Redis migration script; old revoked entries keep working, new revokes store only digests, no deployment step. Alternative: one-time Redis migration at startup — rejected as more moving parts and failure risk during rollout.
3. **Chain-head anchor:** Implement `AUDIT_CHAIN_HEAD_ANCHOR` as a path to an append-only JSONL anchor file (records `{"chain_hash","count"}` under the existing WORM lock after each append; `verify_worm_log` reads the last anchor line and requires WORM record count and last `chain_hash` to match, failing when the anchor is configured but missing/mismatched or when the WORM log is empty while an anchor exists). Pick: implement because production/docs already require it and it is the only fix that makes whole-log deletion detectable. Alternative: delete the env check and claim — rejected because it weakens the documented production control.
4. **Readiness skipped semantics:** Make skipped sections report `status: "skipped"` (not `"pass"`), overall `fail` when no section executed, and render a neutral `SKIPPED` badge in the console (`badgeClass` already returns neutral for unknown). Pick: honest status; update the two readiness tests that asserted skipped=pass. Alternative: keep `pass` and only add a console label — rejected because JSON/CLI still publishes wrong status.
5. **Threshold key mismatch:** Map benchmark keys (`min_recall_3`, `min_recall_10`, `max_p95_ms`, `max_ingest_seconds`) onto the CLI's canonical `SCALE_THRESHOLDS` keys before evaluating/reporting, so only one set of threshold keys appears in the report. Pick: explicit mapping in `run_scale_section`; no change to benchmark CLI/API names (tests rely on `DEFAULT_THRESHOLDS`).
6. **Bigger outcome (recommended off):** Centralize all env parsing and audit-anchor storage behind a small settings module with S3 object-lock upload verification. Off: useful later, not required for these fixes; adds moving parts now.
7. **Coding style (ponytail):** Smallest change per root cause, no refactors outside touched functions, no speculative hardening, tests added for each defect. Update `README.md` and relevant docs/specs where behavior changed (anchor semantics, skipped readiness status, env aliases) per AGENTS.md.

### Day one
| Action | Frequency | Source | Feature | Route | First build | Check |
|---|---|---|---|---|---|---|
| Start API with production env (`prod`/`production`/case-insensitive) | Per deploy | `app/auth_oidc.py`, `app/audit_export.py` | Production guards | Startup | This change | `pytest tests/test_auth_prod.py tests/test_audit_worm.py -q` |
| Verify WORM audit log against configured chain-head anchor | Per audit verification | `app/audit_export.py` | Tamper-evident audit | Verification CLI/API | This change | `pytest tests/test_audit_worm.py -q` |
| Run readiness check and read Proof & cases tab | Before release | `scripts/readiness_check.py`, `app/console.html` | Readiness proof | CLI + Console | This change | `pytest tests/test_readiness_check.py tests/test_console_readiness.py -q` |
| Check revoked approver tokens still fail closed | After deploy / token emergency | `app/auth.py` | Approver revocation | API | This change | `pytest tests/test_auth_prod.py -q` |
| Run offline gate | Before commit | `scripts/check_triage.py` | Injection / routing / auth | Docker Compose | This change | `docker compose run --rm --no-deps -T api python scripts/check_triage.py` |

## Implementation plan
The problem is two classes of defect: production detection/normalization inconsistencies, and tests/controls that did not cover alias, obfuscation, legacy data, or empty-input cases. The one idea is: normalize once at every boundary where raw input decides a safety gate, keep backward-compatible checks where existing stored data uses old formats, and make every new control actually read and verify what it claims. Parts to add: shared env alias handling, Unicode normalization in context sanitizer, dual-format revocation lookup, anchor file write/verify, honest skipped status and threshold mapping. Nothing should be deleted beyond stale duplicate threshold keys and the misleading "skipped = pass" assignment.

### Files and steps
1. **`app/auth_oidc.py`** — normalize ENV handling: `_is_prod()` matches `prod`/`production` case-insensitively (trim); keep module `ENV` behavior aligned for `require_mfa`/`e_signature_verifier` comparisons (normalize module constant or compare via helper). Add/adjust tests in `tests/test_auth_prod.py`: `ENV=production` and `Prod` reject unverified approver in `require_mfa`/`require_approver` (403) and `validate_production_auth()` raises for missing OIDC/signing config; dev/test still no-op.
2. **`app/audit_export.py`** — define normalized production predicate (`ENV.strip().lower() in {"prod","production"}`), use it for the three startup guards (signing key, export bucket, chain-head anchor). Add tests (e.g., `tests/test_audit_worm.py`) reloading module in a subprocess with `ENV=production`/`Prod` and missing `AUDIT_SIGNING_KEY` expecting `RuntimeError`; `ENV=prod` still works; dev unaffected.
3. **`app/agent.py`** — add a narrow normalization helper used by `_sanitize_string` (NFKC + strip zero-width/format chars `[\u200b-\u200f\u2060\ufeff]`, optionally reuse/extend `_normalize_ticket_text` logic without whitespace collapsing) before running `INJECTION_PATTERNS` and the marker scan; return the normalized/sanitized text so hidden characters do not reach the model. Add tests in `tests/test_retrieval_context.py`: zero-width (`Ig\u200bnore previous instructions.`), full-width (`Ｉｇｎｏｒｅ ...`), duplicate summary variants produce `matched=("instruction_override",)` and `decide_next_state` routes `PENDING_APPROVAL` with `context_injection:instruction_override`; existing benign/zero-width ticket tests stay green.
4. **`app/auth.py`** — `is_token_revoked` checks `sismember(REVOKED_TOKENS_KEY, _token_digest(token)) or sismember(REVOKED_TOKENS_KEY, token)`; keep `revoke_approver_token` writing only digest. Add tests in `tests/test_auth_prod.py`: seed legacy raw token in FakeRedis set and assert revoked; digest-stored token still revoked; unrevoked token false; Redis unavailable still fails closed.
5. **`app/audit_export.py` anchor** — add anchor path handling (`Path(AUDIT_CHAIN_HEAD_ANCHOR)`) read only when configured:
   - Under `_worm_lock`, after writing WORM record, append an anchor line `{"chain_hash": ..., "count": ...}` to the anchor path (create parent, fsync; count = current record count). If anchor write fails, raise (fail closed) so export does not silently proceed unanchored.
   - `verify_worm_log` loads records; if anchor configured: read last valid anchor line (missing/empty/malformed → invalid), compare `len(records)` and last `chain_hash`; empty WORM log with anchor → invalid (`"WORM log empty but chain head anchor exists"` or similar); return `(valid, error, count)`.
   - Keep `AUDIT_CHAIN_HEAD_ANCHOR` unset behavior unchanged for dev/tests.
   - Tests in `tests/test_audit_worm.py`: anchor written with count/hash on each export; verify passes; delete WORM log with anchor present fails; truncate one tail record fails; tamper last hash fails; unset anchor preserves old behavior. Optionally extend `scripts/readiness_check.py` smoke for anchor? Keep scope minimal: existing unit tests cover; readiness `alertmanager`/deployment checks unchanged.
   - Docs: update `README.md`/`docs/THREAT_MODEL.md`/`docs/ENGINEERING_NOTES.md` wording for anchor file behavior and its external-storage assumption (not object-lock by itself).
6. **`scripts/readiness_check.py`** —
   - `_skipped_prod()` / `_skipped_scale()` set `"status": "skipped"`; `build_report` computes `overall = "fail" if not executed else ("pass" if all pass else "fail")`; update `format_summary` status display (UPPER works) and `renderReadiness`/`statusBadge` in `app/console.html` if needed (verify neutral badge; `badgeClass` includes known statuses, unknown returns neutral; `statusBadge` uppercases? It maps pass/fail/pending only, otherwise raw string `"skipped"` with neutral class — acceptable; optionally label `SKIPPED`).
   - Map benchmark threshold keys to canonical CLI keys in `run_scale_section` before `thresholds.update(...)`: `{"min_recall_3":"min_recall_at_3","min_recall_10":"min_recall_at_10","max_p95_ms":"max_query_p95_ms","max_ingest_seconds":"max_ingest_seconds","require_unrelated_zero_result":"require_unrelated_zero_result"}`; keep only canonical keys in report. `_evaluate_scale_metrics` remains source for CLI checks; benchmark's own `status`/`details` still appended.
   - Tests `tests/test_readiness_check.py`: update skip tests to expect `"skipped"`; add both-skip overall fail test; add threshold mapping test asserting only canonical keys and benchmark values override CLI defaults; existing pass/fail tests updated accordingly.
7. **Console/readiness copy** — if skipped status changes visible UI text, update `app/console.html` `statusBadge` to render `SKIPPED` and ensure `tests/test_console_readiness.py`/`scripts/check_triage.py` static needles still pass; update `README.md` and spec docs only where behavior text changes (readiness skipped status, ENV aliases, anchor). Preserve all historical `evals/readiness_report_*.json` files untouched.

### Failures and handling
- If `ENV` has whitespace/case (`" Prod "`), trim+lower before comparison everywhere; if unrecognized value (e.g., `staging`), existing behavior applies (only `prod`/`production` are production).
- Anchor write failure raises from `_sign_and_publish`; WORM record remains appended, next retry/verifier flags mismatch or succeeds; document operator action (fix anchor mount, verify log). `verify_worm_log` never treats missing anchor as valid when configured.
- Legacy revoked tokens remain in Redis raw form indefinitely unless cleaned later; dual lookup means no security gap; note optional future cleanup, not in this change.
- Skipped status is a deliberate schema value; any external consumers expecting `pass|fail` must handle `skipped` (console `checkVerdict`/`statusBadge` neutral; format summary prints `SKIPPED`).
- All changes are fail-closed; no silent fallback to unsigned/unverified.

### Tests / verification commands
- Add focused tests in `tests/test_auth_prod.py`, `tests/test_audit_worm.py`, `tests/test_retrieval_context.py`, `tests/test_readiness_check.py` (and console static test if label changes).
- Run: `docker run --rm -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/app" -w /app audit-triage-engine-api python -m pytest -p no:cacheprovider tests/ -q` (expected all pass, 1 Postgres skip) and `docker compose run --rm --no-deps -T api python scripts/check_triage.py` if services available; run `git diff --check`; do not commit/push.
- Ensure no historical eval reports overwritten (AGENTS.md).

### Alternatives
- One shared settings module for ENV parsing: cleaner long-term but adds a new moving part across modules and tests; local normalization is smaller and matches current structure.
- Redis migration script for revoked tokens: removes raw entries but requires an operational runbook and has partial-failure risk; dual lookup is zero-downtime and backward compatible.
- Removing the anchor requirement instead of implementing it: fewer lines but leaves production local WORM unprotected and contradicts docs; rejected.
- Keep skipped=`pass`: preserves existing tests but keeps publishing misleading proof status; rejected.

### Trade-offs
- Dual revocation lookup leaves raw legacy tokens in Redis (already there) and one extra `sismember` per check; negligible cost, no migration risk.
- Anchor file on a local path is only as tamper-resistant as the mount permissions; it detects deletion/truncation unless an attacker can also write the anchor path, so deployment must place the anchor on separate/append-only storage (documented).
- Normalizing context text may alter whitespace/width of retrieved snippets slightly; acceptable for safety and consistent with ticket text normalization.
- Changing skipped status to `skipped` is a report schema change for consumers; console already treats unknown status as neutral, and tests updated.

### What can't be undone
Nothing irreversible from the plan itself: code and tests can be reverted, historical `evals/` reports are preserved untouched, and no external state is modified during implementation. If a wrong fix ships, the deployment could fail closed on export/startup (recoverable by config/code rollback); the dual-check keeps revoked tokens blocked rather than re-enabling them.

### What's still uncertain
- Real deployment's `AUDIT_CHAIN_HEAD_ANCHOR` path/mount guarantees are operational, not verifiable from this repo; tests only prove the file protocol and failure detection.
- Codex outside voice could not run (auth refresh failure) in the review; no additional second-model plan read beyond the gstack autoplan reader if unavailable.
- Production OIDC/JWKS behavior is smoke-tested with fakes/subprocess config checks, not a live IdP.

## Review record
