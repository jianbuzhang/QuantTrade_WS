from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from server.strategy import EmaCrossStrategy
from server.validation import compare_signals, isomorphism_check


def bars(rows: int = 160, reverse: bool = False) -> pd.DataFrame:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    close = [100 + i * 0.05 + (i % 20) * 0.3 for i in range(rows)]
    if reverse:
        close = list(reversed(close))
    return pd.DataFrame(
        {
            "ts": pd.date_range(start, periods=rows, freq="1h", tz=UTC),
            "open": close,
            "high": [value + 0.2 for value in close],
            "low": [value - 0.2 for value in close],
            "close": close,
            "volume": [100] * rows,
        }
    )


def test_isomorphism_same_data() -> None:
    strategy = EmaCrossStrategy(fast=5, slow=20, qty=0.1)
    frame = bars()
    result = isomorphism_check(frame, frame.copy(), strategy)
    assert result["ok"] is True
    assert result["difference_pct"] == 0.0
    assert result["backtest_signals"] > 0


def test_isomorphism_detects_divergence() -> None:
    strategy = EmaCrossStrategy(fast=5, slow=20, qty=0.1)
    result = isomorphism_check(bars(), bars(reverse=True), strategy)
    assert result["ok"] is False
    assert result["difference_count"] > 0


def test_compare_signals_missing_timestamp() -> None:
    a = [{"ts": "2026-12-01T00:00:00+00:00", "side": "buy", "qty": 0.1}]
    b = [{"ts": "2026-12-01T01:00:00+00:00", "side": "buy", "qty": 0.1}]
    result = compare_signals(a, b)
    assert result["ok"] is False
    assert result["differences"][0]["type"] == "missing"
