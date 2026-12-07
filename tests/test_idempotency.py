from __future__ import annotations

import pytest

from server.state import IdempotencyConflict, TradingState


def order(st: TradingState, **overrides) -> dict:
    quote = st.quotes["XAUUSD"]
    payload = {
        "symbol": "XAUUSD",
        "side": "buy",
        "qty": 0.1,
        "type": "market",
        "sl": round(quote["ask"] - 5, 2),
        "tp": round(quote["ask"] + 10, 2),
        "client_order_id": "IDEM-1",
    }
    payload.update(overrides)
    return payload


def test_same_key_same_payload_replays(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "idem.sqlite3"))
    payload = order(st)
    first = st.place(payload)
    second = st.place(payload)
    assert first["duplicate"] is False
    assert second["duplicate"] is True
    assert second["idempotent_replay"] is True
    assert second["order"]["id"] == first["order"]["id"]
    assert second["position"]["id"] == first["position"]["id"]
    assert len(st.orders) == 4  # 3 seed + 1 new
    assert st.idempotency_summary()["total"] >= 1
    assert st.idempotency_summary()["hits"] >= 1


def test_same_key_different_payload_conflicts(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "idem_conflict.sqlite3"))
    st.place(order(st))
    with pytest.raises(IdempotencyConflict):
        st.place(order(st, qty=0.2))


def test_idempotency_survives_restart(tmp_path) -> None:
    db = str(tmp_path / "idem_restart.sqlite3")
    st = TradingState(db_path=db)
    payload = order(st, client_order_id="IDEM-RESTART")
    first = st.place(payload)
    restarted = TradingState(db_path=db)
    replay = restarted.place(payload)
    assert replay["duplicate"] is True
    assert replay["order"]["id"] == first["order"]["id"]
    assert restarted.idempotency_summary()["total"] >= 1


def test_idempotency_purge_audits(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "idem_purge.sqlite3"))
    st.place(order(st, client_order_id="IDEM-PURGE"))
    result = st.purge_idempotency(7)
    assert result["removed"] == 0
    assert st.audit_query(limit=10, action="IDEMPOTENCY_PURGED")["total"] >= 1
