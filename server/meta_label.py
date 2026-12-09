"""ML meta-labeling with purge/embargo and leakage checks (T12.4).

The primary strategy produces candidate signals. The meta-label is whether the
forward move over ``horizon`` bars agrees with the signal direction. Features are
taken only from the signal bar; labels use future bars. LightGBM is used when
installed, otherwise a deterministic logistic-regression fallback is used.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from .features import compute_feature_set
from .strategy import STRATEGIES, StrategyContext
from .validation import purged_kfold_indices

FEATURE_COLUMNS = (
    "ret_1",
    "atr_pct",
    "adx",
    "rsi",
    "spread_z",
    "tick_imbalance",
    "trade_frequency",
    "vol_percentile",
    "trend_strength",
    "dxy_proxy_ret",
    "usd_beta_60",
    "corr_eurusd_20",
    "bb_width",
    "ema_gap",
    "donchian_pos",
)


class LogisticMetaModel:
    """Small deterministic logistic regression used when LightGBM is absent."""

    def __init__(self, l2: float = 0.1, iterations: int = 500, learning_rate: float = 0.2):
        self.l2 = l2
        self.iterations = iterations
        self.learning_rate = learning_rate
        self.mean: np.ndarray | None = None
        self.scale: np.ndarray | None = None
        self.coef: np.ndarray | None = None

    def fit(self, features: np.ndarray, labels: np.ndarray) -> LogisticMetaModel:
        self.mean = features.mean(axis=0)
        self.scale = features.std(axis=0)
        self.scale[self.scale == 0] = 1.0
        x = (features - self.mean) / self.scale
        x = np.hstack([x, np.ones((len(x), 1))])
        weights = np.zeros(x.shape[1])
        for _ in range(self.iterations):
            logits = np.clip(x @ weights, -30, 30)
            pred = 1 / (1 + np.exp(-logits))
            gradient = x.T @ (pred - labels) / len(labels)
            gradient[:-1] += self.l2 * weights[:-1]
            weights -= self.learning_rate * gradient
        self.coef = weights
        return self

    def predict_proba(self, features: np.ndarray) -> np.ndarray:
        if self.mean is None or self.scale is None or self.coef is None:
            raise RuntimeError("model not fitted")
        x = (features - self.mean) / self.scale
        x = np.hstack([x, np.ones((len(x), 1))])
        logits = np.clip(x @ self.coef, -30, 30)
        return 1 / (1 + np.exp(-logits))

    def importance(self) -> list[dict[str, Any]]:
        if self.coef is None:
            return []
        pairs = sorted(
            zip(FEATURE_COLUMNS, np.abs(self.coef[:-1]), strict=False),
            key=lambda item: item[1],
            reverse=True,
        )
        return [{"feature": name, "weight": round(float(value), 4)} for name, value in pairs]


def _make_model() -> tuple[Any, str]:
    try:
        from lightgbm import LGBMClassifier

        return (
            LGBMClassifier(
                n_estimators=60,
                max_depth=3,
                learning_rate=0.05,
                subsample=0.9,
                verbosity=-1,
            ),
            "lightgbm",
        )
    except ImportError:
        return LogisticMetaModel(), "logistic_fallback"


def _auc(labels: np.ndarray, scores: np.ndarray) -> float:
    positives = int(labels.sum())
    negatives = len(labels) - positives
    if positives == 0 or negatives == 0:
        return 0.5
    order = np.argsort(scores)
    ranks = np.empty(len(scores), dtype=float)
    ranks[order] = np.arange(1, len(scores) + 1)
    return float(
        (ranks[labels == 1].sum() - positives * (positives + 1) / 2) / (positives * negatives)
    )


def _metrics(labels: np.ndarray, scores: np.ndarray, threshold: float) -> dict[str, Any]:
    pred = scores >= threshold
    tp = int(((pred == 1) & (labels == 1)).sum())
    fp = int(((pred == 1) & (labels == 0)).sum())
    fn = int(((pred == 0) & (labels == 1)).sum())
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    accuracy = float((pred == labels).mean()) if len(labels) else 0.0
    return {
        "samples": len(labels),
        "positives": int(labels.sum()),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "accuracy": round(accuracy, 4),
        "auc": round(_auc(labels, scores), 4),
        "selected": int(pred.sum()),
    }


def _feature_row(row: dict[str, Any]) -> dict[str, float] | None:
    close = float(row.get("close", 0) or 0)
    atr = float(row.get("atr", 0) or 0)
    bb_mid = float(row.get("bb_mid", 0) or 0)
    bb_upper = float(row.get("bb_upper", 0) or 0)
    bb_lower = float(row.get("bb_lower", 0) or 0)
    donchian_upper = float(row.get("donchian_upper", 0) or 0)
    donchian_lower = float(row.get("donchian_lower", 0) or 0)
    fast = float(row.get("ema_fast", 0) or 0)
    slow = float(row.get("ema_slow", 0) or 0)
    span = donchian_upper - donchian_lower
    values = {
        "ret_1": float(row.get("ret_1", 0) or 0),
        "atr_pct": atr / close if close else 0.0,
        "adx": float(row.get("adx", 0) or 0),
        "rsi": float(row.get("rsi", 50) or 50),
        "spread_z": float(row.get("spread_z", 0) or 0),
        "tick_imbalance": float(row.get("tick_imbalance", 0) or 0),
        "trade_frequency": float(row.get("trade_frequency", 1) or 1),
        "vol_percentile": float(row.get("vol_percentile", 0.5) or 0.5),
        "trend_strength": float(row.get("trend_strength", 0) or 0),
        "dxy_proxy_ret": float(row.get("dxy_proxy_ret", 0) or 0),
        "usd_beta_60": float(row.get("usd_beta_60", 0) or 0),
        "corr_eurusd_20": float(row.get("corr_eurusd_20", 0) or 0),
        "bb_width": (bb_upper - bb_lower) / bb_mid if bb_mid else 0.0,
        "ema_gap": (fast - slow) / close if close else 0.0,
        "donchian_pos": (close - donchian_lower) / span if span else 0.5,
    }
    if any(not np.isfinite(value) for value in values.values()):
        return None
    return values


def build_meta_dataset(
    frame: pd.DataFrame,
    strategy_key: str = "s1_trend_breakout",
    horizon: int = 10,
) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]], pd.DataFrame]:
    if strategy_key not in STRATEGIES:
        raise ValueError(f"未知策略：{strategy_key}")
    if horizon < 1:
        raise ValueError("horizon 必须大于 0")
    features = compute_feature_set(frame).frame
    strategy = STRATEGIES[strategy_key]()
    rows: list[dict[str, Any]] = []
    labels: list[int] = []
    meta: list[dict[str, Any]] = []
    next_allowed = 30 + horizon
    for index in range(30, len(frame) - horizon):
        if index < next_allowed:
            continue
        row = features.iloc[index].to_dict()
        context = StrategyContext(
            ts=str(row["ts"]),
            index=index,
            bar=frame.iloc[index].to_dict(),
            position=0.0,
            entry=float(row["close"]),
            equity=100_000.0,
            features=row,
        )
        signal = strategy.on_bar(context)
        if signal is None:
            continue
        direction = 1 if signal.side == "buy" else -1
        entry = float(row["close"])
        exit_price = float(features.iloc[index + horizon]["close"])
        forward = (exit_price - entry) / entry if entry else 0.0
        label = int(direction * forward > 0)
        feature_row = _feature_row(row)
        if feature_row is None:
            continue
        rows.append(feature_row)
        labels.append(label)
        meta.append(
            {
                "feature_index": index,
                "label_index": index + horizon,
                "ts": str(row["ts"]),
                "side": signal.side,
                "forward_return": round(forward, 6),
            }
        )
        next_allowed = index + horizon
    if not rows:
        raise ValueError("没有可用的元标签样本")
    return (
        np.asarray([[row[name] for name in FEATURE_COLUMNS] for row in rows], dtype=float),
        np.asarray(labels, dtype=int),
        meta,
        features,
    )


def run_meta_label(
    frame: pd.DataFrame,
    strategy_key: str = "s1_trend_breakout",
    horizon: int = 10,
    folds: int = 5,
    threshold: float = 0.55,
    embargo: int = 2,
) -> dict[str, Any]:
    features, labels, meta, _ = build_meta_dataset(frame, strategy_key, horizon)
    if len(labels) < max(20, folds * 2):
        raise ValueError("元标签样本不足")
    purge = int(horizon)
    splits = purged_kfold_indices(len(labels), folds, purge, embargo)
    predictions: list[float] = []
    truth: list[int] = []
    fold_metrics: list[dict[str, Any]] = []
    overlap = 0
    for split in splits:
        train_idx = np.asarray(split["train_indices"], dtype=int)
        test_idx = np.asarray(split["test_indices"], dtype=int)
        overlap += len(set(train_idx.tolist()) & set(test_idx.tolist()))
        if len(train_idx) < 5 or len(test_idx) < 1:
            continue
        model, backend = _make_model()
        model.fit(features[train_idx], labels[train_idx])
        scores = np.asarray(model.predict_proba(features[test_idx])).reshape(-1)
        metrics = _metrics(labels[test_idx], scores, threshold)
        metrics.update({"fold": split["fold"], "backend": backend})
        fold_metrics.append(metrics)
        predictions.extend(scores.tolist())
        truth.extend(labels[test_idx].tolist())
    if not fold_metrics:
        raise ValueError("没有有效的交叉验证折")
    labels_arr = np.asarray(truth, dtype=int)
    scores_arr = np.asarray(predictions, dtype=float)
    oos = _metrics(labels_arr, scores_arr, threshold)
    fold_precision = [item["precision"] for item in fold_metrics]
    consistency = (
        abs(fold_precision[-1] - float(np.mean(fold_precision[:-1]))) <= 0.3
        if len(fold_precision) >= 3
        else True
    )
    label_after_feature = all(item["label_index"] > item["feature_index"] for item in meta)
    leakage_ok = overlap == 0 and purge >= horizon and label_after_feature
    model, backend = _make_model()
    model.fit(features, labels)
    importance = model.importance() if hasattr(model, "importance") else []
    return {
        "ok": leakage_ok and consistency,
        "strategy": strategy_key,
        "backend": backend,
        "samples": len(labels),
        "positives": int(labels.sum()),
        "horizon": horizon,
        "purge": purge,
        "embargo": embargo,
        "threshold": threshold,
        "folds": fold_metrics,
        "oos": oos,
        "oos_consistency": consistency,
        "leakage": {
            "ok": leakage_ok,
            "train_test_overlap": overlap,
            "purge_bars": purge,
            "label_after_feature": label_after_feature,
        },
        "importance": importance[:10],
    }
