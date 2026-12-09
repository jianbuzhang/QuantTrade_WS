from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from server.strategy_analysis import multi_symbol_parameter_groups, s1_regime_analysis


def bars(rows: int = 700, offset: float = 0.0) -> pd.DataFrame:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    close = [100 + offset + i * 0.03 + (i % 30) * 0.25 for i in range(rows)]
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


def test_s1_regime_and_parameter_analysis() -> None:
    result = s1_regime_analysis(
        bars(),
        donchian_grid=(44, 55),
        adx_grid=(16, 20),
        atr_grid=(1.2, 1.5),
    )
    assert result["ok"] is True
    assert result["grid_size"] == 8
    assert result["best"] is not None
    assert "metrics" in result
    assert result["regimes"]
    assert result["years"]


def test_multi_symbol_parameter_groups() -> None:
    result = multi_symbol_parameter_groups(
        {"XAUUSD": bars(500), "EURUSD": bars(500, offset=10)},
        grid={"fast": (5, 10), "slow": (20, 30)},
    )
    assert result["ok"] is True
    assert result["symbols"]["XAUUSD"]["best"]
    assert result["symbols"]["EURUSD"]["best"]
    assert result["groups"]["gold"] == ["XAUUSD"]
    assert result["groups"]["fx"] == ["EURUSD"]
    assert result["group_details"]["gold"]["params"]
    assert "黄金与外汇分开标定" in result["group_details"]["fx"]["rationale"]
