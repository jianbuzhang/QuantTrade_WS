from __future__ import annotations

import json

from fastapi.testclient import TestClient

from server import logs as structured_logs
from server.logs import log_event, logs_schema, query_logs
from server.main import app


def test_structured_log_redacts_secrets(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(structured_logs, "LOG_DIR", tmp_path)
    record = log_event(
        "info",
        "auth_test",
        "login ok",
        password="demo1234",
        token="super-secret-token",
        nested={"authorization": "Bearer abc.def", "ok": True},
    )
    assert record["password"] == "***redacted***"
    assert record["token"] == "***redacted***"
    assert record["nested"]["authorization"] == "***redacted***"

    day = str(record["ts"])[:10]
    path = tmp_path / f"app-{day}.jsonl"
    text = path.read_text(encoding="utf-8")
    assert "demo1234" not in text
    assert "super-secret-token" not in text
    assert "Bearer abc.def" not in text
    row = json.loads(text.strip().splitlines()[-1])
    assert row["event"] == "auth_test"
    assert row["service"] == "qt-bff"


def test_log_query_filters_and_schema(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(structured_logs, "LOG_DIR", tmp_path)
    log_event("info", "order_test", "order accepted", order_id="ORD-1")
    log_event("warn", "order_test", "order rejected", order_id="ORD-2")
    log_event("info", "account_sync", "sync ok")

    found = query_logs(limit=10, q="ORD-2")
    assert found["total"] == 1
    assert found["items"][0]["level"] == "warn"
    warned = query_logs(limit=10, level="warn")
    assert all(item["level"] == "warn" for item in warned["items"])
    schema = logs_schema()
    assert schema["format"] == "jsonl"
    assert "request_id" in schema["fields"]
    assert schema["loki"]["labels"] == ["service", "env", "level", "event"]


def test_logs_api_and_download(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(structured_logs, "LOG_DIR", tmp_path)
    with TestClient(app) as client:
        health = client.get("/api/v1/health")
        assert health.status_code == 200
        response = client.get("/api/v1/logs", params={"event": "http_request", "limit": 20})
        assert response.status_code == 200
        body = response.json()
        assert body["total"] >= 1
        assert any(item["event"] == "http_request" for item in body["items"])

        schema = client.get("/api/v1/logs/schema")
        assert schema.status_code == 200
        assert schema.json()["fields"]["event"]

        day = str(body["items"][0]["ts"])[:10]
        download = client.get("/api/v1/logs/download", params={"date": day})
        assert download.status_code == 200
        assert "http_request" in download.text
