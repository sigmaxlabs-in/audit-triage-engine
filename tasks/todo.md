# Hardening Sprint R3 — Todo

- [x] **Task 1 (L):** Held-out eval set + multi-trial runner + offline check
- [x] **Task 2 (M):** Queue claim/lock/assignment + SLA clock (`app/queue.py`)
- [x] **Task 3 (M):** OIDC/SSO/MFA/e-signature integration points (`app/auth_oidc.py`)
- [x] **Task 4 (M):** WORM/signed audit export (`app/audit_export.py`)
- [x] **Task 5 (S):** Alertmanager paging placeholder (`alertmanager.yml`, compose, `prometheus.yml`)
- [x] **Task 6 (S):** Pilot start criteria gate (`docs/PILOT.md` Section 7.1)
- [x] **Task 7 (S):** Threat model paid-fallback update (`docs/THREAT_MODEL.md` Section 4.15 + 4.16)
- [x] **CP1 verify:** Held-out eval runs 5 trials, Wilson CIs, offline check
- [x] **CP2 verify:** Queue claim/lock race test; auth dev/prod mode; offline checks
- [x] **CP3 verify:** Signed audit export verifies; Alertmanager starts + test alert; offline checks
- [x] **CP4 verify:** PILOT gate checklist; THREAT_MODEL paid-fallback section; full offline check (21 groups)
- [x] **Commit:** atomic commit(s); tag `r3-hardening`; push if remote workflow expected