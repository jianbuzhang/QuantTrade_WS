from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from server.features import LookaheadError, compute_feature_set, feature_spec


def bars(rows: int = 80) -> pd.DataFrame:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    close = [100 + math.sin(i / 3) * 2 + i * 0.02 for i in range(rows)]
    return pd.DataFrame(
        {
            "ts": pd.date_range(start, periods=rows, freq="1h", tz=UTC),
            "open": close,
            "high": [value + 0.5 for value in close],
            "low": [value - 0.5 for value in close],
            "close": close,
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


def test_basic_technical_features() -> None:
    frame = bars(120)
    features = compute_feature_set(frame)
    data = features.frame
    assert data["ema_fast"].iloc[-1] > 0
    assert data["atr"].iloc[-1] > 0
    assert 0 <= data["adx"].iloc[-1] <= 100
    assert 0 <= data["rsi"].iloc[-1] <= 100
    assert data["donchian_upper"].iloc[25] == frame["high"].iloc[5:25].max()
    assert data["donchian_lower"].iloc[25] == frame["low"].iloc[5:25].min()
    assert data["bb_upper"].iloc[-1] >= data["bb_mid"].iloc[-1] >= data["bb_lower"].iloc[-1]


def test_microstructure_features_bounds_and_missing_policy() -> None:
    frame = bars(120)
    frame["spread"] = [0.2 + (i % 7) * 0.01 for i in range(len(frame))]
    frame["volume"] = [1000 + i % 13 for i in range(len(frame))]
    data = compute_feature_set(frame).frame
    assert {"spread_z", "tick_imbalance", "trade_frequency"} <= set(data.columns)
    assert data["spread_z"].notna().all()
    assert data["tick_imbalance"].dropna().between(-1, 1).all()
    assert (data["trade_frequency"].dropna() > 0).all()
    # Missing spread -> neutral z-score, explicit missing-value policy.
    frame.loc[0, "spread"] = None
    missing = compute_feature_set(frame).frame
    assert missing["spread_z"].iloc[0] == 0.0


def test_cross_asset_and_regime_features() -> None:
    frame = bars(160)
    context = bars(160)
    context["close"] = context["close"] * 0.9
    context["open"] = context["close"]
    context["high"] = context["close"] + 0.5
    context["low"] = context["close"] - 0.5
    features = compute_feature_set(frame, context={"EURUSD": context})
    data = features.frame
    assert {
        "dxy_proxy_ret",
        "usd_beta_60",
        "corr_eurusd_20",
        "vol_percentile",
        "trend_strength",
        "regime",
    } <= set(data.columns)
    assert data["corr_eurusd_20"].dropna().between(-1, 1).all()
    assert set(data["regime"].unique()) <= {"trending", "ranging", "high_vol"}
    assert data["dxy_proxy_ret"].abs().sum() > 0
    no_context = compute_feature_set(frame).frame
    assert no_context["dxy_proxy_ret"].abs().sum() == 0


def test_ema_matches_manual_recursion() -> None:
    frame = bars(20)
    frame["close"] = list(range(1, 21))
    frame["high"] = frame["close"] + 0.5
    frame["low"] = frame["close"] - 0.5
    features = compute_feature_set(frame, {"ema_fast": 2, "ema_slow": 3})
    first = 1.0
    second = (2 / 3) * 2 + (1 / 3) * 1
    third = (2 / 3) * 3 + (1 / 3) * second
    assert round(features.frame["ema_fast"].iloc[0], 6) == 1.0
    assert round(features.frame["ema_fast"].iloc[1], 6) == round(second, 6)
    assert round(features.frame["ema_fast"].iloc[2], 6) == round(third, 6)
    assert first != second
