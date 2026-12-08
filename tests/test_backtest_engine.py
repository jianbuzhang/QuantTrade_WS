from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from server.backtest_engine import BacktestEngine


def bars(rows: int = 10) -> pd.DataFrame:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    close = [100 + i for i in range(rows)]
    return pd.DataFrame(
        {
            "ts": pd.date_range(start, periods=rows, freq="1min", tz=UTC),
            "open": close,
            "high": [value + 0.5 for value in close],
            "low": [value - 0.5 for value in close],
            "close": close,
            "volume": [1000] * rows,
        }
    )


def test_next_bar_market_fill() -> None:
    signals = {0: {"side": "buy", "qty": 1.0, "type": "market", "reason": "test"}}

    def signal_fn(context):
        return signals.get(context["index"])

    result = BacktestEngine(bars()).run(signal_fn)
    assert result.fills
    assert result.fills[0]["index"] == 1
    assert result.fills[0]["price"] == 101.0
    assert result.position == 1.0


def test_limit_only_fills_when_crossed() -> None:
    frame = bars(5)
    frame.loc[0, "low"] = 100.0
    frame.loc[1, "low"] = 101.2
    frame.loc[2, "low"] = 99.0
    frame.loc[2, "open"] = 101.0
    signal = {"side": "buy", "qty": 1.0, "type": "limit", "price": 100.0, "reason": "limit"}
    result = BacktestEngine(frame).run(lambda ctx: signal if ctx["index"] == 0 else None)
    assert result.fills
    assert result.fills[0]["index"] == 2
    assert result.fills[0]["price"] == 100.0


def test_stop_and_partial_fill() -> None:
    frame = bars(8)
    frame.loc[1, "high"] = 105.0
    signal = {"side": "buy", "qty": 1.0, "type": "stop", "trigger": 104.0, "reason": "stop"}
    result = BacktestEngine(frame, fill_ratio=0.4).run(
        lambda ctx: signal if ctx["index"] == 0 else None
    )
    assert result.fills
    assert result.fills[0]["price"] == 104.0
    assert len(result.fills) >= 2
    assert result.orders[0].status == "FILLED"
    assert result.orders[0].filled_qty == 1.0


def test_invalid_signal_is_rejected() -> None:
    result = BacktestEngine(bars()).run(
        lambda ctx: {"side": "buy", "qty": 0, "type": "market"} if ctx["index"] == 0 else None
    )
    assert result.orders[0].status == "REJECTED"
    assert "reject" in result.event_counts()
