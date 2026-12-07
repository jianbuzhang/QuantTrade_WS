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


def test_prometheus_exposes_business_metrics() -> None:
    with TestClient(app) as client:
        response = client.get("/metrics")
        assert response.status_code == 200
        text = response.text
        for metric in (
            "qt_build_info",
            "qt_account_equity_usd",
            "qt_account_margin_used_usd",
            "qt_account_sync_ok",
            "qt_risk_used_pct",
            "qt_gross_exposure_usd",
            "qt_market_spread_pips",
            "qt_market_tick_age_seconds",
            "qt_gateway_heartbeat_ms",
            "qt_execution_reject_rate_pct",
            "qt_execution_fill_rate_pct",
            "qt_oms_replay_coverage_pct",
            "qt_audit_chain_ok",
            "qt_reconcile_ok",
            "qt_http_requests_total",
        ):
            assert metric in text, metric
        assert 'symbol="XAUUSD"' in text
        assert "qt_account_equity_usd " in text
