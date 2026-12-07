from __future__ import annotations

import time

from fastapi.testclient import TestClient

from server.main import app
from server.state import TradingState


def crossed_limit(st: TradingState, client_id: str, qty: float = 0.5) -> dict:
    quote = st.quotes["XAUUSD"]
    price = round(quote["ask"] + 20, 2)
    return st.place(
        {
            "symbol": "XAUUSD",
            "side": "buy",
            "qty": qty,
            "type": "limit",
            "price": price,
            "sl": round(price - 5, 2),
            "tp": round(price + 10, 2),
            "client_order_id": client_id,
        }
    )


def test_restart_after_partial_fill_keeps_state_consistent(tmp_path) -> None:
    path = str(tmp_path / "fault_restart.sqlite3")
    st = TradingState(db_path=path)
    order_id = crossed_limit(st, "FAULT-RESTART")["order"]["id"]

    st.snapshot()  # first 40% chunk
    partial = next(o for o in st.orders if o["id"] == order_id)
    assert partial["status"] == "PARTIALLY_FILLED"
    filled_before = float(partial["filled_qty"])
    assert filled_before > 0
    position_before = next(p["qty"] for p in st.positions if p.get("order_id") == order_id)
    fills_before = len(st.ledger_fills()["items"])

    restarted = TradingState(db_path=path)
    order = next(o for o in restarted.orders if o["id"] == order_id)
    assert order["status"] == "PARTIALLY_FILLED"
    assert float(order["filled_qty"]) == filled_before
    assert (
        next(p["qty"] for p in restarted.positions if p.get("order_id") == order_id)
        == position_before
    )
    assert len(restarted.ledger_fills()["items"]) == fills_before
    assert restarted.reconcile_ok is True
    assert restarted.ledger_verify()["ok"] is True
    assert restarted.audit_verify()["ok"] is True

    for _ in range(15):
        restarted.snapshot()
        current = next(o for o in restarted.orders if o["id"] == order_id)
        if current["status"] == "FILLED":
            break
    assert current["status"] == "FILLED"
    assert float(current["filled_qty"]) == 0.5
    assert restarted.reconcile_ok is True
    assert restarted.ledger_verify()["ok"] is True


def test_duplicate_order_reports_are_idempotent(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "fault_duplicate.sqlite3"))
    quote = st.quotes["XAUUSD"]
    payload = {
        "symbol": "XAUUSD",
        "side": "buy",
        "qty": 0.1,
        "type": "market",
        "sl": round(quote["ask"] - 5, 2),
        "tp": round(quote["ask"] + 10, 2),
        "client_order_id": "FAULT-DUPLICATE",
    }
    first = st.place(payload)
    second = st.place(payload)
    third = st.place(payload)

    assert first["duplicate"] is False
    assert second["duplicate"] is True and third["duplicate"] is True
    assert first["order"]["id"] == second["order"]["id"] == third["order"]["id"]
    order_positions = [p for p in st.positions if p.get("order_id") == first["order"]["id"]]
    assert len(order_positions) == 1
    assert sum(1 for f in st.ledger_fills()["items"] if f["order_id"] == first["order"]["id"]) == 1
    assert st.reconcile_ok is True
    assert st.ledger_verify()["ok"] is True


def test_out_of_order_operations_are_rejected_without_state_change(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "fault_order.sqlite3"))
    orders_before = len(st.orders)
    fills_before = len(st.ledger_fills()["items"])

    try:
        st.cancel_order("ORD-NOT-EXIST")
        raise AssertionError("cancel unknown order should fail")
    except KeyError:
        pass
    try:
        st.close_position("POS-NOT-EXIST")
        raise AssertionError("close unknown position should fail")
    except KeyError:
        pass

    # Fill an order, then send stale cancel/modify commands.
    order_id = crossed_limit(st, "FAULT-OUT-OF-ORDER")["order"]["id"]
    for _ in range(15):
        st.snapshot()
        order = next(o for o in st.orders if o["id"] == order_id)
        if order["status"] == "FILLED":
            break
    assert order["status"] == "FILLED"

    try:
        st.cancel_order(order_id)
        raise AssertionError("cancel filled order should fail")
    except ValueError:
        pass
    try:
        st.modify_order(
            order_id, {"price": order["price"], "sl": order["sl"], "tp": order["tp"], "qty": 0.5}
        )
        raise AssertionError("modify filled order should fail")
    except ValueError:
        pass

    assert len(st.orders) == orders_before + 1
    assert len(st.ledger_fills()["items"]) > fills_before
    assert st.reconcile_ok is True
    assert st.ledger_verify()["ok"] is True


def test_websocket_reconnect_keeps_snapshot_consistent() -> None:
    with TestClient(app) as client:
        with client.websocket_connect("/ws") as websocket:
            first = websocket.receive_json()
            assert first["type"] == "snapshot"
            seq = first["seq"]

        with client.websocket_connect(f"/ws?since={seq}") as resumed:
            message = resumed.receive_json()
            if message["type"] == "hello":
                message = resumed.receive_json()
            assert message["type"] in ("snapshot", "delta")
            if message["type"] == "delta":
                assert message["seq"] == seq + 1
            else:
                assert message["seq"] >= seq

        snapshot = client.get("/api/v1/snapshot").json()
        assert snapshot["meta"]["mode"] == "SIM"
        assert client.get("/api/v1/reconcile").json()["ok"] is True


def test_partial_fill_then_cancel_and_reconcile(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "fault_partial.sqlite3"))
    order_id = crossed_limit(st, "FAULT-PARTIAL-CANCEL")["order"]["id"]
    st.snapshot()
    time.sleep(0.01)
    partial = next(o for o in st.orders if o["id"] == order_id)
    assert partial["status"] == "PARTIALLY_FILLED"
    filled = float(partial["filled_qty"])

    canceled = st.cancel_order(order_id)
    assert canceled["order"]["status"] == "CANCELED"
    for _ in range(5):
        st.snapshot()
    assert next(o for o in st.orders if o["id"] == order_id)["filled_qty"] == filled
    assert st.reconcile_ok is True
    assert st.ledger_verify()["ok"] is True
