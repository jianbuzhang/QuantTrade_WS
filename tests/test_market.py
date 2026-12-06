from __future__ import annotations

import pytest

from server.market import MarketSimulator


def test_quote_shape_and_spread() -> None:
    market = MarketSimulator()
    q = market.quote("XAUUSD")
    assert q["symbol"] == "XAUUSD"
    assert q["bid"] < q["ask"]
    assert q["spread"] > 0
    assert q["digits"] == 2
    assert q["ts"].endswith("+00:00") or q["ts"].endswith("Z")


def test_quotes_all_symbols() -> None:
    market = MarketSimulator()
    quotes = market.quotes()
    assert set(quotes) == {"XAUUSD", "EURUSD", "GBPUSD", "AUDUSD"}
    for q in quotes.values():
        assert q["bid"] < q["ask"]


def test_candles_alignment() -> None:
    market = MarketSimulator()
    data = market.candles("EURUSD", "H1", 90)
    assert len(data["candles"]) == 90
    for row in data["candles"]:
        assert row["l"] <= min(row["o"], row["c"]) <= max(row["o"], row["c"]) <= row["h"]
        assert row["v"] > 0
    ind = data["indicators"]
    for key in ("ema20", "ema50", "bb_upper", "bb_lower", "bb_mid", "atr14", "adx14"):
        assert len(ind[key]) == len(data["candles"])
    assert ind["atr14_last"] > 0
    assert 0 <= ind["adx14_last"] <= 100
    assert all(v is None or v > 0 for v in ind["atr14"])
    assert all(v is None or 0 <= v <= 100 for v in ind["adx14"])


def test_unknown_symbol_and_timeframe() -> None:
    market = MarketSimulator()
    with pytest.raises(KeyError):
        market.candles("NOPE", "H1")
    with pytest.raises(KeyError):
        market.candles("XAUUSD", "M5")
