"""Validation utilities: live/backtest signal parity (T3.9)."""

from __future__ import annotations

import hashlib
import json
from contextlib import suppress
from pathlib import Path
from typing import Any

import pandas as pd

from . import data as data_platform
from .backtest_engine import BacktestEngine
from .costs import CostModel
from .features import compute_feature_set
from .performance import report_engine_result
from .strategy import Strategy, StrategyContext


def strategy_signals(frame: pd.DataFrame, strategy: Strategy) -> list[dict[str, Any]]:
    features = compute_feature_set(frame).frame
    signals: list[dict[str, Any]] = []
    for index, row in features.iterrows():
        context = StrategyContext(
            ts=str(row["ts"]),
            index=int(index),
            bar={
                "open": float(row["open"]),
                "high": float(row["high"]),
                "low": float(row["low"]),
                "close": float(row["close"]),
                "volume": float(row.get("volume", 0)),
            },
            position=0.0,
            entry=0.0,
            equity=100_000.0,
            features={
                key: float(value)
                for key, value in row.items()
                if key not in ("ts", "open", "high", "low", "close", "volume", "regime")
                and pd.notna(value)
            },
        )
        signal = strategy.on_bar(context)
        if signal:
            signals.append(
                {
                    "ts": context.ts,
                    "index": int(index),
                    "side": signal.side,
                    "qty": float(signal.qty),
                    "reason": signal.reason,
                }
            )
    return signals


def compare_signals(
    backtest_signals: list[dict[str, Any]],
    live_signals: list[dict[str, Any]],
    tolerance_pct: float = 1.0,
) -> dict[str, Any]:
    left = {item["ts"]: item for item in backtest_signals}
    right = {item["ts"]: item for item in live_signals}
    timestamps = sorted(set(left) | set(right))
    differences = []
    for ts in timestamps:
        a = left.get(ts)
        b = right.get(ts)
        if a is None or b is None:
            differences.append({"ts": ts, "backtest": a, "live": b, "type": "missing"})
            continue
        if (
            a.get("side") != b.get("side")
            or abs(float(a.get("qty", 0)) - float(b.get("qty", 0))) > 1e-9
        ):
            differences.append(
                {
                    "ts": ts,
                    "backtest": a,
                    "live": b,
                    "type": "mismatch",
                }
            )
    total = max(len(timestamps), 1)
    diff_pct = len(differences) / total * 100
    return {
        "ok": diff_pct <= tolerance_pct,
        "backtest_signals": len(backtest_signals),
        "live_signals": len(live_signals),
        "matched": len(timestamps) - len(differences),
        "differences": differences[:50],
        "difference_count": len(differences),
        "difference_pct": round(diff_pct, 4),
        "tolerance_pct": tolerance_pct,
    }


def isomorphism_check(
    backtest_frame: pd.DataFrame,
    live_frame: pd.DataFrame,
    strategy: Strategy,
    tolerance_pct: float = 1.0,
) -> dict[str, Any]:
    backtest_signals = strategy_signals(backtest_frame, strategy)
    live_signals = strategy_signals(live_frame, strategy)
    result = compare_signals(backtest_signals, live_signals, tolerance_pct)
    result["strategy"] = strategy.snapshot()
    result["backtest_rows"] = len(backtest_frame)
    result["live_rows"] = len(live_frame)
    return result


def _frozen_root() -> Path:
    return data_platform.DATA_ROOT / "frozen"


def split_is_oos(
    frame: pd.DataFrame,
    is_months: int = 24,
    oos_months: int = 6,
) -> dict[str, Any]:
    data = frame.copy()
    data["ts"] = pd.to_datetime(data["ts"], utc=True)
    data = data.sort_values("ts").reset_index(drop=True)
    if len(data) < 10:
        raise ValueError("数据不足以划分 IS/OOS")
    end = data["ts"].iloc[-1]
    cutoff = end - pd.DateOffset(months=oos_months)
    train = data[data["ts"] < cutoff].reset_index(drop=True)
    test = data[data["ts"] >= cutoff].reset_index(drop=True)
    if train.empty or test.empty:
        raise ValueError("IS/OOS 划分后为空")
    return {
        "is_months": is_months,
        "oos_months": oos_months,
        "cutoff": cutoff.isoformat(),
        "is": {
            "start": train["ts"].iloc[0].isoformat(),
            "end": train["ts"].iloc[-1].isoformat(),
            "rows": len(train),
        },
        "oos": {
            "start": test["ts"].iloc[0].isoformat(),
            "end": test["ts"].iloc[-1].isoformat(),
            "rows": len(test),
        },
        "train": train,
        "test": test,
    }


def freeze_frame(
    frame: pd.DataFrame,
    name: str,
    source_manifest_version: int = 0,
) -> dict[str, Any]:
    root = _frozen_root()
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{name}.parquet"
    data = frame.copy()
    data["ts"] = pd.to_datetime(data["ts"], utc=True)
    data = data.sort_values("ts").reset_index(drop=True)
    data.to_parquet(path, compression="zstd", index=False)
    entry = {
        "name": name,
        "path": str(path).replace("\\", "/"),
        "rows": len(data),
        "start": data["ts"].iloc[0].isoformat(),
        "end": data["ts"].iloc[-1].isoformat(),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "source_manifest_version": int(source_manifest_version),
        "frozen_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
    }
    manifest_path = root / "manifest.json"
    manifest: dict[str, Any] = {"frozen": []}
    if manifest_path.exists():
        with suppress(OSError, json.JSONDecodeError):
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["frozen"] = [item for item in manifest.get("frozen", []) if item.get("name") != name]
    manifest["frozen"].append(entry)
    manifest["updated_at"] = entry["frozen_at"]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return entry


def frozen_manifest() -> dict[str, Any]:
    path = _frozen_root() / "manifest.json"
    if not path.exists():
        return {"frozen": []}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"frozen": []}


def log_oos_access(name: str, actor: str, reason: str) -> dict[str, Any]:
    if not any(item.get("name") == name for item in frozen_manifest().get("frozen", [])):
        raise KeyError(f"frozen dataset not found: {name}")
    root = _frozen_root()
    root.mkdir(parents=True, exist_ok=True)
    entry = {
        "name": name,
        "actor": actor,
        "reason": reason,
        "ts": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
    }
    with (root / "oos_access.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def oos_access_log() -> list[dict[str, Any]]:
    path = _frozen_root() / "oos_access.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def run_frame_strategy(
    frame: pd.DataFrame,
    strategy: Strategy,
    initial_equity: float = 100_000.0,
    cost_model: CostModel | None = None,
) -> dict[str, Any]:
    features = compute_feature_set(frame).frame
    engine = BacktestEngine(
        frame,
        initial_equity=initial_equity,
        cost_model=cost_model or CostModel(),
        features=features,
    )

    def signal_fn(context: dict[str, Any]) -> dict[str, Any] | None:
        signal = strategy.on_bar(
            StrategyContext(
                ts=context["ts"],
                index=context["index"],
                bar=context["bar"],
                position=context["position"],
                entry=context["entry"],
                equity=context["equity"],
                features=context.get("features", {}),
            )
        )
        return signal.as_dict() if signal else None

    result = engine.run(signal_fn)
    return report_engine_result(result, initial_equity)


def purged_kfold_indices(
    n_samples: int,
    n_splits: int = 5,
    purge: int = 0,
    embargo: int = 0,
) -> list[dict[str, Any]]:
    if n_samples < n_splits * 2:
        raise ValueError("样本不足")
    fold_size = n_samples // n_splits
    folds: list[dict[str, Any]] = []
    for fold in range(n_splits):
        test_start = fold * fold_size
        test_end = n_samples if fold == n_splits - 1 else (fold + 1) * fold_size
        purge_start = max(0, test_start - max(0, purge))
        embargo_end = min(n_samples, test_end + max(0, embargo))
        train = [index for index in range(n_samples) if index < purge_start or index >= embargo_end]
        folds.append(
            {
                "fold": fold + 1,
                "test_start": test_start,
                "test_end": test_end,
                "purge_start": purge_start,
                "embargo_end": embargo_end,
                "train_indices": train,
                "test_indices": list(range(test_start, test_end)),
                "purge": purge,
                "embargo": embargo,
            }
        )
    return folds


def cv_leakage_compare(
    n_samples: int,
    n_splits: int = 5,
    purge: int = 0,
    embargo: int = 0,
) -> dict[str, Any]:
    naive_size = n_samples - n_samples // n_splits
    folds = purged_kfold_indices(n_samples, n_splits, purge, embargo)
    overlap = sum(
        1 for fold in folds for index in fold["test_indices"] if index in set(fold["train_indices"])
    )
    purged_size = round(sum(len(fold["train_indices"]) for fold in folds) / len(folds), 2)
    return {
        "n_samples": n_samples,
        "n_splits": n_splits,
        "naive_train_size": naive_size,
        "purged_train_size": purged_size,
        "purge": purge,
        "embargo": embargo,
        "overlap": overlap,
        "leakage_free": overlap == 0,
        "folds": [
            {
                "fold": fold["fold"],
                "test_start": fold["test_start"],
                "test_end": fold["test_end"],
                "train_size": len(fold["train_indices"]),
            }
            for fold in folds
        ],
    }


def cost_stress_test(
    frame: pd.DataFrame,
    strategy: Strategy,
    spread_multiplier: float = 2.0,
    commission_multiplier: float = 1.5,
    slippage_multiplier: float = 1.0,
    initial_equity: float = 100_000.0,
) -> dict[str, Any]:
    baseline_model = CostModel()
    stressed_model = CostModel(
        commission_per_lot_round_trip=baseline_model.commission_per_lot_round_trip
        * commission_multiplier,
        slippage_pips=baseline_model.slippage_pips * slippage_multiplier,
        spread_multiplier=spread_multiplier,
    )
    baseline = run_frame_strategy(frame, strategy, initial_equity, baseline_model)
    stressed = run_frame_strategy(frame, strategy, initial_equity, stressed_model)
    baseline_ret = baseline["metrics"]["total_return_pct"]
    stressed_ret = stressed["metrics"]["total_return_pct"]
    return {
        "ok": stressed_ret > 0,
        "spread_multiplier": spread_multiplier,
        "commission_multiplier": commission_multiplier,
        "slippage_multiplier": slippage_multiplier,
        "baseline": baseline,
        "stressed": stressed,
        "return_delta_pct": round(stressed_ret - baseline_ret, 3),
    }


def parameter_sensitivity(
    frame: pd.DataFrame,
    base_fast: int = 20,
    base_slow: int = 50,
    neighborhood: float = 0.2,
    initial_equity: float = 100_000.0,
) -> dict[str, Any]:
    from .strategy import EmaCrossStrategy

    fast_values = sorted(
        {
            max(2, int(round(base_fast * (1 - neighborhood)))),
            base_fast,
            max(2, int(round(base_fast * (1 + neighborhood)))),
        }
    )
    slow_values = sorted(
        {
            max(3, int(round(base_slow * (1 - neighborhood)))),
            base_slow,
            max(3, int(round(base_slow * (1 + neighborhood)))),
        }
    )
    cells: list[dict[str, Any]] = []
    for fast in fast_values:
        for slow in slow_values:
            if fast >= slow:
                continue
            report = run_frame_strategy(
                frame,
                EmaCrossStrategy(fast=fast, slow=slow, qty=0.1),
                initial_equity,
            )
            cells.append(
                {
                    "fast": fast,
                    "slow": slow,
                    "total_return_pct": report["metrics"]["total_return_pct"],
                    "sharpe": report["metrics"]["sharpe"],
                    "max_drawdown_pct": report["metrics"]["max_drawdown_pct"],
                }
            )
    if not cells:
        raise ValueError("参数网格为空")
    best = max(cells, key=lambda item: item["total_return_pct"])
    threshold = best["total_return_pct"] - abs(best["total_return_pct"]) * 0.2
    stable = [item for item in cells if item["total_return_pct"] >= threshold]
    heatmap = [
        [
            next(
                (
                    item["total_return_pct"]
                    for item in cells
                    if item["fast"] == fast and item["slow"] == slow
                ),
                None,
            )
            for slow in slow_values
        ]
        for fast in fast_values
    ]
    return {
        "ok": True,
        "fast_values": fast_values,
        "slow_values": slow_values,
        "cells": cells,
        "heatmap": heatmap,
        "best": best,
        "stable_cells": len(stable),
        "stable_pct": round(len(stable) / len(cells) * 100, 2),
        "is_stable": len(stable) >= 3,
        "neighborhood": neighborhood,
    }


def walk_forward(
    frame: pd.DataFrame,
    fast_grid: tuple[int, ...] = (10, 20),
    slow_grid: tuple[int, ...] = (30, 50),
    train_months: int = 24,
    test_months: int = 6,
    initial_equity: float = 100_000.0,
) -> dict[str, Any]:
    from .strategy import EmaCrossStrategy

    data = frame.copy()
    data["ts"] = pd.to_datetime(data["ts"], utc=True)
    data = data.sort_values("ts").reset_index(drop=True)
    start = data["ts"].iloc[0]
    end = data["ts"].iloc[-1]
    folds: list[dict[str, Any]] = []
    fold = 0
    while True:
        test_start = start + pd.DateOffset(months=train_months + fold * test_months)
        test_end = test_start + pd.DateOffset(months=test_months)
        if test_start >= end:
            break
        train_start = test_start - pd.DateOffset(months=train_months)
        train = data[(data["ts"] >= train_start) & (data["ts"] < test_start)]
        test = data[(data["ts"] >= test_start) & (data["ts"] < test_end)]
        if len(train) < 30 or len(test) < 5:
            break
        best_params = None
        best_metric = float("-inf")
        for fast in fast_grid:
            for slow in slow_grid:
                if fast >= slow:
                    continue
                report = run_frame_strategy(
                    train, EmaCrossStrategy(fast=fast, slow=slow, qty=0.1), initial_equity
                )
                metric = float(report["metrics"]["total_return_pct"])
                if metric > best_metric:
                    best_metric = metric
                    best_params = {"fast": fast, "slow": slow}
        if not best_params:
            break
        test_report = run_frame_strategy(
            test,
            EmaCrossStrategy(fast=best_params["fast"], slow=best_params["slow"], qty=0.1),
            initial_equity,
        )
        folds.append(
            {
                "fold": fold + 1,
                "train_start": train["ts"].iloc[0].isoformat(),
                "train_end": train["ts"].iloc[-1].isoformat(),
                "test_start": test["ts"].iloc[0].isoformat(),
                "test_end": test["ts"].iloc[-1].isoformat(),
                "params": best_params,
                "train_metric": round(best_metric, 3),
                "test_metrics": test_report["metrics"],
                "test_costs": test_report["costs"],
            }
        )
        fold += 1
    returns = [item["test_metrics"]["total_return_pct"] for item in folds]
    return {
        "ok": len(folds) >= 5,
        "folds": folds,
        "fold_count": len(folds),
        "mean_test_return_pct": round(sum(returns) / len(returns), 3) if returns else 0.0,
        "positive_folds": sum(1 for value in returns if value > 0),
        "params": {"fast_grid": list(fast_grid), "slow_grid": list(slow_grid)},
        "train_months": train_months,
        "test_months": test_months,
    }
