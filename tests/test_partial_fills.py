from __future__ import annotations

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


def test_limit_order_fills_in_chunks_and_creates_position(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "partial.sqlite3"))
    result = crossed_limit(st, "PARTIAL-1")
    order_id = result["order"]["id"]
    assert result["order"]["status"] == "NEW"
    assert result["order"]["filled_qty"] == 0

    first = st.snapshot()
    order = next(o for o in st.orders if o["id"] == order_id)
    assert order["status"] == "PARTIALLY_FILLED"
    assert order["filled_qty"] == 0.2
    position = next(p for p in first["positions"] if p["strategy"] == "MANUAL")
    assert position["qty"] == 0.2

    for _ in range(10):
        snap = st.snapshot()
        order = next(o for o in st.orders if o["id"] == order_id)
        if order["status"] == "FILLED":
            break
    assert order["status"] == "FILLED"
    assert order["filled_qty"] == 0.5
    positions = [p for p in snap["positions"] if p["strategy"] == "MANUAL"]
    assert len(positions) == 1
    assert positions[0]["qty"] == 0.5
    assert st.ledger_verify()["ok"] is True
    assert len(st.ledger_fills()["items"]) >= 3

    audit = st.audit_query(limit=30, action="ORDER_PARTIAL_FILL")
    assert audit["total"] >= 1


def test_cancel_keeps_filled_quantity_and_stops_matching(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "cancel_partial.sqlite3"))
    order_id = crossed_limit(st, "PARTIAL-CANCEL")["order"]["id"]
    st.snapshot()
    partial = next(o for o in st.orders if o["id"] == order_id)
    assert partial["filled_qty"] == 0.2

    canceled = st.cancel_order(order_id)
    assert canceled["order"]["status"] == "CANCELED"
    assert canceled["order"]["filled_qty"] == 0.2
    position_qty = next(p["qty"] for p in st.positions if p.get("order_id") == order_id)
    assert position_qty == 0.2

    st.snapshot()
    after = next(o for o in st.orders if o["id"] == order_id)
    assert after["filled_qty"] == 0.2
    assert st.ledger_verify()["ok"] is True


def test_modify_partial_order_updates_stop_and_cannot_go_below_filled(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "modify_partial.sqlite3"))
    order_id = crossed_limit(st, "PARTIAL-MODIFY")["order"]["id"]
    st.snapshot()
    partial = next(o for o in st.orders if o["id"] == order_id)
    assert partial["filled_qty"] == 0.2

    try:
        st.modify_order(
            order_id,
            {"price": partial["price"], "sl": partial["sl"], "tp": partial["tp"], "qty": 0.1},
        )
        raise AssertionError("qty below filled should fail")
    except ValueError as exc:
        assert "不能小于已成交量" in str(exc)

    new_price = round(partial["price"] + 1, 2)
    modified = st.modify_order(
        order_id,
        {
            "price": new_price,
            "sl": round(new_price - 6, 2),
            "tp": round(new_price + 12, 2),
            "qty": 0.3,
        },
    )
    assert modified["order"]["qty"] == 0.3
    assert modified["order"]["filled_qty"] == 0.2
    position = next(p for p in st.positions if p.get("order_id") == order_id)
    assert position["sl"] == round(new_price - 6, 2)
    assert position["tp"] == round(new_price + 12, 2)

    for _ in range(10):
        st.snapshot()
        filled = next(o for o in st.orders if o["id"] == order_id)
        if filled["status"] == "FILLED":
            break
    assert filled["status"] == "FILLED"
    assert filled["filled_qty"] == 0.3

    try:
        st.modify_order(
            order_id,
            {"price": new_price, "sl": round(new_price - 6, 2), "tp": None, "qty": 0.1},
        )
        raise AssertionError("filled order should not be modifiable")
    except ValueError as exc:
        assert "可改单" in str(exc)
    assert st.ledger_verify()["ok"] is True
