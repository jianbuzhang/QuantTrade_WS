from __future__ import annotations

from fastapi.testclient import TestClient

from server.main import app


def test_metrics_endpoint_exposes_http_counters() -> None:
    with TestClient(app) as client:
        assert client.get("/api/v1/health").status_code == 200
        response = client.get("/metrics")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/plain")
        body = response.text
        assert "qt_http_requests_total" in body
        assert "qt_http_request_seconds" in body
        assert "qt_realtime_seq" in body
        assert 'route="/api/v1/health"' in body
