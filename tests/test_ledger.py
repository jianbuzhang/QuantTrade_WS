from __future__ import annotations

import sqlite3

from server.models import OrderPreviewRequest
from server.state import TradingState
from server.store import StateStore


def gold_order(st: TradingState, **overrides) -> OrderPreviewRequest:
    q = st.quotes["XAUUSD"]
    payload = dict(
        symbol="XAUUSD",
        side="buy",
        qty=0.1,
        type="market",
        sl=round(q["ask"] - 5, 2),
        tp=round(q["ask"] + 10, 2),
    )
    payload.update(overrides)
    return OrderPreviewRequest(**payload)


def test_store_ledger_roundtrip(tmp_path) -> None:
    store = StateStore(str(tmp_path / "ledger.sqlite3"))
    order = {
        "id": "ORD-1",
        "client_order_id": "C-1",
        "symbol": "XAUUSD",
        "side": "buy",
        "qty": 0.2,
        "type": "market",
        "price": 2650.0,
        "sl": 2645.0,
        "tp": 2660.0,
        "status": "FILLED",
        "source": "MANUAL",
        "strategy": "MANUAL",
        "reason": "test",
        "created_at": "2026-12-06T00:00:00+00:00",
        "filled_at": "2026-12-06T00:00:01+00:00",
    }
    position = {
        "id": "POS-1",
        "order_id": "ORD-1",
        "symbol": "XAUUSD",
        "side": "buy",
        "qty": 0.2,
        "entry": 2650.0,
        "sl": 2645.0,
        "tp": 2660.0,
        "strategy": "MANUAL",
        "opened_at": "2026-12-06T00:00:01+00:00",
    }
    store.upsert_order(
        order, event={"from": None, "to": "FILLED", "detail": "test"}, audit_id="AUD-1"
    )
    store.upsert_position(position)
    store.append_fill(
        {
            "id": "FIL-1",
            "order_id": "ORD-1",
            "position_id": "POS-1",
            "symbol": "XAUUSD",
            "side": "buy",
            "qty": 0.2,
            "price": 2650.0,
            "kind": "OPEN",
            "realized": 0.0,
            "ts": "2026-12-06T00:00:01+00:00",
            "audit_id": "AUD-1",
        }
    )

    summary = store.ledger_summary()
    assert summary["orders"]["by_status"] == {"FILLED": 1}
    assert summary["positions"]["open"] == 1
    assert summary["fills"]["total"] == 1

    assert store.query_ledger_orders()["items"][0]["audit_id"] == "AUD-1"
    assert store.query_fills()["items"][0]["kind"] == "OPEN"
    assert store.query_ledger_positions(status="OPEN")["total"] == 1

    verify = store.reconcile_ledger([order], [position])
    assert verify["ok"] is True

    with sqlite3.connect(tmp_path / "ledger.sqlite3") as conn:
        events = conn.execute("SELECT from_status, to_status FROM order_events").fetchall()
    assert events == [(None, "FILLED")]

    store.upsert_position(
        position, status="CLOSED", closed_at="2026-12-06T01:00:00+00:00", realized=12.5
    )
    store.append_fill(
        {
            "id": "FIL-2",
            "order_id": "ORD-1",
            "position_id": "POS-1",
            "symbol": "XAUUSD",
            "side": "buy",
            "qty": 0.2,
            "price": 2661.0,
            "kind": "CLOSE",
            "realized": 12.5,
            "ts": "2026-12-06T01:00:00+00:00",
            "audit_id": "AUD-2",
        }
    )
    summary = store.ledger_summary()
    assert summary["positions"]["closed"] == 1
    assert summary["fills"]["realized"] == 12.5

    mismatch = store.reconcile_ledger([], [])
    assert mismatch["ok"] is False
    assert any(item["type"] == "order_extra" for item in mismatch["diffs"])


def test_state_writes_normalized_ledger(tmp_path) -> None:
    db = tmp_path / "state_ledger.sqlite3"
    st = TradingState(db_path=str(db))
    assert st.ledger_verify()["ok"] is True
    baseline = st.ledger_summary()["counts"]
    assert baseline["orders"] == 3
    assert baseline["positions"] == 3
    assert baseline["fills"] >= 2

    result = st.place(gold_order(st, client_order_id="LEDGER-1"))
    order_id = result["order"]["id"]
    position_id = result["position"]["id"]
    summary = st.ledger_summary()
    assert summary["counts"]["orders"] == baseline["orders"] + 1
    assert summary["positions"]["open"] == baseline["positions"] + 1
    assert summary["counts"]["fills"] == baseline["fills"] + 1
    assert st.ledger_verify()["ok"] is True

    orders = st.ledger_orders(status="FILLED")
    assert any(row["id"] == order_id for row in orders["items"])
    fills = st.ledger_fills()
    assert any(row["order_id"] == order_id and row["kind"] == "OPEN" for row in fills["items"])
    positions = st.ledger_positions(status="OPEN")
    assert any(row["id"] == position_id for row in positions["items"])

    partial = st.close_position(position_id, "ledger partial", qty=0.05)
    assert partial["partial"] is True
    open_position = next(row for row in st.ledger_positions()["items"] if row["id"] == position_id)
    assert abs(open_position["qty"] - 0.05) < 1e-9
    assert any(row["kind"] == "PARTIAL_CLOSE" for row in st.ledger_fills()["items"])

    st.flatten_all("ledger flatten")
    summary = st.ledger_summary()
    assert summary["positions"]["open"] == 0
    assert summary["positions"]["closed"] >= 4
    assert st.ledger_verify()["ok"] is True

    # Restart: ledger survives and still reconciles with the restored snapshot.
    restarted = TradingState(db_path=str(db))
    assert restarted.ledger_summary()["counts"]["orders"] == summary["counts"]["orders"]
    assert restarted.ledger_verify()["ok"] is True


def test_order_state_transitions_are_recorded(tmp_path) -> None:
    db = tmp_path / "events.sqlite3"
    st = TradingState(db_path=str(db))
    quote = st.quotes["XAUUSD"]
    price = round(quote["ask"] - 1.0, 2)
    pending = st.place(
        gold_order(
            st,
            type="limit",
            price=price,
            sl=round(price - 5, 2),
            tp=round(price + 10, 2),
            client_order_id="EVENT-1",
        )
    )
    order_id = pending["order"]["id"]
    assert st.ledger_orders(status="NEW")["total"] == 2  # seed + new

    new_price = round(price + 0.5, 2)
    st.modify_order(
        order_id,
        {
            "price": new_price,
            "sl": round(new_price - 5, 2),
            "tp": round(new_price + 10, 2),
            "qty": 0.2,
        },
    )
    st.cancel_order(order_id)

    with sqlite3.connect(db) as conn:
        rows = conn.execute(
            "SELECT from_status, to_status, audit_id FROM order_events WHERE order_id = ? ORDER BY id",
            (order_id,),
        ).fetchall()
    assert [row[:2] for row in rows] == [(None, "NEW"), ("NEW", "NEW"), ("NEW", "CANCELED")]
    assert all(row[2] for row in rows)
    ledger_order = next(row for row in st.ledger_orders()["items"] if row["id"] == order_id)
    assert ledger_order["status"] == "CANCELED"
    assert ledger_order["qty"] == 0.2
    assert st.ledger_verify()["ok"] is True


def test_reset_rebuilds_ledger(tmp_path) -> None:
    db = tmp_path / "reset_ledger.sqlite3"
    st = TradingState(db_path=str(db))
    st.place(gold_order(st, client_order_id="RESET-1"))
    st.flatten_all("before reset")
    assert st.ledger_summary()["positions"]["open"] == 0

    st.reset_demo()
    summary = st.ledger_summary()
    assert summary["counts"]["orders"] == 3
    assert summary["positions"]["open"] == 3
    assert st.ledger_verify()["ok"] is True
