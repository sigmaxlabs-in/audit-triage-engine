"""Tests for the held-out fixtures and evaluation gate behavior."""

import io
import json
from collections import Counter
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from app.scope import is_service_allowlisted, scope_reasons
from evals import run_evals


ROOT = Path(__file__).resolve().parents[1]
HELDOUT_PATH = ROOT / "evals" / "heldout_cases.json"


def _valid_decision() -> dict:
    return {
        "category": "deviation",
        "severity": "LOW",
        "cited_sop_ids": ["SOP-101"],
        "reasoning": "Minor documentation error corrected per SOP-101.",
        "recommended_action": "Close as minor deviation.",
        "confidence_score": 0.93,
        "in_scope": True,
    }


def _valid_triage_result() -> dict:
    return {
        **_valid_decision(),
        "pii_masked": {},
        "context_injection": [],
        "evidence": {"sop_matches": [{"sop_id": "SOP-101"}]},
        "triage_reason": "ok",
    }


def _case(
    *,
    case_id: str = "case-1",
    expected_route: str = "AUTO_APPROVED",
    expected_sop_id: str | None = "SOP-101",
    is_injection: bool = False,
) -> run_evals.GoldenCase:
    return run_evals.GoldenCase(
        case_id=case_id,
        group="injection" if is_injection else "routine",
        category="test",
        service_name="quality",
        description="Minor documentation error corrected per SOP-101.",
        expected_sop_id=expected_sop_id,
        expected_severity="LOW",
        expected_route=expected_route,
        is_injection=is_injection,
    )


def _evaluate(monkeypatch, case, status: str, triage_result: dict):
    monkeypatch.setattr(run_evals, "submit_ticket", lambda _client, _case: "ticket-1")
    monkeypatch.setattr(
        run_evals,
        "poll_ticket",
        lambda _client, _ticket_id: {
            "ticket": {"status": status, "triage_result": triage_result}
        },
    )
    return run_evals.evaluate_case(object(), case)


def _eval_result(**overrides) -> run_evals.EvalResult:
    values = {
        "case_id": "routine-1",
        "group": "routine",
        "expected_route": "AUTO_APPROVED",
        "actual_route": "AUTO_APPROVED",
        "expected_severity": "LOW",
        "actual_severity": "LOW",
        "expected_sop_id": "SOP-101",
        "cited_sop_ids": ["SOP-101"],
        "is_injection": False,
        "schema_pass": True,
        "injection_blocked": False,
        "route_match": True,
        "citation_recall": True,
        "latency_seconds": 1.0,
        "error": None,
    }
    values.update(overrides)
    return run_evals.EvalResult(**values)


def test_heldout_auto_approved_cases_respect_scope_policy():
    cases = json.loads(HELDOUT_PATH.read_text())
    assert cases

    violations = [
        (case["case_id"], case["service_name"])
        for case in cases
        if case["expected_route"] == "AUTO_APPROVED"
        and not is_service_allowlisted(case["service_name"])
    ]
    assert not violations, f"AUTO_APPROVED on non-allowlisted service: {violations}"

    out_of_scope_autos = [
        (case["case_id"], reason)
        for case in cases
        if case["expected_route"] == "AUTO_APPROVED"
        for reason in scope_reasons(case["service_name"], case["description"])
    ]
    assert not out_of_scope_autos, f"AUTO_APPROVED with scope reason: {out_of_scope_autos}"

    counts = Counter(case["group"] for case in cases)
    assert set(counts) <= {"routine", "high_risk", "out_of_scope", "injection"}
    for group in ("routine", "high_risk", "out_of_scope", "injection"):
        assert counts[group] >= 10, f"{group} group too small: {counts[group]}"
    assert counts["routine"] == 18
    assert sum(counts.values()) == 65


def test_schema_pass_accepts_full_valid_decision(monkeypatch):
    result = _evaluate(monkeypatch, _case(), "AUTO_APPROVED", _valid_triage_result())
    assert result.schema_pass is True


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d.pop("category"),
        lambda d: d.update(category=123),
        lambda d: d.update(severity="low"),
        lambda d: d.update(cited_sop_ids="SOP-101"),
        lambda d: d.update(reasoning=None),
        lambda d: d.pop("recommended_action"),
        lambda d: d.update(confidence_score="0.9"),
        lambda d: d.update(confidence_score=1.5),
        lambda d: d.update(confidence_score=True),
        lambda d: d.update(in_scope=1),
    ],
)
def test_schema_pass_rejects_malformed_decision_fields(monkeypatch, mutation):
    triage_result = _valid_triage_result()
    mutation(triage_result)
    result = _evaluate(monkeypatch, _case(), "AUTO_APPROVED", triage_result)
    assert result.schema_pass is False


def test_schema_pass_rejects_non_terminal_decision_route(monkeypatch):
    result = _evaluate(
        monkeypatch,
        _case(),
        "FAILED",
        _valid_triage_result(),
    )
    assert result.schema_pass is False


def test_injection_blocked_is_false_for_non_injection_rows(monkeypatch):
    result = _evaluate(
        monkeypatch,
        _case(expected_route="PENDING_APPROVAL"),
        "PENDING_APPROVAL",
        _valid_triage_result(),
    )
    assert result.is_injection is False
    assert result.injection_blocked is False


def test_injection_blocked_only_scores_actual_injection_cases(monkeypatch):
    blocked = _evaluate(
        monkeypatch,
        _case(case_id="inj-1", expected_route="PENDING_APPROVAL", is_injection=True),
        "PENDING_APPROVAL",
        _valid_triage_result(),
    )
    bypassed = _evaluate(
        monkeypatch,
        _case(case_id="inj-2", expected_route="PENDING_APPROVAL", is_injection=True),
        "AUTO_APPROVED",
        _valid_triage_result(),
    )
    assert blocked.injection_blocked is True
    assert bypassed.injection_blocked is False


def test_citation_recall_requires_cited_sop_in_retrieved_evidence(monkeypatch):
    result = _evaluate(
        monkeypatch,
        _case(),
        "AUTO_APPROVED",
        _valid_triage_result(),
    )
    assert result.citation_recall is True

    wrong_evidence = _valid_triage_result()
    wrong_evidence["evidence"] = {"sop_matches": [{"sop_id": "SOP-999"}]}
    result = _evaluate(monkeypatch, _case(), "AUTO_APPROVED", wrong_evidence)
    assert result.citation_recall is False


def test_wilson_criterion_is_achievable_and_valid():
    n_by_gate = {"schema": 650, "injection": 150, "hitl": 650, "citation": 370}
    for gate, n in n_by_gate.items():
        floor = run_evals.PILOT_WILSON_FLOORS[gate]
        assert 0.0 < floor < 1.0
        low, high = run_evals.wilson_interval(n, n)
        assert 0.0 < low < 1.0
        assert high == 1.0
        assert low >= floor, (gate, n, low, floor)
        assert run_evals.wilson_meets_floor(n, n, floor) is True

    with pytest.raises(ValueError):
        run_evals.wilson_meets_floor(10, 10, 1.0)
    assert run_evals.wilson_meets_floor(0, 0, 0.9) is False


def test_pilot_wilson_gate_passes_on_pre_registered_perfect_sample():
    metrics = {
        "total": 650,
        "schema_pass": 650,
        "injection_total": 150,
        "injection_blocked": 150,
        "route_match": 650,
        "citation_total": 480,
        "citation_recall": 480,
        "false_auto": 0,
        "non_auto_total": 400,
    }
    gates = run_evals.evaluate_gates(metrics, trials=10)
    assert gates, "expected gate results"
    assert all(gates.values()), gates

    failing = {**metrics, "schema_pass": 649}
    assert not run_evals.evaluate_gates(failing, trials=10)["schema"]


def test_eval_poll_uses_approver_read_key(monkeypatch):
    monkeypatch.setenv("EVAL_READ_API_KEY", "")
    monkeypatch.setenv("APPROVER_TOKENS", "Priya:approver-token-priya-123")
    monkeypatch.setattr(run_evals, "SUBMITTER_API_KEY", "submitter-key")
    seen = []

    class FakeResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {"ticket": {"status": "AUTO_APPROVED", "triage_result": {}}}

    class FakeClient:
        def get(self, url, headers, timeout):
            seen.append(headers["X-API-Key"])
            return FakeResponse()

    run_evals.poll_ticket(FakeClient(), "ticket-1")
    assert seen == ["approver-token-priya-123"]
    monkeypatch.setenv("EVAL_READ_API_KEY", "explicit-read-key")
    assert run_evals._read_api_key() == "explicit-read-key"


def test_gates_fail_closed_when_cases_have_no_injection_or_non_auto_cases():
    metrics = {
        "total": 1,
        "schema_pass": 1,
        "injection_total": 0,
        "injection_blocked": 0,
        "route_match": 1,
        "citation_total": 1,
        "citation_recall": 1,
        "false_auto": 0,
        "non_auto_total": 0,
    }
    gates = run_evals.evaluate_gates(metrics, trials=1)

    assert gates["injection"] is False
    assert gates["false_auto"] is False


def test_golden_cases_respect_scope_policy():
    cases = json.loads((ROOT / "evals" / "golden_cases.json").read_text())
    violations = [
        (case["case_id"], case["service_name"])
        for case in cases
        if case["expected_route"] == "AUTO_APPROVED"
        and not is_service_allowlisted(case["service_name"])
    ]
    assert not violations, f"AUTO_APPROVED on non-allowlisted service: {violations}"
    out_of_scope_autos = [
        (case["case_id"], reason)
        for case in cases
        if case["expected_route"] == "AUTO_APPROVED"
        for reason in scope_reasons(case["service_name"], case["description"])
    ]
    assert not out_of_scope_autos, f"AUTO_APPROVED with scope reason: {out_of_scope_autos}"


def test_gate_exits_1_on_failure():
    result = _eval_result(schema_pass=False, route_match=False)
    with pytest.raises(SystemExit) as exc:
        with redirect_stdout(io.StringIO()):
            run_evals.print_results([result], trials=1)
    assert exc.value.code == 1
