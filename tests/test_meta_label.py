from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
from fastapi.testclient import TestClient

from server.main import app
from server.meta_label import build_meta_dataset, run_meta_label


def bars(rows: int = 900) -> pd.DataFrame:
    start = datetime(2026, 1, 1, tzinfo=UTC)
    close = [100 + i * 0.05 + (i % 40) * 0.6 for i in range(rows)]
    return pd.DataFrame(
        {
            "ts": pd.date_range(start, periods=rows, freq="1h", tz=UTC),
            "open": close,
            "high": [value + 0.4 for value in close],
            "low": [value - 0.4 for value in close],
            "close": close,
            "volume": [100] * rows,
            "spread": [0.2] * rows,
        }
    )


def test_meta_label_purged_cv_and_leakage_checks() -> None:
    result = run_meta_label(
        bars(), "s1_trend_breakout", horizon=5, folds=3, threshold=0.55, embargo=2
    )
    assert result["samples"] > 20
    assert result["leakage"]["ok"] is True
    assert result["leakage"]["train_test_overlap"] == 0
    assert result["leakage"]["purge_bars"] == 5
    assert len(result["folds"]) >= 2
    assert result["oos"]["samples"] > 0
    assert result["backend"] in {"logistic_fallback", "lightgbm"}
    assert isinstance(result["oos_consistency"], bool)


def test_meta_dataset_labels_use_future_bars_only() -> None:
    features, labels, meta, _ = build_meta_dataset(bars(), "s1_trend_breakout", horizon=5)
    assert len(features) == len(labels) == len(meta)
    assert set(labels).issubset({0, 1})
    for item in meta:
        assert item["label_index"] > item["feature_index"]
        assert item["label_index"] - item["feature_index"] == 5


def test_meta_label_rejects_unknown_strategy_and_api_requires_auth() -> None:
    try:
        run_meta_label(bars(300), "unknown", 5, 3)
    except ValueError as exc:
        assert "未知策略" in str(exc)
    else:
        raise AssertionError("unknown strategy accepted")
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/research/meta-label",
            json={"strategy": "s1_trend_breakout", "horizon": 5},
        )
        assert response.status_code == 401
