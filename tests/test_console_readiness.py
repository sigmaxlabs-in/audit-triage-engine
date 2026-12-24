"""Tests for the read-only Readiness console tab and readiness report loading."""

import json
import os
import re
from pathlib import Path

from app import main


ROOT = Path(__file__).resolve().parents[1]


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_text(json.dumps(data), encoding="utf-8")


def test_load_latest_readiness_report_picks_newest_timestamped(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    evals = tmp_path / "evals"
    older = evals / "readiness_report_20261220T100000Z.json"
    newer = evals / "readiness_report_20261221T100000Z.json"
    _write(older, {"overall_status": "FAIL", "generated_at": "2026-12-20T10:00:00Z"})
    _write(newer, {"overall_status": "PASS", "generated_at": "2026-12-21T10:00:00Z"})
    os.utime(older, (1000, 1000))
    os.utime(newer, (2000, 2000))

    assert main._load_latest_readiness_report() == {
        "overall_status": "PASS",
        "generated_at": "2026-12-21T10:00:00Z",
    }


def test_load_latest_readiness_report_prefers_newer_timestamp_name(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    evals = tmp_path / "evals"
    older = evals / "readiness_report_20261220T100000Z.json"
    newer = evals / "readiness_report_20261221T100000Z.json"
    _write(older, {"overall_status": "PASS", "source": "older"})
    _write(newer, {"overall_status": "PASS", "source": "newer"})
    os.utime(older, (2000, 2000))
    os.utime(newer, (1000, 1000))

    assert main._load_latest_readiness_report()["source"] == "newer"


def test_load_latest_readiness_report_falls_back_to_unversioned_file(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    _write(tmp_path / "evals" / "readiness_report.json", {"overall_status": "PASS"})

    assert main._load_latest_readiness_report() == {"overall_status": "PASS"}


def test_load_latest_readiness_report_prefers_timestamped_over_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    evals = tmp_path / "evals"
    timestamped = evals / "readiness_report_20261220T100000Z.json"
    fallback = evals / "readiness_report.json"
    _write(timestamped, {"overall_status": "PASS", "source": "timestamped"})
    _write(fallback, {"overall_status": "FAIL", "source": "fallback"})
    os.utime(timestamped, (1000, 1000))
    os.utime(fallback, (2000, 2000))

    report = main._load_latest_readiness_report()
    assert report is not None
    assert report["source"] == "timestamped"


def test_load_latest_readiness_report_missing_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)

    assert main._load_latest_readiness_report() is None


def test_load_latest_readiness_report_malformed_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    _write(tmp_path / "evals" / "readiness_report_20261221T100000Z.json", "{not valid json")

    assert main._load_latest_readiness_report() is None


def test_load_latest_readiness_report_non_object_returns_none(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    _write(tmp_path / "evals" / "readiness_report.json", ["not", "an", "object"])

    assert main._load_latest_readiness_report() is None


def test_console_injects_readiness_report_and_keeps_existing_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    evals = tmp_path / "evals"
    _write(evals / "golden_cases.json", [])
    _write(
        evals / "run_report_1.md",
        "- Schema pass: 20/20 (100.0%)\n- HITL routing accuracy: 20/20 (100.0%)\n",
    )
    _write(
        evals / "readiness_report_20261221T100000Z.json",
        {"overall_status": "PASS", "generated_at": "2026-12-21T10:00:00Z", "git_sha": "abc123"},
    )

    response = main.console_page()
    body = response.body.decode("utf-8")

    assert response.status_code == 200
    assert '"golden_cases"' in body
    assert '"latest_report"' in body
    assert '"run_report_1.md"' in body
    assert '"readiness_report": {' in body
    assert '"overall_status": "PASS"' in body
    assert '"git_sha": "abc123"' in body


def test_console_renders_when_readiness_report_missing_or_malformed(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    evals = tmp_path / "evals"
    _write(evals / "golden_cases.json", [])

    missing_body = main.console_page().body.decode("utf-8")
    assert '"readiness_report": null' in missing_body

    _write(evals / "readiness_report.json", "{broken")
    malformed_response = main.console_page()
    malformed_body = malformed_response.body.decode("utf-8")
    assert malformed_response.status_code == 200
    assert '"readiness_report": null' in malformed_body


def test_load_latest_eval_report_picks_highest_report_number(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "PROJECT_ROOT", tmp_path)
    evals = tmp_path / "evals"
    older = evals / "run_report_2.md"
    newer = evals / "run_report_10.md"
    _write(older, "- Schema pass: 19/20\n")
    _write(newer, "- Schema pass: 20/20\n")
    os.utime(older, (2000, 2000))
    os.utime(newer, (1000, 1000))

    report = main._load_latest_eval_report()

    assert report["name"] == "run_report_10.md"
    assert report["summary"] == ["Schema pass: 20/20"]


def _read_html():
    return (ROOT / "app" / "console.html").read_text(encoding="utf-8")


def test_start_here_is_first_and_default_tab():
    html = _read_html()
    tab_ids = re.findall(r'<button role="tab" id="tab-([^"]+)"', html)
    assert tab_ids == ["start", "inspector", "proof", "api"]

    start_btn = re.search(r'<button role="tab" id="tab-start"[^>]*>', html)
    assert start_btn, "Start here tab button missing"
    assert 'aria-selected="true"' in start_btn.group(0)
    assert 'tabindex="-1"' not in start_btn.group(0)
    assert 'id="tab-start"' in html and ">Start here</button>" in html

    inspector_btn = re.search(r'<button role="tab" id="tab-inspector"[^>]*>', html)
    assert inspector_btn and 'aria-selected="false"' in inspector_btn.group(0)

    start_panel = re.search(r'<section id="panel-start"[^>]*>', html)
    assert start_panel and " hidden" not in start_panel.group(0)
    inspector_panel = re.search(r'<section id="panel-inspector"[^>]*>', html)
    assert inspector_panel and " hidden" in inspector_panel.group(0)
    proof_panel = re.search(r'<section id="panel-proof"[^>]*>', html)
    assert proof_panel and " hidden" in proof_panel.group(0)


def test_start_here_explains_the_guided_reviewer_flow():
    html = _read_html()
    for needle in (
        "Run a ticket. See the route. Check the proof.",
        "Add your local API keys",
        "Run a sample ticket",
        "See what happened and why it matters",
        "data-action=\"run-sample\"",
        "data-action=\"open-review\"",
        "Run this sample",
        "AUTO_APPROVED",
        "PENDING_APPROVAL",
        "What it proves:",
        "onboard-keys-btn",
        "key-status-submitter",
        "key-status-approver",
    ):
        assert needle in html, f"guided start flow missing: {needle}"


def test_proof_tab_contains_required_readiness_cards_command_and_empty_state():
    html = _read_html()
    for needle in (
        "Readiness",
        "Prod-profile smoke",
        "Scale benchmark",
        "Existing gates",
        "latest_report",
        "overall_status",
        "generated_at",
        "git_sha",
        "docs_count",
        "ingest_seconds",
        "query_p50_ms",
        "query_p95_ms",
        "recall_at_3",
        "recall_at_10",
        "unrelated_zero_result",
        "thresholds",
        "details",
        "docker compose exec -T -e GIT_SHA=$(git rev-parse --short HEAD) api python scripts/readiness_check.py --docs 1000",
        "No readiness report yet. Run: docker compose exec -T api python scripts/readiness_check.py",
    ):
        assert needle in html, f"readiness UI missing: {needle}"

    panel_match = re.search(
        r'<section id="panel-proof".*?</section>',
        html,
        re.DOTALL,
    )
    assert panel_match, "proof panel missing"
    assert "<button" not in panel_match.group(0), "readiness proof panel must stay read-only (no run button)"


def test_readiness_render_escapes_and_has_no_external_assets():
    html = _read_html()
    assert "function esc(" in html
    assert "<script src" not in html
    assert "https://" not in html
    assert "@import" not in html
    assert 'rel="stylesheet"' not in html
    render_match = re.search(
        r"/\* Readiness \*/.*?(?=\n  /\* Cases \*/)",
        html,
        re.DOTALL,
    )
    assert render_match, "readiness render functions missing"
    render_body = render_match.group(0)
    for escaped in (
        "esc(overall)",
        "esc(report.generated_at",
        "esc(report.git_sha",
        "esc(name)",
        "esc(detail)",
    ):
        assert escaped in render_body, f"readiness render missing escaping: {escaped}"
    assert "readiness_report" in render_body
    assert "No readiness report yet. Run: docker compose exec -T api python scripts/readiness_check.py" in render_body
