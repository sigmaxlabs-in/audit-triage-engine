"""Tests for the canonical readiness CLI."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scripts import readiness_check as readiness


FIXED_NOW = datetime(2026, 12, 22, 12, 34, 56, tzinfo=timezone.utc)
METRICS = {
    "ingest_seconds": 1.2,
    "query_p50_ms": 12.0,
    "query_p95_ms": 25.0,
    "recall_at_3": 0.95,
    "recall_at_10": 1.0,
    "unrelated_zero_result": True,
}


def pass_prod():
    return {
        "status": "pass",
        "checks": [
            {"name": "prod_startup_guard", "status": "pass", "detail": "ok"},
        ],
        "details": "All prod-profile smoke checks passed.",
    }


def pass_scale(docs=10):
    return {
        "status": "pass",
        "docs": docs,
        "metrics": dict(METRICS),
        "thresholds": dict(readiness.SCALE_THRESHOLDS),
        "details": "scale ok",
    }


def test_git_sha_uses_environment_override(monkeypatch):
    monkeypatch.setenv("GIT_SHA", "abc1234")

    assert readiness._git_sha() == "abc1234"


def test_build_report_schema_and_pass_when_all_sections_pass(monkeypatch):
    monkeypatch.setattr(readiness, "run_prod_profile_smoke", pass_prod)
    monkeypatch.setattr(readiness, "run_scale_section", lambda docs: pass_scale(docs))

    report = readiness.build_report(docs=25, now=FIXED_NOW)

    assert report["generated_at"] == "2026-12-22T12:34:56Z"
    assert isinstance(report["git_sha"], str) and report["git_sha"]
    assert report["overall_status"] == "pass"
    assert set(report["sections"]) >= {"prod_profile", "scale"}
    assert report["sections"]["prod_profile"]["status"] == "pass"
    assert report["sections"]["prod_profile"]["checks"] == pass_prod()["checks"]
    scale = report["sections"]["scale"]
    assert scale["status"] == "pass"
    assert scale["docs"] == 25
    assert set(scale["metrics"]) == set(METRICS)
    assert scale["thresholds"] == readiness.SCALE_THRESHOLDS
    assert isinstance(scale["details"], str)


@pytest.mark.parametrize("prod_status,scale_status", [("fail", "pass"), ("pass", "fail")])
def test_overall_fails_if_any_executed_section_fails(monkeypatch, prod_status, scale_status):
    monkeypatch.setattr(
        readiness,
        "run_prod_profile_smoke",
        lambda: {**pass_prod(), "status": prod_status},
    )
    monkeypatch.setattr(
        readiness,
        "run_scale_section",
        lambda docs: {**pass_scale(docs), "status": scale_status},
    )

    report = readiness.build_report(docs=10, now=FIXED_NOW)

    assert report["overall_status"] == "fail"


def test_scale_section_reports_metrics_and_passes(monkeypatch):
    monkeypatch.setattr(readiness, "run_scale_benchmark", lambda docs: dict(METRICS))

    section = readiness.run_scale_section(docs=100)

    assert section["status"] == "pass"
    assert section["docs"] == 100
    assert section["metrics"] == METRICS
    assert section["thresholds"] == readiness.SCALE_THRESHOLDS
    assert "pass" in section["details"].lower()


@pytest.mark.parametrize(
    "mutation",
    [
        lambda m: m.update(recall_at_3=0.89),
        lambda m: m.update(recall_at_10=0.94),
        lambda m: m.update(unrelated_zero_result=False),
        lambda m: m.update(ingest_seconds=999.0),
    ],
)
def test_scale_section_fails_when_thresholds_missed(monkeypatch, mutation):
    metrics = dict(METRICS)
    mutation(metrics)
    monkeypatch.setattr(readiness, "run_scale_benchmark", lambda docs: metrics)

    section = readiness.run_scale_section(docs=100)

    assert section["status"] == "fail"
    assert section["metrics"] == metrics
    assert section["details"]


def test_scale_section_handles_missing_module_and_benchmark_exception(monkeypatch):
    def missing(*_args, **_kwargs):
        raise ModuleNotFoundError("No module named 'scripts.scale_benchmark'")

    monkeypatch.setattr(readiness, "run_scale_benchmark", missing)
    section = readiness.run_scale_section(docs=10)
    assert section["status"] == "fail"
    assert "scale_benchmark" in section["details"] or "ModuleNotFoundError" in section["details"]
    assert set(section["metrics"]) == set(METRICS)

    def boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(readiness, "run_scale_benchmark", boom)
    section = readiness.run_scale_section(docs=10)
    assert section["status"] == "fail"
    assert "RuntimeError" in section["details"]
    assert "boom" in section["details"]


def test_parse_args_defaults_and_flags():
    defaults = readiness.parse_args([])
    assert defaults.docs == 1000
    assert defaults.output is None
    assert defaults.json_output is False
    assert defaults.skip_scale is False
    assert defaults.skip_prod is False

    parsed = readiness.parse_args(
        ["--docs", "100", "--output", "/tmp/r.json", "--json", "--skip-scale", "--skip-prod"]
    )
    assert parsed.docs == 100
    assert parsed.output == Path("/tmp/r.json")
    assert parsed.json_output is True
    assert parsed.skip_scale is True
    assert parsed.skip_prod is True


def test_main_exit_codes_json_and_report_file(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(readiness, "run_prod_profile_smoke", pass_prod)
    monkeypatch.setattr(readiness, "run_scale_section", lambda docs: pass_scale(docs))
    output = tmp_path / "report.json"

    code = readiness.main(["--docs", "12", "--output", str(output), "--json"])

    assert code == 0
    stdout_report = json.loads(capsys.readouterr().out)
    assert stdout_report["overall_status"] == "pass"
    assert stdout_report["sections"]["scale"]["docs"] == 12
    assert json.loads(output.read_text())["overall_status"] == "pass"

    monkeypatch.setattr(
        readiness, "run_prod_profile_smoke", lambda: {**pass_prod(), "status": "fail"}
    )
    fail_output = tmp_path / "fail.json"
    code = readiness.main(["--docs", "12", "--output", str(fail_output)])
    captured = capsys.readouterr().out
    assert code == 1
    assert "FAIL" in captured
    assert "prod_profile" in captured
    assert str(fail_output) in captured
    assert "git" in captured.lower()
    assert "2026-" in captured or "T" in captured
    assert json.loads(fail_output.read_text())["overall_status"] == "fail"


def test_main_skip_flags_do_not_run_skipped_sections(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(readiness, "run_prod_profile_smoke", pass_prod)

    def should_not_run(_docs):
        raise AssertionError("scale section should have been skipped")

    monkeypatch.setattr(readiness, "run_scale_section", should_not_run)
    output = tmp_path / "skip.json"

    code = readiness.main(["--skip-scale", "--output", str(output), "--json"])

    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["overall_status"] == "pass"
    assert report["sections"]["prod_profile"]["status"] == "pass"
    assert report["sections"]["scale"]["status"] == "skipped"
    assert report["sections"]["scale"]["details"].lower().startswith("skipped")

    monkeypatch.setattr(readiness, "run_scale_section", lambda docs: pass_scale(docs))
    output2 = tmp_path / "skip-prod.json"
    code = readiness.main(["--skip-prod", "--output", str(output2), "--json"])
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["overall_status"] == "pass"
    assert report["sections"]["prod_profile"]["status"] == "skipped"
    assert report["sections"]["prod_profile"]["details"].lower().startswith("skipped")
    assert report["sections"]["scale"]["status"] == "pass"


def test_skipping_both_sections_reports_fail():
    report = readiness.build_report(docs=10, run_prod=False, run_scale=False, now=FIXED_NOW)

    assert report["overall_status"] == "fail"
    assert report["sections"]["prod_profile"]["status"] == "skipped"
    assert report["sections"]["scale"]["status"] == "skipped"


def test_benchmark_threshold_keys_map_to_canonical_report_keys(monkeypatch):
    result = {
        "status": "pass",
        "details": "ok",
        "metrics": dict(METRICS),
        "thresholds": {
            "min_recall_3": 0.94,
            "min_recall_10": 0.96,
            "max_p95_ms": 250.0,
            "max_ingest_seconds": 60.0,
            "require_unrelated_zero_result": True,
        },
    }
    monkeypatch.setattr(readiness, "run_scale_benchmark", lambda docs: result)

    section = readiness.run_scale_section(docs=100)

    assert section["status"] == "pass"
    assert section["thresholds"] == {
        "max_ingest_seconds": 60.0,
        "max_query_p50_ms": 500.0,
        "max_query_p95_ms": 250.0,
        "min_recall_at_3": 0.94,
        "min_recall_at_10": 0.96,
        "require_unrelated_zero_result": True,
    }
    for stale in ("min_recall_3", "min_recall_10", "max_p95_ms"):
        assert stale not in section["thresholds"]


def test_write_report_uses_timestamp_and_never_overwrites(monkeypatch, tmp_path):
    monkeypatch.setattr(readiness, "ROOT", tmp_path)
    report = {"overall_status": "pass", "marker": "first"}

    first = readiness.write_report(report, now=FIXED_NOW)
    second = readiness.write_report({**report, "marker": "second"}, now=FIXED_NOW)

    assert first == tmp_path / "evals" / "readiness_report_20261222T123456Z.json"
    assert second != first
    assert second.exists()
    assert json.loads(first.read_text())["marker"] == "first"
    assert json.loads(second.read_text())["marker"] == "second"
    assert first.parent == second.parent == tmp_path / "evals"


def test_write_report_creates_parent_for_explicit_output(tmp_path):
    output = tmp_path / "nested" / "report.json"
    path = readiness.write_report({"overall_status": "pass"}, output=output, now=FIXED_NOW)
    assert path == output
    assert json.loads(path.read_text()) == {"overall_status": "pass"}


def test_deployment_checks_detect_bad_configuration(monkeypatch, tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM python:3.12\nUSER root\nCMD uvicorn --reload\n")
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n"
        "  db:\n"
        "    image: postgres:latest\n"
        "    environment:\n"
        "      POSTGRES_PASSWORD: postgres\n"
    )
    (tmp_path / "alertmanager.yml").write_text("receivers:\n  - name: changeme\n")
    monkeypatch.setattr(readiness, "ROOT", tmp_path)

    checks = readiness._deployment_checks()

    by_name = {check["name"]: check for check in checks}
    assert by_name["dockerfile_hardened"]["status"] == "fail"
    assert "USER" in by_name["dockerfile_hardened"]["detail"] or "reload" in by_name["dockerfile_hardened"]["detail"]
    assert by_name["compose_hardened"]["status"] == "fail"
    assert by_name["alertmanager_hardened"]["status"] == "fail"


def test_prod_profile_smoke_passes_on_repo():
    section = readiness.run_prod_profile_smoke()

    assert section["status"] == "pass", section["details"]
    names = {check["name"] for check in section["checks"]}
    assert {
        "prod_startup_guard",
        "prod_static_approver_rejected",
        "dev_test_static_approver_allowed",
        "prod_approver_mfa_enforced",
        "revocation_fails_closed",
        "dockerfile_hardened",
        "compose_hardened",
        "alertmanager_hardened",
    } <= names
    for check in section["checks"]:
        assert check["status"] == "pass"
        assert check["detail"]


def test_prod_profile_smoke_fails_closed_when_a_check_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(readiness, "_deployment_checks", lambda: [
        {"name": "dockerfile_hardened", "status": "fail", "detail": "bad USER"}
    ])
    monkeypatch.setattr(readiness, "_auth_checks", lambda: [])

    section = readiness.run_prod_profile_smoke()

    assert section["status"] == "fail"
    assert "dockerfile_hardened" in section["details"]
