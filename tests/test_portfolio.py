from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from server.portfolio import portfolio_report
from server.strategy import S1TrendBreakout, S3MeanReversion


def bars(rows: int = 700) -> pd.DataFrame:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    close = [100 + i * 0.03 + (i % 30) * 0.25 for i in range(rows)]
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


def test_portfolio_combination_and_correlation() -> None:
    report = portfolio_report(
        bars(),
        {"s1": S1TrendBreakout, "s3": S3MeanReversion},
        {"s1": 0.6, "s3": 0.4},
    )
    assert report["ok"] is True
    assert abs(sum(report["weights"].values()) - 1.0) < 1e-9
    assert report["correlation"]["columns"] == ["s1", "s3"]
    matrix = report["correlation"]["matrix"]
    assert len(matrix) == 2 and len(matrix[0]) == 2
    assert matrix[0][1] == matrix[1][0]
    assert "sharpe" in report["portfolio"]
    assert report["best_single"] in ("s1", "s3")
    assert "diversified" in report
    assert report["equity_curve"]
