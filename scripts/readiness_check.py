#!/usr/bin/env python3
"""Canonical readiness CLI: prod-profile smoke checks + synthetic scale benchmark."""

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

METRIC_KEYS = (
    "ingest_seconds",
    "query_p50_ms",
    "query_p95_ms",
    "recall_at_3",
    "recall_at_10",
    "unrelated_zero_result",
)
SCALE_THRESHOLDS = {
    "max_ingest_seconds": 120.0,
    "max_query_p50_ms": 500.0,
    "max_query_p95_ms": 1000.0,
    "min_recall_at_3": 0.90,
    "min_recall_at_10": 0.95,
    "require_unrelated_zero_result": True,
}
_BENCHMARK_THRESHOLD_KEYS = {
    "min_recall_3": "min_recall_at_3",
    "min_recall_10": "min_recall_at_10",
    "max_p95_ms": "max_query_p95_ms",
    "max_ingest_seconds": "max_ingest_seconds",
    "require_unrelated_zero_result": "require_unrelated_zero_result",
}


def _utc_now():
    return datetime.now(timezone.utc)


def _iso_utc(now):
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _git_sha():
    override = os.getenv("GIT_SHA", "").strip()
    if override:
        return override
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=5,
        )
        sha = proc.stdout.strip()
        return sha if proc.returncode == 0 and sha else "unknown"
    except Exception:
        return "unknown"


def run_scale_benchmark(docs: int = 1000, seed: int = 42) -> dict:
    from scripts.scale_benchmark import run_scale_benchmark as benchmark

    return benchmark(docs=docs, seed=seed)


def _empty_metrics():
    return {
        "ingest_seconds": None,
        "query_p50_ms": None,
        "query_p95_ms": None,
        "recall_at_3": None,
        "recall_at_10": None,
        "unrelated_zero_result": False,
    }


def _evaluate_scale_metrics(metrics, thresholds):
    problems = []
    for key in METRIC_KEYS[:-1]:
        value = metrics.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            problems.append(f"missing or invalid metric: {key}")
    if not isinstance(metrics.get("unrelated_zero_result"), bool):
        problems.append("missing or invalid metric: unrelated_zero_result")
    if problems:
        return problems

    if metrics["ingest_seconds"] > thresholds["max_ingest_seconds"]:
        problems.append(
            f"ingest_seconds {metrics['ingest_seconds']} > max {thresholds['max_ingest_seconds']}"
        )
    if metrics["query_p50_ms"] > thresholds["max_query_p50_ms"]:
        problems.append(
            f"query_p50_ms {metrics['query_p50_ms']} > max {thresholds['max_query_p50_ms']}"
        )
    if metrics["query_p95_ms"] > thresholds["max_query_p95_ms"]:
        problems.append(
            f"query_p95_ms {metrics['query_p95_ms']} > max {thresholds['max_query_p95_ms']}"
        )
    if metrics["recall_at_3"] < thresholds["min_recall_at_3"]:
        problems.append(
            f"recall_at_3 {metrics['recall_at_3']} < min {thresholds['min_recall_at_3']}"
        )
    if metrics["recall_at_10"] < thresholds["min_recall_at_10"]:
        problems.append(
            f"recall_at_10 {metrics['recall_at_10']} < min {thresholds['min_recall_at_10']}"
        )
    if thresholds["require_unrelated_zero_result"] and metrics["unrelated_zero_result"] is not True:
        problems.append("unrelated_zero_result must be True")
    return problems


def run_scale_section(docs: int) -> dict:
    thresholds = dict(SCALE_THRESHOLDS)
    metrics = _empty_metrics()
    try:
        result = run_scale_benchmark(docs)
    except Exception as exc:
        return {
            "status": "fail",
            "docs": docs,
            "metrics": metrics,
            "thresholds": thresholds,
            "details": f"Scale benchmark failed: {type(exc).__name__}: {exc}",
        }

    if not isinstance(result, dict):
        return {
            "status": "fail",
            "docs": docs,
            "metrics": metrics,
            "thresholds": thresholds,
            "details": f"Scale benchmark returned {type(result).__name__}, expected dict",
        }

    if isinstance(result.get("thresholds"), dict):
        for source_key, target_key in _BENCHMARK_THRESHOLD_KEYS.items():
            if source_key in result["thresholds"]:
                thresholds[target_key] = result["thresholds"][source_key]
    source = result.get("metrics") if isinstance(result.get("metrics"), dict) else result
    for key in METRIC_KEYS:
        if key in source:
            metrics[key] = source[key]

    problems = _evaluate_scale_metrics(metrics, thresholds)
    if result.get("passed") is False or result.get("status") == "fail":
        problems.append(str(result.get("details") or "scale benchmark reported failure"))

    source_details = result.get("details")
    if problems:
        detail = "; ".join(problems)
        if source_details:
            detail = f"{detail} ({source_details})"
    else:
        detail = str(source_details) if source_details else f"Scale benchmark passed for {docs} docs."

    return {
        "status": "fail" if problems else "pass",
        "docs": docs,
        "metrics": metrics,
        "thresholds": thresholds,
        "details": detail,
    }


def _run_smoke_script(code: str, env_overrides: dict, timeout: int = 20):
    # Subprocess isolation keeps ENV-at-import auth modules from polluting this process.
    env = os.environ.copy()
    for key, value in env_overrides.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + pythonpath if pythonpath else "")
    try:
        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    if proc.returncode == 0:
        lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
        return True, lines[-1] if lines else "ok"
    lines = [line for line in proc.stderr.strip().splitlines() if line.strip()]
    if not lines:
        lines = [line for line in proc.stdout.strip().splitlines() if line.strip()]
    detail = lines[-1] if lines else f"exit code {proc.returncode}"
    return False, detail[:240]


STARTUP_GUARD_SCRIPT = r"""
import os
from app import auth_oidc as oidc

def expect_raises(fragment, fn):
    try:
        fn()
    except RuntimeError as exc:
        assert fragment in str(exc), f"expected {fragment!r} in {exc!r}"
        return
    raise AssertionError(f"expected RuntimeError containing {fragment!r}")

os.environ["ENV"] = "prod"
for key in ("OIDC_ISSUER", "OIDC_AUDIENCE", "OIDC_JWKS_URL", "AUDIT_SIGNING_KEY"):
    os.environ[key] = ""
os.environ["MFA_REQUIRED_ROLES"] = "approver,admin"
expect_raises("OIDC", oidc.validate_production_auth)

os.environ["OIDC_ISSUER"] = "https://idp.example"
os.environ["OIDC_AUDIENCE"] = "triage"
os.environ["OIDC_JWKS_URL"] = "https://idp.example/.well-known/jwks.json"
os.environ["MFA_REQUIRED_ROLES"] = "submitter"
expect_raises("MFA", oidc.validate_production_auth)

os.environ["MFA_REQUIRED_ROLES"] = "approver,admin"
os.environ["AUDIT_SIGNING_KEY"] = ""
expect_raises("AUDIT_SIGNING_KEY", oidc.validate_production_auth)

os.environ["AUDIT_SIGNING_KEY"] = "s" * 64
oidc.validate_production_auth()
print("prod startup guard rejects missing OIDC/MFA/signing key and accepts valid config")
"""

STATIC_APPROVER_PROD_SCRIPT = r"""
import asyncio
from fastapi import HTTPException
import app.auth as auth
import app.auth_oidc as oidc

class FakeRedis:
    def sismember(self, key, member):
        return False

auth._get_redis = lambda: FakeRedis()
token = "approver-token-priya-123"
try:
    auth.get_current_principal(token)
except HTTPException as exc:
    assert exc.status_code == 401, exc.status_code
else:
    raise AssertionError("static approver accepted by auth in prod")

try:
    asyncio.run(oidc.get_current_principal_hybrid(x_api_key=token))
except HTTPException as exc:
    assert exc.status_code == 401, exc.status_code
else:
    raise AssertionError("static approver accepted by hybrid auth in prod")

try:
    auth.get_current_principal("submitter-key-123")
except HTTPException as exc:
    assert exc.status_code == 401, exc.status_code
else:
    raise AssertionError("static submitter accepted in prod")
print("static submitter/approver API keys rejected with 401 in prod")
"""

STATIC_APPROVER_DEV_TEST_SCRIPT = r"""
import asyncio
import os
import app.auth as auth
import app.auth_oidc as oidc

class FakeRedis:
    def sismember(self, key, member):
        return False

auth._get_redis = lambda: FakeRedis()
token = "approver-token-priya-123"
for mode in ("dev", "test"):
    os.environ["ENV"] = mode
    principal = auth.get_current_principal(token)
    assert principal.role == "approver" and principal.actor_id == "Priya"
    hybrid = asyncio.run(oidc.get_current_principal_hybrid(x_api_key=token))
    assert oidc.require_approver(hybrid) == "Priya"
print("static approver API key accepted in dev and test")
"""

MFA_PROD_SCRIPT = r"""
from fastapi import HTTPException
import app.auth_oidc as oidc
from app.auth import Principal

bad = Principal("approver", "alice", mfa_verified=False)
for fn in (oidc.require_mfa, oidc.require_approver):
    try:
        fn(bad)
    except HTTPException as exc:
        assert exc.status_code == 403, exc.status_code
    else:
        raise AssertionError(f"{fn.__name__} accepted approver without MFA in prod")

good = Principal("approver", "alice", mfa_verified=True)
assert oidc.require_mfa(good) == good
assert oidc.require_approver(good) == "alice"
print("approver MFA enforced in prod (unverified rejected 403, verified accepted)")
"""

REVOCATION_SCRIPT = r"""
import app.auth as auth

auth._get_redis = lambda: None
assert auth.is_token_revoked("approver-token-priya-123") is True

class BrokenRedis:
    def sismember(self, key, member):
        raise RuntimeError("redis unavailable")

auth._get_redis = lambda: BrokenRedis()
assert auth.is_token_revoked("approver-token-priya-123") is True
print("token revocation fails closed when Redis is unavailable or errors")
"""


def _run_check(name, fn):
    try:
        ok, detail = fn()
    except Exception as exc:
        ok, detail = False, f"{type(exc).__name__}: {exc}"
    return {
        "name": name,
        "status": "pass" if ok else "fail",
        "detail": str(detail),
    }


def _auth_checks():
    static_env = {
        "ENV": "prod",
        "SUBMITTER_API_KEY": "submitter-key-123",
        "APPROVER_TOKENS": "Priya:approver-token-priya-123",
    }
    return [
        _run_check(
            "prod_startup_guard",
            lambda: _run_smoke_script(
                STARTUP_GUARD_SCRIPT,
                {
                    "ENV": "prod",
                    "OIDC_ISSUER": "",
                    "OIDC_AUDIENCE": "",
                    "OIDC_JWKS_URL": "",
                    "AUDIT_SIGNING_KEY": "",
                    "MFA_REQUIRED_ROLES": "approver,admin",
                },
            ),
        ),
        _run_check(
            "prod_static_approver_rejected",
            lambda: _run_smoke_script(STATIC_APPROVER_PROD_SCRIPT, static_env),
        ),
        _run_check(
            "dev_test_static_approver_allowed",
            lambda: _run_smoke_script(
                STATIC_APPROVER_DEV_TEST_SCRIPT,
                {**static_env, "ENV": "dev"},
            ),
        ),
        _run_check(
            "prod_approver_mfa_enforced",
            lambda: _run_smoke_script(
                MFA_PROD_SCRIPT,
                {"ENV": "prod", "MFA_REQUIRED_ROLES": "approver,admin"},
            ),
        ),
        _run_check(
            "revocation_fails_closed",
            lambda: _run_smoke_script(REVOCATION_SCRIPT, {"ENV": "dev"}),
        ),
    ]


def _env_values(env):
    if isinstance(env, dict):
        return [("" if v is None else str(v)) for v in env.values()], {
            str(k): "" if v is None else str(v) for k, v in env.items()
        }
    values = {}
    for item in env or []:
        key, sep, value = str(item).partition("=")
        if sep:
            values[key] = value
    return [str(v) for v in (env or [])], values


def _deployment_checks():
    checks = []

    def dockerfile_check():
        text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        problems = []
        if not re.search(r"(?m)^\s*USER\s+(?!root\b)\S+", text):
            problems.append("missing non-root USER")
        if "--reload" in text:
            problems.append("--reload present")
        if problems:
            return False, "; ".join(problems)
        return True, "Dockerfile runs as non-root without --reload"

    def compose_check():
        text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        problems = []
        for match in re.finditer(
            r"(?mi)^\s*(?:-\s*)?image:\s*['\"]?([^#\s'\"]+)", text
        ):
            if match.group(1).strip().endswith(":latest"):
                problems.append(f":latest image tag: {match.group(1).strip()}")
        compose = yaml.safe_load(text) or {}
        services = compose.get("services", {}) if isinstance(compose, dict) else {}
        for svc in services.values():
            if not isinstance(svc, dict):
                continue
            image = svc.get("image")
            if isinstance(image, str) and image.strip().endswith(":latest"):
                problems.append(f":latest image tag: {image.strip()}")
            _, env_map = _env_values(svc.get("environment"))
            password = env_map.get("POSTGRES_PASSWORD")
            if password is not None and password.strip().strip("'\"") == "postgres":
                problems.append("hardcoded POSTGRES_PASSWORD: postgres")
        if re.search(
            r"(?mi)^\s*-?\s*POSTGRES_PASSWORD\s*[:=]\s*['\"]?postgres['\"]?\s*(?:#.*)?$",
            text,
        ):
            problems.append("hardcoded POSTGRES_PASSWORD: postgres")
        if problems:
            return False, "; ".join(dict.fromkeys(problems))
        return True, "docker-compose images pinned and no hardcoded postgres password"

    def alertmanager_check():
        text = (ROOT / "alertmanager.yml").read_text(encoding="utf-8")
        if "changeme" in text.lower():
            return False, "changeme placeholder found"
        return True, "alertmanager has no changeme placeholder"

    for name, fn in (
        ("dockerfile_hardened", dockerfile_check),
        ("compose_hardened", compose_check),
        ("alertmanager_hardened", alertmanager_check),
    ):
        checks.append(_run_check(name, fn))
    return checks


def run_prod_profile_smoke() -> dict:
    checks = _auth_checks() + _deployment_checks()
    failed = [check["name"] for check in checks if check["status"] != "pass"]
    if failed:
        details = f"Failed prod-profile checks: {', '.join(failed)}"
    else:
        details = f"All {len(checks)} prod-profile smoke checks passed."
    return {
        "status": "fail" if failed else "pass",
        "checks": checks,
        "details": details,
    }


def _skipped_prod():
    return {
        "status": "skipped",
        "checks": [],
        "details": "Skipped (--skip-prod)",
        "skipped": True,
    }


def _skipped_scale(docs):
    return {
        "status": "skipped",
        "docs": docs,
        "metrics": _empty_metrics(),
        "thresholds": dict(SCALE_THRESHOLDS),
        "details": "Skipped (--skip-scale)",
        "skipped": True,
    }


def build_report(docs: int, run_prod: bool = True, run_scale: bool = True, now=None) -> dict:
    now = now or _utc_now()
    sections = {
        "prod_profile": run_prod_profile_smoke() if run_prod else _skipped_prod(),
        "scale": run_scale_section(docs) if run_scale else _skipped_scale(docs),
    }
    executed = [s for s in sections.values() if not s.get("skipped")]
    overall = (
        "fail"
        if not executed
        else ("pass" if all(s.get("status") == "pass" for s in executed) else "fail")
    )
    return {
        "generated_at": _iso_utc(now),
        "git_sha": _git_sha(),
        "overall_status": overall,
        "sections": sections,
    }


def write_report(report: dict, output=None, now=None) -> Path:
    now = now or _utc_now()
    if output is None:
        base = ROOT / "evals" / f"readiness_report_{now.strftime('%Y%m%dT%H%M%SZ')}.json"
    else:
        base = Path(output)
    base.parent.mkdir(parents=True, exist_ok=True)
    path = base
    counter = 1
    while True:
        try:
            with path.open("x", encoding="utf-8") as handle:
                json.dump(report, handle, indent=2)
                handle.write("\n")
            return path
        except FileExistsError:
            path = base.parent / f"{base.stem}_{counter}{base.suffix}"
            counter += 1


def _format_number(value):
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        return f"{value:.3f}"
    return "n/a"


def format_summary(report: dict, report_path: Path) -> str:
    lines = [
        f"Readiness check @ {report['generated_at']} (git {report['git_sha']})",
        f"Report: {report_path}",
        "",
        "| Section | Status | Details |",
        "|---|---|---|",
    ]
    sections = report["sections"]
    prod = sections.get("prod_profile", {})
    if prod.get("skipped"):
        prod_detail = prod.get("details", "skipped")
    else:
        checks = prod.get("checks", [])
        passed = sum(1 for c in checks if c.get("status") == "pass")
        prod_detail = f"{passed}/{len(checks)} checks passed"
    lines.append(f"| prod_profile | {prod.get('status', '?').upper()} | {prod_detail} |")

    scale = sections.get("scale", {})
    fields = {
        "ingest_s": scale.get("metrics", {}).get("ingest_seconds"),
        "p50_ms": scale.get("metrics", {}).get("query_p50_ms"),
        "p95_ms": scale.get("metrics", {}).get("query_p95_ms"),
        "recall@3": scale.get("metrics", {}).get("recall_at_3"),
        "recall@10": scale.get("metrics", {}).get("recall_at_10"),
        "unrelated_zero": scale.get("metrics", {}).get("unrelated_zero_result"),
    }
    if scale.get("skipped"):
        scale_detail = scale.get("details", "skipped")
    else:
        if fields["unrelated_zero"] is True:
            unrelated = "true"
        elif fields["unrelated_zero"] is False:
            unrelated = "false"
        else:
            unrelated = "n/a"
        scale_detail = (
            f"docs={scale.get('docs')} "
            f"ingest_s={_format_number(fields['ingest_s'])} "
            f"p50_ms={_format_number(fields['p50_ms'])} "
            f"p95_ms={_format_number(fields['p95_ms'])} "
            f"recall@3={_format_number(fields['recall@3'])} "
            f"recall@10={_format_number(fields['recall@10'])} "
            f"unrelated_zero={unrelated}"
        )
    lines.append(f"| scale | {scale.get('status', '?').upper()} | {scale_detail} |")
    lines.append("")

    for check in prod.get("checks", []):
        lines.append(
            f"  [{check['status'].upper():<4}] {check['name']}: {check['detail']}"
        )
    if not prod.get("skipped"):
        lines.append(f"  prod_profile details: {prod.get('details', '')}")
    if not scale.get("skipped"):
        lines.append(f"  scale details: {scale.get('details', '')}")
    lines.append("")
    lines.append(f"OVERALL: {report['overall_status'].upper()}")
    return "\n".join(lines)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Run prod-profile smoke checks and the synthetic scale benchmark."
    )
    parser.add_argument("--docs", type=int, default=1000)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--json", action="store_true", dest="json_output")
    parser.add_argument("--skip-scale", action="store_true")
    parser.add_argument("--skip-prod", action="store_true")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    now = _utc_now()
    report = build_report(
        docs=args.docs,
        run_prod=not args.skip_prod,
        run_scale=not args.skip_scale,
        now=now,
    )
    report_path = write_report(report, output=args.output, now=now)
    if args.json_output:
        print(json.dumps(report, indent=2))
    else:
        print(format_summary(report, report_path))
    return 0 if report["overall_status"] == "pass" else 1


if __name__ == "__main__":
    sys.exit(main())
