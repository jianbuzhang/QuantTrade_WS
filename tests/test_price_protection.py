from __future__ import annotations

from server.state import TradingState


def order(st: TradingState, **overrides) -> dict:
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


def test_price_protection_blocks_large_signal_deviation(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "protection.sqlite3"))
    quote = st.quotes["XAUUSD"]
    far = round(quote["mid"] + 100, 2)
    preview = st.preview(order(st, reference_price=far))
    assert preview["ok"] is False
    assert preview["atr"] > 0
    assert preview["price_deviation_atr"] > 0.3
    assert any(
        check["rule"] == "price_protection" and not check["ok"] for check in preview["checks"]
    )


def test_price_protection_allows_near_signal(tmp_path) -> None:
    st = TradingState(db_path=str(tmp_path / "protection_ok.sqlite3"))
    quote = st.quotes["XAUUSD"]
    preview = st.preview(order(st, reference_price=quote["mid"]))
    assert preview["ok"] is True
    assert preview["price_deviation_atr"] <= 0.3
