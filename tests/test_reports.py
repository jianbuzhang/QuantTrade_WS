from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from server.main import app
from server.state import TradingState


def order(st: TradingState) -> dict:
    quote = st.quotes["XAUUSD"]
    return {
        "symbol": "XAUUSD",
        "side": "buy",
        "qty": 0.1,
        "type": "market",
        "sl": round(quote["ask"] - 5, 2),
        "tp": round(quote["ask"] + 10, 2),
        "client_order_id": "REPORT-1",
    }


def test_daily_report_and_send(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "report.sqlite3"))
    placed = st.place(order(st))
    st.close_position(placed["position"]["id"], "report test")
    today = datetime.now(UTC).date().isoformat()
    report = st.daily_report(today)
    assert report["date"] == today
    assert report["ok"] is True
    assert report["trading"]["orders_created"] >= 1
    assert report["trading"]["fills"] >= 2
    assert report["trading"]["positions_closed"] >= 1
    assert report["costs"]["commission"] >= 0
    assert all(item["ok"] for item in report["checks"])

    sent = st.send_daily_report(today, "risk")
    assert sent["deliveries"]
    assert sent["deliveries"][0]["reason"] == "daily_report"
    assert st.last_report_sent == today
    assert st.audit_query(limit=10, action="REPORT_SENT")["total"] >= 1


def test_daily_report_api() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/reports/daily")
        assert response.status_code == 200
        body = response.json()
        assert {"pnl", "trading", "costs", "execution", "checks"} <= set(body)
        assert client.post("/api/v1/reports/daily/send").status_code == 401
