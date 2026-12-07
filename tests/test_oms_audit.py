from __future__ import annotations

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from server.main import app
from server.state import TradingState


def gold_order(st: TradingState, **overrides) -> dict:
    quote = st.quotes["XAUUSD"]
    payload = {
        "symbol": "XAUUSD",
        "side": "buy",
        "qty": 0.1,
        "type": "market",
        "sl": round(quote["ask"] - 5, 2),
        "tp": round(quote["ask"] + 10, 2),
        "client_order_id": "OMS-1",
    }
    payload.update(overrides)
    return payload


def test_market_order_replay_includes_fills_positions_and_audits(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "oms.sqlite3"))
    placed = st.place(gold_order(st))
    order_id = placed["order"]["id"]
    position_id = placed["position"]["id"]
    st.close_position(position_id, "oms replay test")

    replay = st.order_replay(order_id)
    assert replay["complete"] is True
    assert replay["missing"] == []
    assert replay["order"]["id"] == order_id
    assert replay["counts"]["events"] >= 1
    assert replay["counts"]["fills"] == 2
    assert replay["counts"]["positions"] == 1
    assert replay["counts"]["audits"] >= 2
    assert replay["chain"]["ok"] is True

    actions = [item["action"] for item in replay["timeline"]]
    assert "ORDER_FILLED" in actions
    assert "POSITION_CLOSED" in actions
    kinds = {item["kind"] for item in replay["timeline"]}
    assert "audit" in kinds
    assert all(item["ok"] for item in replay["checks"])


def test_partial_fill_and_cancel_are_fully_replayable(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "oms_partial.sqlite3"))
    quote = st.quotes["XAUUSD"]
    placed = st.place(
        gold_order(
            st,
            type="limit",
            qty=0.1,
            price=round(quote["ask"] + 2, 2),
            client_order_id="OMS-PARTIAL",
        )
    )
    order_id = placed["order"]["id"]
    assert placed["order"]["status"] == "NEW"

    st.snapshot()
    order = next(item for item in st.orders if item["id"] == order_id)
    assert order["status"] == "PARTIALLY_FILLED"
    replay = st.order_replay(order_id)
    assert replay["complete"] is True
    assert replay["counts"]["fills"] >= 1
    assert replay["counts"]["positions"] == 1

    st.cancel_order(order_id)
    replay = st.order_replay(order_id)
    assert replay["complete"] is True
    assert replay["order"]["status"] == "CANCELED"
    actions = [item["action"] for item in replay["timeline"]]
    assert "ORDER_PARTIAL_FILL" in actions
    assert "ORDER_CANCELED" in actions


def test_oms_audit_summary_reports_full_coverage(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "oms_summary.sqlite3"))
    placed = st.place(gold_order(st, client_order_id="OMS-SUMMARY"))
    st.close_position(placed["position"]["id"], "summary test")

    summary = st.oms_audit_summary()
    assert summary["total"] >= 4
    assert summary["incomplete"] == 0
    assert summary["coverage_pct"] == 100.0
    assert summary["chain"]["ok"] is True
    assert all(item["complete"] for item in summary["items"])
    today = datetime.now(UTC).date().isoformat()
    assert summary["generated_at"].startswith(today)


def test_oms_replay_api_and_missing_order() -> None:
    with TestClient(app) as client:
        summary = client.get("/api/v1/oms/audit/summary")
        assert summary.status_code == 200
        body = summary.json()
        assert {"total", "replayable", "coverage_pct", "chain", "items"} <= set(body)

        missing = client.get("/api/v1/oms/orders/ORD-DOES-NOT-EXIST/replay")
        assert missing.status_code == 404
