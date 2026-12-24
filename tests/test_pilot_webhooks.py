"""Tests for pilot-lite intake webhook and notification webhook queueing."""

import hashlib
import hmac
import json
import time

from fastapi.testclient import TestClient

import app.main as main
import workers.triage_worker as worker


class FakeRedisList:
    def __init__(self):
        self.lists = {}

    def rpush(self, key, value):
        self.lists.setdefault(key, []).append(value)
        return len(self.lists[key])

    def lpop(self, key):
        values = self.lists.get(key) or []
        if not values:
            return None
        return values.pop(0)


def _sign(secret: str, timestamp: str, body: bytes) -> str:
    return "sha256=" + hmac.new(
        secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()


def test_intake_webhook_rejects_when_disabled(monkeypatch):
    monkeypatch.delenv("INTAKE_WEBHOOK_SECRET", raising=False)
    client = TestClient(main.app)
    response = client.post("/v1/intake/webhook", json={})
    assert response.status_code == 503


def test_intake_webhook_validates_signature_and_creates_ticket(monkeypatch):
    monkeypatch.setenv("INTAKE_WEBHOOK_SECRET", "hook-secret")
    calls = []

    def fake_create(payload, response, idempotency_key, principal, source="api"):
        calls.append((payload, idempotency_key, principal, source))
        return {"ticket_id": "ticket-1", "status": "RECEIVED"}

    monkeypatch.setattr(main, "_create_ticket_impl", fake_create)
    client = TestClient(main.app)
    body = json.dumps(
        {
            "service_name": "quality",
            "description": "Routine calibration scheduling request for a bench instrument.",
            "idempotency_key": "idem-1",
        }
    ).encode()
    timestamp = str(int(time.time()))

    missing = client.post(
        "/v1/intake/webhook", content=body, headers={"X-Webhook-Timestamp": timestamp}
    )
    assert missing.status_code == 401
    bad = client.post(
        "/v1/intake/webhook",
        content=body,
        headers={
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Signature": "sha256=deadbeef",
        },
    )
    assert bad.status_code == 401
    stale = client.post(
        "/v1/intake/webhook",
        content=body,
        headers={
            "X-Webhook-Timestamp": "1",
            "X-Webhook-Signature": _sign("hook-secret", "1", body),
        },
    )
    assert stale.status_code == 401

    ok = client.post(
        "/v1/intake/webhook",
        content=body,
        headers={
            "X-Webhook-Timestamp": timestamp,
            "X-Webhook-Signature": _sign("hook-secret", timestamp, body),
            "X-Webhook-Source": "snow/incident",
        },
    )
    assert ok.status_code == 201
    assert ok.json() == {"ticket_id": "ticket-1", "status": "RECEIVED"}
    payload, idem, principal, source = calls[0]
    assert idem == "idem-1"
    assert principal.actor_id == "webhook:snowincident"
    assert source == "webhook:snowincident"
    assert payload.service_name == "quality"


def test_notification_queue_retries_then_dead_letters(monkeypatch):
    monkeypatch.setenv("NOTIFY_WEBHOOK_URL", "https://notify.example/hook")
    monkeypatch.setenv("NOTIFY_WEBHOOK_SECRET", "notify-secret")
    redis = FakeRedisList()
    assert worker.enqueue_pending_notification(redis, "t1", "quality", "high_severity") is True
    assert len(redis.lists[worker.NOTIFY_QUEUE_KEY]) == 1

    def fail(*_args, **_kwargs):
        raise RuntimeError("down")

    monkeypatch.setattr(worker.httpx, "post", fail)
    for _ in range(worker.NOTIFY_MAX_ATTEMPTS):
        worker.send_pending_notifications(redis)
    assert redis.lists.get(worker.NOTIFY_QUEUE_KEY, []) == []
    dlq = redis.lists[worker.NOTIFY_DLQ_KEY]
    assert len(dlq) == 1
    assert json.loads(dlq[0])["attempts"] == worker.NOTIFY_MAX_ATTEMPTS


def test_notification_sends_hmac_signature(monkeypatch):
    monkeypatch.setenv("NOTIFY_WEBHOOK_URL", "https://notify.example/hook")
    monkeypatch.setenv("NOTIFY_WEBHOOK_SECRET", "notify-secret")
    redis = FakeRedisList()
    worker.enqueue_pending_notification(redis, "t1", "quality", "high_severity")
    seen = {}

    class Resp:
        def raise_for_status(self):
            return None

    def post(url, content, headers, timeout):
        seen.update({"url": url, "content": content, "headers": headers, "timeout": timeout})
        return Resp()

    monkeypatch.setattr(worker.httpx, "post", post)
    assert worker.send_pending_notifications(redis) == 1
    expected = "sha256=" + hmac.new(
        b"notify-secret", seen["content"], hashlib.sha256
    ).hexdigest()
    assert seen["headers"]["X-Notification-Signature"] == expected
    assert json.loads(seen["content"])["ticket_id"] == "t1"
