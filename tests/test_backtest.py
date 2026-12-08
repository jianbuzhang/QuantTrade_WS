from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import pytest

from server.backtest import event_timestamps_monotonic, run_event_backtest


def bars(rows: int = 100) -> pd.DataFrame:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    close = [100 + i * 0.05 for i in range(rows)]
    return pd.DataFrame(
        {
            "ts": pd.date_range(start, periods=rows, freq="1min", tz=UTC),
            "open": close,
            "high": [value + 0.1 for value in close],
            "low": [value - 0.1 for value in close],
            "close": close,
            "volume": [100] * rows,
        }
    )


def test_event_kernel_order_and_types() -> None:
    def signal_fn(context):
        if context["index"] in (2, 5):
            return {
                "side": "buy",
                "qty": 1.0,
                "stop_loss": context["bar"]["close"] - 1,
                "take_profit": context["bar"]["close"] + 2,
                "reason": "test",
            }
        return None

    result = run_event_backtest(bars(), signal_fn)
    assert result.signals == 2
    assert result.fills == 2
    assert event_timestamps_monotonic(result.events)
    types = [event.type for event in result.events]
    assert types[0] == "clock_start"
    assert types[-1] == "clock_end"
    for expected in ("bar", "signal", "order", "fill", "account"):
        assert expected in types
    assert result.event_counts()["signal"] == 2
    assert result.final_equity > 0


def test_event_kernel_empty_and_performance() -> None:
    with pytest.raises(ValueError):
        run_event_backtest(pd.DataFrame())
    result = run_event_backtest(bars(20_000))
    assert result.bars == 20_000
    assert result.elapsed_ms < 5_000
    assert event_timestamps_monotonic(result.events)
