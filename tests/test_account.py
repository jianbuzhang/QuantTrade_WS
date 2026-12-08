from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from server.account import AccountSimulator
from server.backtest_engine import BacktestEngine


def test_account_margin_and_stop_out() -> None:
    account = AccountSimulator(100_000, leverage=30)
    snap = account.on_fill(0.0, 1.0, 2000.0, 100.0, 2000.0)
    assert snap.margin_used == 6666.67
    assert snap.free_margin > 0
    assert snap.margin_level > 1000

    risky = AccountSimulator(100_000, leverage=30)
    risky.on_fill(0.0, 20.0, 2000.0, 100.0, 2000.0)
    crash = risky.mark(1830.0, 100.0)
    assert crash.margin_call is True
    assert crash.stop_out is True


def test_engine_equity_curve_has_margin_fields() -> None:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    close = [2000 + i for i in range(5)]
    frame = pd.DataFrame(
        {
            "ts": pd.date_range(start, periods=5, freq="1h", tz=UTC),
            "open": close,
            "high": [value + 1 for value in close],
            "low": [value - 1 for value in close],
            "close": close,
            "volume": [1000] * 5,
        }
    )
    result = BacktestEngine(frame, initial_equity=100_000).run(
        lambda ctx: {"side": "buy", "qty": 1.0, "type": "market"} if ctx["index"] == 0 else None
    )
    assert result.equity_curve
    assert {"margin_used", "free_margin", "margin_level", "balance"} <= set(result.equity_curve[0])
    assert result.account["equity"] == result.final_equity
