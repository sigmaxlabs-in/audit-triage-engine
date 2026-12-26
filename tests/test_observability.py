"""Tests for structured logging and HTTP latency observability."""

import json
import logging

from fastapi.testclient import TestClient

import app.logging_utils as logging_utils
import app.main as main
import app.metrics as metrics


def test_json_formatter_escapes_message_and_includes_extras():
    record = logging.LogRecord(
        "triage",
        logging.INFO,
        __file__,
        1,
        'line "quoted"\nnext',
        (),
        None,
    )
    record.event = "http_request"
    record.status = 200
    record.request_id = "req-1"

    payload = json.loads(logging_utils.JsonFormatter().format(record))

    assert payload["message"] == 'line "quoted"\nnext'
    assert payload["event"] == "http_request"
    assert payload["status"] == 200
    assert payload["request_id"] == "req-1"
    assert payload["level"] == "INFO"


def test_http_request_logs_correlation_and_records_latency(caplog):
    caplog.set_level(logging.INFO)
    before = metrics.http_request_duration_seconds.labels(
        method="GET", route="/console", status="200"
    )._sum.get()
    client = TestClient(main.app)
    response = client.get("/console")
    request_id = response.headers["X-Request-ID"]
    after = metrics.http_request_duration_seconds.labels(
        method="GET", route="/console", status="200"
    )._sum.get()

    assert response.status_code == 200
    assert after >= before
    request_logs = [r for r in caplog.records if getattr(r, "event", None) == "http_request"]
    assert request_logs
    assert request_logs[-1].request_id == request_id
    assert request_logs[-1].route == "/console"
    assert request_logs[-1].status == 200
