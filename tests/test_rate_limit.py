"""Tests for the Redis-backed API rate limit."""

from fastapi.testclient import TestClient

import app.main as main


class FakeRateRedis:
    def __init__(self):
        self.counts = {}
        self.expiries = {}

    def incr(self, key):
        self.counts[key] = self.counts.get(key, 0) + 1
        return self.counts[key]

    def expire(self, key, seconds):
        self.expiries[key] = seconds
        return True

    def delete(self, *keys):
        for key in keys:
            self.counts.pop(key, None)
        return len(keys)


def test_rate_limit_returns_429_after_limit(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "1")
    fake = FakeRateRedis()
    monkeypatch.setattr(main, "redis_client", fake)
    client = TestClient(main.app)

    first = client.get("/console")
    second = client.get("/console")

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.headers["Retry-After"] == "60"
    assert any(value == 60 for value in fake.expiries.values())


def test_rate_limit_disabled_by_default(monkeypatch):
    monkeypatch.delenv("RATE_LIMIT_PER_MINUTE", raising=False)
    fake = FakeRateRedis()
    monkeypatch.setattr(main, "redis_client", fake)
    client = TestClient(main.app)

    assert client.get("/console").status_code == 200
    assert client.get("/console").status_code == 200
    assert fake.counts == {}
