from __future__ import annotations

import pytest

from server.models import OrderCreateRequest, OrderPreviewRequest
from server.state import OrderRejected, TradingState


def fresh() -> TradingState:
    return TradingState(persist=False)


def valid_gold_order(st: TradingState, **overrides) -> OrderPreviewRequest:
    q = st.quotes["XAUUSD"]
    entry = q["ask"]
    payload = dict(
        symbol="XAUUSD",
        side="buy",
        qty=0.1,
        type="market",
        sl=round(entry - 5, 2),
        tp=round(entry + 10, 2),
    )
    payload.update(overrides)
    return OrderPreviewRequest(**payload)


def test_initial_snapshot_shape() -> None:
    snap = fresh().snapshot()
    assert snap["meta"]["mode"] == "SIM"
    assert snap["account"]["equity"] > 0
    assert len(snap["positions"]) == 3
    assert len(snap["strategies"]) == 3
    assert snap["risk"]["limits"]["per_trade_risk_pct"] == 0.5
    assert "connectivity" in snap


def test_preview_valid_order() -> None:
    st = fresh()
    p = st.preview(valid_gold_order(st))
    assert p["ok"] is True
    assert p["risk_amount"] > 0
    assert p["margin"] > 0
    assert p["rr"] == pytest.approx(2.0, rel=0.05)
    assert any(c["rule"] == "margin" and c["ok"] for c in p["checks"])


def test_preview_requires_stop_loss() -> None:
    st = fresh()
    p = st.preview(valid_gold_order(st, sl=None))
    assert p["ok"] is False
    assert any(c["rule"] == "stop_loss" and not c["ok"] for c in p["checks"])


def test_preview_rejects_wrong_stop_side() -> None:
    st = fresh()
    q = st.quotes["XAUUSD"]
    p = st.preview(valid_gold_order(st, sl=round(q["ask"] + 5, 2)))
    assert p["ok"] is False
    assert any(c["rule"] == "sl_side" and not c["ok"] for c in p["checks"])


def test_place_market_order_and_idempotency() -> None:
    st = fresh()
    req = OrderCreateRequest(
        **valid_gold_order(st).model_dump(),
        client_order_id="TEST-IDEMPOTENT-1",
        reason="pytest",
    )
    result = st.place(req)
    assert result["order"]["status"] == "FILLED"
    assert result["position"] is not None
    assert len(st.positions) == 4

    duplicate = st.place(req)
    assert duplicate["duplicate"] is True
    assert duplicate["order"]["id"] == result["order"]["id"]
    assert len(st.positions) == 4


def test_place_limit_order_and_cancel() -> None:
    st = fresh()
    q = st.quotes["XAUUSD"]
    req = OrderCreateRequest(
        **valid_gold_order(
            st,
            type="limit",
            price=round(q["bid"] - 10, 2),
            sl=round(q["bid"] - 20, 2),
            tp=round(q["bid"] + 10, 2),
        ).model_dump(),
        client_order_id="TEST-LIMIT-1",
    )
    result = st.place(req)
    assert result["order"]["status"] == "NEW"
    order_id = result["order"]["id"]
    canceled = st.cancel_order(order_id)
    assert canceled["order"]["status"] == "CANCELED"


def test_place_rejected_when_risk_invalid() -> None:
    st = fresh()
    req = OrderCreateRequest(**valid_gold_order(st, sl=None).model_dump())
    with pytest.raises(OrderRejected):
        st.place(req)


def test_close_position_moves_balance() -> None:
    st = fresh()
    pid = st.positions[0]["id"]
    before = st.balance
    result = st.close_position(pid, "pytest")
    assert len(st.positions) == 2
    assert st.balance != before
    assert abs(st.balance - (before + result["realized"])) < 0.01


def test_flatten_all() -> None:
    st = fresh()
    result = st.flatten_all("pytest")
    assert result["count"] == 3
    assert len(st.positions) == 0


def test_kill_switch() -> None:
    st = fresh()
    result = st.kill_switch("KILL", "pytest kill")
    assert result["kill_switch"] is True
    assert st.kill_active is True
    assert len(st.positions) == 0
    assert all(s["status"] == "stopped" for s in st.strategies)
    assert any(a["level"] == "P0" for a in st.alerts)

    p = st.preview(valid_gold_order(st))
    assert p["ok"] is False
    assert any(c["rule"] == "kill_switch" and not c["ok"] for c in p["checks"])


def test_kill_switch_requires_confirmation() -> None:
    st = fresh()
    with pytest.raises(ValueError):
        st.kill_switch("yes", "wrong confirm")
    assert st.kill_active is False


def test_strategy_action_and_flatten() -> None:
    st = fresh()
    result = st.strategy_action("S3", "pause")
    assert result["strategy"]["status"] == "paused"
    result = st.strategy_action("S3", "flatten")
    assert result["closed"] == 1
    assert all(p["strategy"] != "S3" for p in st.positions)


def test_reset_demo() -> None:
    st = fresh()
    st.kill_switch("KILL", "reset test")
    snap = st.reset_demo()
    assert st.kill_active is False
    assert len(st.positions) == 3
    assert snap["meta"]["mode"] == "SIM"


def test_modify_limit_order() -> None:
    st = fresh()
    q = st.quotes["XAUUSD"]
    req = OrderCreateRequest(
        **valid_gold_order(
            st,
            type="limit",
            price=round(q["bid"] - 10, 2),
            sl=round(q["bid"] - 20, 2),
            tp=round(q["bid"] + 10, 2),
        ).model_dump(),
        client_order_id="TEST-MODIFY-1",
    )
    order = st.place(req)["order"]
    new_price = round(q["bid"] - 5, 2)
    result = st.modify_order(
        order["id"],
        {
            "price": new_price,
            "sl": round(new_price - 5, 2),
            "tp": round(new_price + 10, 2),
            "qty": 0.3,
            "reason": "pytest modify",
        },
    )
    assert result["order"]["price"] == new_price
    assert result["order"]["qty"] == 0.3
    assert result["order"]["status"] == "NEW"


def test_modify_filled_order_rejected() -> None:
    st = fresh()
    with pytest.raises(ValueError):
        st.modify_order("ORD-1001", {"price": 2640.0})


def test_partial_close_position() -> None:
    st = fresh()
    pid = "POS-1001"
    before_balance = st.balance
    result = st.close_position(pid, "pytest partial", qty=0.2)
    assert result["partial"] is True
    assert result["remaining_qty"] == pytest.approx(0.3)
    assert len(st.positions) == 3
    assert abs(st.balance - (before_balance + result["realized"])) < 0.01

    final = st.close_position(pid, "pytest close remaining", qty=0.3)
    assert final["partial"] is False
    assert final["remaining_qty"] == 0
    assert len(st.positions) == 2


def test_partial_close_rejects_invalid_qty() -> None:
    st = fresh()
    with pytest.raises(ValueError):
        st.close_position("POS-1001", "pytest", qty=99)


def test_state_persists_across_instances(tmp_path) -> None:
    db = tmp_path / "state.sqlite3"
    first = TradingState(persist=True, db_path=str(db))
    q = first.quotes["XAUUSD"]
    req = OrderCreateRequest(
        **valid_gold_order(
            first,
            type="limit",
            price=round(q["bid"] - 10, 2),
            sl=round(q["bid"] - 20, 2),
            tp=round(q["bid"] + 10, 2),
        ).model_dump(),
        client_order_id="PERSIST-1",
    )
    first.place(req)
    expected_orders = len(first.orders)
    expected_audit = len(first.audit)

    second = TradingState(persist=True, db_path=str(db))
    assert len(second.orders) == expected_orders
    assert len(second.audit) == expected_audit
    assert any(o["client_order_id"] == "PERSIST-1" for o in second.orders)
    assert second.store is not None
    assert second.store.stats()["persisted"] is True


def test_audit_query_memory_fallback() -> None:
    st = fresh()
    result = st.audit_query(limit=10, action="SESSION")
    assert result["total"] >= 1
    assert all(a["action"].startswith("SESSION") for a in result["items"])


def test_audit_persists_across_instances(tmp_path) -> None:
    db = tmp_path / "audit_state.sqlite3"
    first = TradingState(persist=True, db_path=str(db))
    q = first.quotes["XAUUSD"]
    req = OrderCreateRequest(
        **valid_gold_order(
            first,
            type="limit",
            price=round(q["bid"] - 10, 2),
            sl=round(q["bid"] - 20, 2),
            tp=round(q["bid"] + 10, 2),
        ).model_dump(),
        client_order_id="AUDIT-PERSIST-1",
    )
    first.place(req)

    second = TradingState(persist=True, db_path=str(db))
    result = second.audit_query(limit=50, action="ORDER")
    assert result["total"] >= 1
    assert any(a["action"] in ("ORDER_PLACED", "ORDER_FILLED") for a in result["items"])
    assert second.store is not None
    assert second.store.stats()["audit_events"] >= 1
