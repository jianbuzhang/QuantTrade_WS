from __future__ import annotations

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
        "client_order_id": "SYNC-1",
    }
    payload.update(overrides)
    return payload


def test_account_sync_matches_and_is_visible_in_snapshot(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "sync.sqlite3"))
    result = st.sync_account(force=True)
    assert result["ok"] is True
    assert result["drift_pct"] == 0.0
    assert result["source"] == "sim-broker"
    assert result["fields"]["equity"]["local"] == result["fields"]["equity"]["broker"]
    assert result["checked_at"]

    snapshot = st.snapshot()
    assert snapshot["account_sync"]["ok"] is True
    assert snapshot["account_sync"]["interval_s"] == st.account_sync_interval_s


def test_account_sync_mismatch_blocks_orders_and_recovers(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "sync_mismatch.sqlite3"))
    st.sync_account(force=True)
    local = st.snapshot()["account"]
    bad_broker = {
        "balance": local["balance"] * 1.05,
        "equity": local["equity"] * 1.05,
        "margin_used": local["margin_used"],
        "free_margin": local["free_margin"] * 1.05,
        "open_positions": len(st.positions),
        "source": "sim-broker",
    }
    result = st.sync_account(force=True, broker=bad_broker)
    assert result["ok"] is False
    assert result["drift_pct"] > 1.0
    assert st.sync_ok is False
    assert any(alert["title"] == "账户同步偏差" for alert in st.alerts)
    assert any(event["rule"] == "account_sync" for event in st.risk_events)
    assert st.audit_query(limit=10, action="ACCOUNT_SYNC_MISMATCH")["total"] >= 1

    preview = st.preview(gold_order(st))
    assert preview["ok"] is False
    assert any(check["rule"] == "account_sync" and not check["ok"] for check in preview["checks"])
    with pytest.raises(OrderRejected):
        st.place(gold_order(st, client_order_id="SYNC-BLOCKED"))

    recovered = st.sync_account(force=True)
    assert recovered["ok"] is True
    assert st.sync_ok is True
    assert st.audit_query(limit=10, action="ACCOUNT_SYNC_RECOVERED")["total"] >= 1


def test_account_sync_api() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/account/sync")
        assert response.status_code == 200
        body = response.json()
        assert {"ok", "checked_at", "drift_pct", "fields", "tolerance_pct"} <= set(body)
        assert client.post("/api/v1/account/sync").status_code == 401
