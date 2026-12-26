"""Tests for paginated ticket listing."""

import uuid
from datetime import datetime, timezone

from fastapi.testclient import TestClient

import app.main as main


class FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self.sql = None
        self.params = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, params):
        self.sql = sql
        self.params = params

    def fetchall(self):
        return self.rows


class FakeConn:
    def __init__(self, rows):
        self.rows = rows
        self.closed = False

    def cursor(self):
        return FakeCursor(self.rows)

    def close(self):
        self.closed = True


def _row(ticket_id: str, status: str = "AUTO_APPROVED") -> dict:
    return {
        "id": uuid.UUID(ticket_id),
        "service_name": "quality",
        "status": status,
        "triage_result": {"routing_reason": "low_risk", "severity": "LOW"},
        "created_at": datetime.now(timezone.utc),
    }


def test_ticket_list_returns_next_offset_and_has_more(monkeypatch):
    rows = [
        _row("00000000-0000-0000-0000-000000000001"),
        _row("00000000-0000-0000-0000-000000000002"),
    ]
    conn = FakeConn(rows)
    monkeypatch.setattr(main, "get_conn", lambda: conn)
    main.app.dependency_overrides[main.get_current_role] = lambda: "submitter"
    try:
        client = TestClient(main.app)
        response = client.get("/v1/tickets?limit=2&offset=0")
    finally:
        main.app.dependency_overrides.clear()

    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 2
    assert data["limit"] == 2
    assert data["offset"] == 0
    assert data["next_offset"] == 2
    assert data["has_more"] is True
    assert conn.closed is True


def test_ticket_list_last_page_has_no_next_offset(monkeypatch):
    rows = [_row("00000000-0000-0000-0000-000000000003")]
    conn = FakeConn(rows)
    monkeypatch.setattr(main, "get_conn", lambda: conn)
    main.app.dependency_overrides[main.get_current_role] = lambda: "submitter"
    try:
        client = TestClient(main.app)
        response = client.get("/v1/tickets?limit=2&offset=2")
    finally:
        main.app.dependency_overrides.clear()

    assert response.status_code == 200
    data = response.json()
    assert data["offset"] == 2
    assert data["next_offset"] is None
    assert data["has_more"] is False
