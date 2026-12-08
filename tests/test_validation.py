from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from server import data as data_platform
from server.strategy import EmaCrossStrategy
from server.validation import (
    compare_signals,
    cost_stress_test,
    cv_leakage_compare,
    freeze_frame,
    frozen_manifest,
    isomorphism_check,
    log_oos_access,
    oos_access_log,
    parameter_sensitivity,
    purged_kfold_indices,
    split_is_oos,
    walk_forward,
)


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


def test_walk_forward_five_folds() -> None:
    frame = bars(1800)
    frame["ts"] = pd.date_range(datetime(2021, 1, 1, tzinfo=UTC), periods=1800, freq="D")
    result = walk_forward(
        frame,
        fast_grid=(5, 10),
        slow_grid=(20, 30),
        train_months=24,
        test_months=6,
    )
    assert result["fold_count"] >= 5
    assert result["ok"] is True
    assert all("params" in fold and "test_metrics" in fold for fold in result["folds"])
    assert result["mean_test_return_pct"] == result["mean_test_return_pct"]


def test_purged_kfold_and_leakage_comparison() -> None:
    folds = purged_kfold_indices(100, n_splits=5, purge=2, embargo=2)
    assert len(folds) == 5
    for fold in folds:
        assert set(fold["train_indices"]).isdisjoint(fold["test_indices"])
        assert len(fold["train_indices"]) < 80
    comparison = cv_leakage_compare(100, 5, 2, 2)
    assert comparison["overlap"] == 0
    assert comparison["leakage_free"] is True
    assert comparison["purged_train_size"] < comparison["naive_train_size"]


def test_cost_stress_test() -> None:
    frame = bars(600)
    result = cost_stress_test(
        frame,
        EmaCrossStrategy(fast=5, slow=20, qty=0.1),
        spread_multiplier=2.0,
        commission_multiplier=1.5,
    )
    assert result["spread_multiplier"] == 2.0
    assert result["stressed"]["costs"]["total"] >= result["baseline"]["costs"]["total"]
    assert isinstance(result["ok"], bool)
    assert "return_delta_pct" in result


def test_parameter_sensitivity_matrix_and_plateau() -> None:
    frame = bars(600)
    result = parameter_sensitivity(frame, base_fast=10, base_slow=30, neighborhood=0.2)
    assert len(result["fast_values"]) >= 2
    assert len(result["slow_values"]) >= 2
    assert len(result["cells"]) == len(result["fast_values"]) * len(result["slow_values"])
    assert result["heatmap"]
    assert result["best"]["total_return_pct"] >= min(
        cell["total_return_pct"] for cell in result["cells"]
    )
    assert 0 <= result["stable_pct"] <= 100
    assert "is_stable" in result


def test_split_freeze_and_oos_access_log(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(data_platform, "DATA_ROOT", tmp_path / "market")
    frame = bars(400)
    frame["ts"] = pd.date_range(datetime(2025, 1, 1, tzinfo=UTC), periods=400, freq="D")
    split = split_is_oos(frame, is_months=24, oos_months=6)
    assert split["is"]["rows"] > 0
    assert split["oos"]["rows"] > 0
    assert split["is"]["end"] < split["oos"]["start"]

    entry = freeze_frame(split["test"], "OOS-2026Q4", 7)
    assert entry["rows"] == split["oos"]["rows"]
    assert entry["sha256"]
    assert frozen_manifest()["frozen"][0]["name"] == "OOS-2026Q4"

    access = log_oos_access("OOS-2026Q4", "researcher", "final evaluation")
    assert access["name"] == "OOS-2026Q4"
    assert oos_access_log()[-1]["actor"] == "researcher"
