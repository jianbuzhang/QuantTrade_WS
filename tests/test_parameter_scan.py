from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
from fastapi.testclient import TestClient

from server.main import app
from server.parameter_scan import scan_parameters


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


def test_parameter_scan_grid_heatmap_and_consistency() -> None:
    result = scan_parameters(
        bars(),
        "s1_trend_breakout",
        {"donchian_period": [20, 30], "adx_threshold": [15, 25]},
        top_n=4,
    )
    assert result["ok"] is True
    assert result["combinations"] == 4
    assert len(result["top"]) == 4
    assert result["heatmap"]["x_key"] == "adx_threshold"
    assert result["heatmap"]["y_key"] == "donchian_period"
    assert len(result["heatmap"]["matrix"]) == 2
    assert len(result["heatmap"]["matrix"][0]) == 2
    assert result["consistency"]["consistent"] is True
    assert result["elapsed_seconds"] >= 0
    returns = [row["sharpe"] for row in result["top"]]
    assert returns == sorted(returns, reverse=True)


def test_parameter_scan_rejects_unknown_strategy_and_large_grid() -> None:
    try:
        scan_parameters(bars(100), "unknown", {"x": [1]})
    except ValueError as exc:
        assert "未知策略" in str(exc)
    else:
        raise AssertionError("unknown strategy accepted")
    try:
        scan_parameters(bars(100), "ema_cross", {"fast": list(range(1, 250))})
    except ValueError as exc:
        assert "上限" in str(exc)
    else:
        raise AssertionError("oversized grid accepted")


def test_parameter_scan_api_requires_auth() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/backtest/scan",
            json={"strategy": "s1_trend_breakout", "grid": {"donchian_period": [20, 30]}},
        )
        assert response.status_code == 401
