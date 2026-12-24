"""Tests for the optional /console Basic auth sandbox gate."""

import base64

from fastapi.testclient import TestClient

import app.main as main


def _basic(user_pass: str) -> str:
    return "Basic " + base64.b64encode(user_pass.encode()).decode()


def test_console_gate_disabled_by_default(monkeypatch):
    monkeypatch.delenv("CONSOLE_BASIC_AUTH", raising=False)
    client = TestClient(main.app)
    response = client.get("/console")
    assert response.status_code == 200
    assert "Triage console" in response.text


def test_console_gate_requires_matching_basic_auth(monkeypatch):
    monkeypatch.setenv("CONSOLE_BASIC_AUTH", "tester:change-me")
    client = TestClient(main.app)

    denied = client.get("/console")
    assert denied.status_code == 401
    assert "Basic" in denied.headers.get("www-authenticate", "")

    wrong = client.get("/console", headers={"Authorization": _basic("tester:wrong")})
    assert wrong.status_code == 401

    allowed = client.get(
        "/console", headers={"Authorization": _basic("tester:change-me")}
    )
    assert allowed.status_code == 200
