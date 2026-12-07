from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from server.main import app
from server.state import OrderRejected, TradingState


def gold_order(st: TradingState, **overrides) -> dict:
    quote = st.quotes["XAUUSD"]
    payload = {
        "symbol": "XAUUSD",
        "side": "buy",
        "qty": 0.1,
        "type": "market",
        "sl": round(quote["ask"] - 5, 2),
        "tp": round(quote["ask"] + 10, 2),
        "client_order_id": "EXEC-1",
    }
    payload.update(overrides)
    return payload


def test_daily_execution_summary_tracks_orders_and_rejections(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "execution.sqlite3"))
    today = datetime.now(UTC).date().isoformat()
    before = st.execution_summary(today, force=True)
    st.place(gold_order(st, client_order_id="EXEC-OK"))
    with pytest.raises(OrderRejected):
        st.place(gold_order(st, client_order_id="EXEC-REJECT", sl=None))

    summary = st.execution_summary(today, force=True)
    assert summary["orders_submitted"] == before["orders_submitted"] + 1
    assert summary["orders_filled"] == before["orders_filled"] + 1
    assert summary["orders_rejected"] == before["orders_rejected"] + 1
    assert summary["fills"] == before["fills"] + 1
    expected_reject = round(
        summary["orders_rejected"]
        / (summary["orders_submitted"] + summary["orders_rejected"])
        * 100,
        2,
    )
    assert summary["reject_rate_pct"] == expected_reject
    assert summary["fill_rate_pct"] > before["fill_rate_pct"]
    assert summary["p50_latency_ms"] >= 0
    assert st.audit_query(limit=10, action="ORDER_REJECTED")["total"] >= 1

    # Aggregation is persisted and can be read without recomputation.
    assert st.store is not None
    stored = st.store.get_execution_daily(today)
    assert stored is not None and stored["orders_rejected"] == 1


def test_execution_alert_on_high_latency_slippage(tmp_path) -> None:
    path = tmp_path / "execution_alert.sqlite3"
    st = TradingState(db_path=str(path))
    today = datetime.now(UTC).date().isoformat()
    st.place(gold_order(st, client_order_id="EXEC-SLOW"))

    order_id = st.orders[0]["id"]
    with sqlite3.connect(path) as conn:
        conn.execute(
            "UPDATE trade_fills SET latency_ms = 1200, slippage = 2.4 WHERE order_id = ?",
            (order_id,),
        )
    summary = st.execution_summary(today, force=True)
    assert summary["p95_latency_ms"] >= 300
    assert summary["avg_slippage_pips"] >= 0.8
    assert summary["alerts"] == 1
    alert = next(a for a in st.alerts if a["title"].startswith("执行质量异常"))
    assert alert["level"] == "P2"
    assert any(e["rule"] == "execution_quality" for e in st.risk_events)
    assert st.audit_query(limit=10, action="EXECUTION_ALERT")["total"] >= 1


def test_execution_summary_api() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/execution/summary")
        assert response.status_code == 200
        body = response.json()
        for key in (
            "orders_submitted",
            "orders_filled",
            "orders_rejected",
            "avg_slippage_pips",
            "p50_latency_ms",
            "p95_latency_ms",
            "reject_rate_pct",
            "fill_rate_pct",
        ):
            assert key in body
