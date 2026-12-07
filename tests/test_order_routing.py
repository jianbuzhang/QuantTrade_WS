from __future__ import annotations

from server.state import TradingState


def base(st: TradingState, **overrides) -> dict:
    quote = st.quotes["XAUUSD"]
    payload = {
        "symbol": "XAUUSD",
        "side": "buy",
        "qty": 0.1,
        "type": "market",
        "sl": round(quote["ask"] - 5, 2),
        "tp": round(quote["ask"] + 10, 2),
    }
    payload.update(overrides)
    return payload


def test_market_and_limit_routes(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "routing.sqlite3"))
    market = st.preview(base(st))
    assert market["ok"] is True
    assert market["route"] == "immediate"

    quote = st.quotes["XAUUSD"]
    limit = st.place(
        base(
            st,
            type="limit",
            price=round(quote["ask"] + 2, 2),
            client_order_id="ROUTE-LIMIT",
        )
    )
    assert limit["order"]["status"] == "NEW"
    assert limit["order"]["route"] == "book"


def test_stop_and_stop_limit_trigger(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "routing_stop.sqlite3"))
    quote = st.quotes["XAUUSD"]
    trigger = round(quote["ask"] + 2, 2)
    stop = st.place(
        base(
            st,
            type="stop",
            trigger_price=trigger,
            sl=round(trigger - 5, 2),
            tp=round(trigger + 10, 2),
            client_order_id="ROUTE-STOP",
        )
    )
    assert stop["order"]["status"] == "NEW"
    assert stop["order"]["route"] == "stop_book"
    with st.lock:
        st.quotes["XAUUSD"]["ask"] = round(trigger + 1, 2)
    st._match_limit_orders()
    stop = next(item for item in st.orders if item["id"] == stop["order"]["id"])
    assert stop["status"] == "FILLED"

    quote = st.quotes["XAUUSD"]
    trigger2 = round(quote["ask"] + 2, 2)
    stop_limit = st.place(
        base(
            st,
            type="stop_limit",
            trigger_price=trigger2,
            limit_price=round(trigger2 + 1, 2),
            sl=round(trigger2 - 5, 2),
            tp=round(trigger2 + 10, 2),
            client_order_id="ROUTE-STOP-LIMIT",
        )
    )
    assert stop_limit["order"]["status"] == "NEW"
    with st.lock:
        st.quotes["XAUUSD"]["ask"] = round(trigger2 + 1, 2)
    st._match_limit_orders()
    converted = next(item for item in st.orders if item["id"] == stop_limit["order"]["id"])
    assert converted["type"] == "limit"
    assert converted["route"] == "book"


def test_invalid_stop_direction_is_rejected(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "routing_bad.sqlite3"))
    quote = st.quotes["XAUUSD"]
    preview = st.preview(base(st, type="stop", trigger_price=round(quote["ask"] - 2, 2)))
    assert preview["ok"] is False
    assert any(check["rule"] == "trigger_side" and not check["ok"] for check in preview["checks"])
