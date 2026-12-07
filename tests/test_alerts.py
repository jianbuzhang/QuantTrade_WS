from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from server.main import app
from server.state import TradingState


def _seconds_since(ts: str) -> float:
    return (datetime.now(UTC) - datetime.fromisoformat(ts)).total_seconds()


def test_seed_alerts_have_delivery_receipts(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "alerts.sqlite3"))
    assert st.alerts
    for alert in st.alerts:
        assert alert["delivery"]["delivered"] >= 1
        assert _seconds_since(alert["ts"]) < 60

    summary = st.alert_dispatch_summary()
    assert summary["total"] >= 3
    assert summary["config"]["routes"]["P0"] == ["console", "webhook"]
    assert summary["config"]["channels"]["console"]["configured"] is True


def test_test_alert_is_delivered_and_acknowledged(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "alerts_test.sqlite3"))
    result = st.create_test_alert("P1", "通道测试")
    alert = result["alert"]
    assert alert["level"] == "P1"
    assert alert["delivery"]["ok"] is True
    assert alert["delivery"]["delivered"] >= 1
    assert result["deliveries"]
    assert _seconds_since(result["deliveries"][0]["ts"]) < 60
    assert st.audit_query(limit=10, action="ALERT_TEST")["total"] >= 1

    acked = st.acknowledge_alert(alert["id"])
    assert acked["alert"]["acknowledged"] is True
    assert acked["alert"]["acknowledged_by"]


def test_unacknowledged_alert_escalates(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "alerts_escalate.sqlite3"))
    alert = st.create_test_alert("P1", "升级测试")["alert"]
    stored = next(item for item in st.alerts if item["id"] == alert["id"])
    stored["ts"] = (datetime.now(UTC) - timedelta(minutes=20)).isoformat(timespec="seconds")

    result = st.evaluate_alert_escalations()
    assert result["escalated"] == 1
    assert result["items"][0]["alert_id"] == alert["id"]
    assert stored["escalated"] is True
    assert stored["delivery"]["ok"] is True
    assert any(
        item.get("reason") == "escalation" and item.get("alert_id") == alert["id"]
        for item in st.alert_deliveries
    )
    assert st.audit_query(limit=10, action="ALERT_ESCALATED")["total"] >= 1


def test_alert_dispatch_api_and_permissions() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/alerts/dispatch")
        assert response.status_code == 200
        body = response.json()
        assert {"config", "recent", "total"} <= set(body)
        assert client.post("/api/v1/alerts/test?level=P1").status_code == 401
