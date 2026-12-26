"""Tests for explicit datastore connection timeouts."""

import app.db as db


def test_db_connection_uses_configured_connect_timeout(monkeypatch):
    captured = {}
    monkeypatch.setenv("DATABASE_URL", "postgresql://example/triage")
    monkeypatch.setenv("DB_CONNECT_TIMEOUT_SECONDS", "2")

    def fake_connect(url, **kwargs):
        captured.update(url=url, kwargs=kwargs)
        return object()

    monkeypatch.setattr(db.psycopg, "connect", fake_connect)
    db.get_conn()

    assert captured["url"] == "postgresql://example/triage"
    assert captured["kwargs"]["connect_timeout"] == 2
