from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from server.cointegration import build_pair_frame, cointegration_report, pair_backtest
from server.main import app


def pair_frames(rows: int = 500) -> tuple[pd.DataFrame, pd.DataFrame]:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    ts = pd.date_range(start, periods=rows, freq="15min", tz=UTC)
    rng = np.random.default_rng(7)
    common = rng.normal(0, 0.0002, rows)
    base = 1.08 + np.cumsum(common)
    hedge = 0.85 + np.cumsum(common * 0.8 + rng.normal(0, 0.00002, rows))
    primary = pd.DataFrame(
        {
            "ts": ts,
            "open": base,
            "high": base + 0.0003,
            "low": base - 0.0003,
            "close": base,
            "volume": [100] * rows,
        }
    )
    secondary = pd.DataFrame(
        {
            "ts": ts,
            "open": hedge,
            "high": hedge + 0.0003,
            "low": hedge - 0.0003,
            "close": hedge,
            "volume": [100] * rows,
        }
    )
    return primary, secondary


def test_pair_frame_and_report() -> None:
    primary, hedge = pair_frames()
    frame = build_pair_frame(primary, hedge, 60)
    assert {"coint_beta", "coint_spread", "coint_z"} <= set(frame.columns)
    report = cointegration_report(primary, hedge, 60)
    assert report["samples"] > 60
    assert "latest_z" in report
    assert "returns_correlation" in report


def test_pair_backtest_runs_through_event_kernel() -> None:
    primary, hedge = pair_frames()
    result = pair_backtest(primary, hedge, window=60, entry_z=1.5, exit_z=0.3)
    assert result["ok"] is True
    assert result["bars"] > 60
    assert "sharpe" in result["metrics"]
    assert result["params"]["entry_z"] == 1.5


def test_cointegration_api_requires_auth() -> None:
    with TestClient(app) as client:
        assert client.get("/api/v1/research/cointegration").status_code in (200, 404)
        assert client.post("/api/v1/backtest/pair").status_code == 401
