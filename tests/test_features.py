from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from server.features import LookaheadError, compute_feature_set, feature_spec


def bars(rows: int = 80) -> pd.DataFrame:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    return pd.DataFrame(
        {
            "ts": pd.date_range(start, periods=rows, freq="1h", tz=UTC),
            "open": [100 + i * 0.1 for i in range(rows)],
            "high": [100.5 + i * 0.1 for i in range(rows)],
            "low": [99.5 + i * 0.1 for i in range(rows)],
            "close": [100 + i * 0.1 for i in range(rows)],
            "volume": [1000] * rows,
        }
    )


def test_feature_framework_no_lookahead_and_reproducible() -> None:
    frame = bars()
    first = compute_feature_set(frame, {"ema_fast": 10})
    second = compute_feature_set(frame, {"ema_fast": 10})
    assert first.manifest() == second.manifest()
    assert first.manifest()["params_hash"] == second.manifest()["params_hash"]
    assert "ret_1" in first.frame.columns
    assert "sma_20" in first.frame.columns

    last = first.last_ts
    visible = first.data_at(last, columns=["close", "ret_1"])
    assert len(visible) == len(frame)
    with pytest.raises(LookaheadError):
        first.data_at(last + timedelta(hours=1))

    midpoint = frame["ts"].iloc[40]
    partial = first.data_at(midpoint)
    assert len(partial) == 41
    assert partial["ts"].max() == midpoint


def test_feature_spec_exposes_params_and_guard() -> None:
    spec = feature_spec()
    assert spec["params"]["atr_period"] == 14
    assert "data_at" in spec["guard"]
    assert "rsi" in spec["columns"]
