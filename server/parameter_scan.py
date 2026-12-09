"""Parameter grid scan with heatmap and top-N results (T3.7).

The scan reuses the event-driven ``BacktestEngine`` instead of a separate
vectorized engine, so selected rows are directly comparable with normal
backtests. Features are computed once and reused for every parameter set.
"""

from __future__ import annotations

import itertools
import time
from typing import Any

import pandas as pd

from .backtest_engine import BacktestEngine
from .costs import CostModel
from .features import compute_feature_set
from .performance import report_engine_result
from .strategy import STRATEGIES, Strategy, StrategyContext

MAX_COMBINATIONS = 200


def _signal_fn(strategy: Strategy):
    def callback(context: dict[str, Any]) -> dict[str, Any] | None:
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

    return callback


def _expand_grid(grid: dict[str, list[Any]]) -> list[dict[str, Any]]:
    if not grid:
        raise ValueError("grid 不能为空")
    keys = sorted(grid)
    values = []
    for key in keys:
        items = list(dict.fromkeys(grid[key]))
        if not items:
            raise ValueError(f"参数 {key} 的取值不能为空")
        values.append(items)
    combinations = [dict(zip(keys, combo, strict=True)) for combo in itertools.product(*values)]
    if len(combinations) > MAX_COMBINATIONS:
        raise ValueError(f"参数组合 {len(combinations)} 超过上限 {MAX_COMBINATIONS}")
    return combinations


def scan_parameters(
    frame: pd.DataFrame,
    strategy_key: str = "s1_trend_breakout",
    grid: dict[str, list[Any]] | None = None,
    initial_equity: float = 100_000.0,
    top_n: int = 10,
) -> dict[str, Any]:
    if strategy_key not in STRATEGIES:
        raise ValueError(f"未知策略：{strategy_key}")
    grid = grid or {
        "donchian_period": [44, 55, 66],
        "adx_threshold": [16, 20, 24],
        "atr_multiple": [1.2, 1.5, 1.8],
    }
    combos = _expand_grid(grid)
    features = compute_feature_set(frame).frame
    started = time.perf_counter()
    rows: list[dict[str, Any]] = []
    for params in combos:
        strategy = STRATEGIES[strategy_key](**params)
        engine = BacktestEngine(
            frame,
            initial_equity=initial_equity,
            cost_model=CostModel(),
            features=features,
        )
        result = engine.run(_signal_fn(strategy))
        report = report_engine_result(result, initial_equity)
        metrics = report["metrics"]
        rows.append(
            {
                "params": params,
                "total_return_pct": metrics["total_return_pct"],
                "sharpe": metrics["sharpe"],
                "max_drawdown_pct": metrics["max_drawdown_pct"],
                "profit_factor": metrics["profit_factor"],
                "trades": len(result.trades),
                "total_cost": report["costs"]["total"],
            }
        )
    elapsed = round(time.perf_counter() - started, 3)
    ranked = sorted(
        rows,
        key=lambda item: (item["sharpe"], item["total_return_pct"]),
        reverse=True,
    )
    best = ranked[0] if ranked else None
    rerun = None
    consistent = False
    if best:
        strategy = STRATEGIES[strategy_key](**best["params"])
        engine = BacktestEngine(
            frame,
            initial_equity=initial_equity,
            cost_model=CostModel(),
            features=features,
        )
        rerun_report = report_engine_result(engine.run(_signal_fn(strategy)), initial_equity)
        rerun = rerun_report["metrics"]["total_return_pct"]
        consistent = abs(float(rerun) - float(best["total_return_pct"])) < 1e-9
    keys = sorted(grid)
    heatmap = None
    if len(keys) >= 2:
        x_key, y_key = keys[0], keys[1]
        x_values = list(dict.fromkeys(grid[x_key]))
        y_values = list(dict.fromkeys(grid[y_key]))
        lookup = {
            (row["params"][x_key], row["params"][y_key]): row["total_return_pct"] for row in rows
        }
        heatmap = {
            "x_key": x_key,
            "y_key": y_key,
            "x_values": x_values,
            "y_values": y_values,
            "matrix": [[lookup.get((x, y), 0.0) for x in x_values] for y in y_values],
        }
    return {
        "ok": bool(rows) and consistent,
        "strategy": strategy_key,
        "bars": len(frame),
        "combinations": len(rows),
        "elapsed_seconds": elapsed,
        "top_n": top_n,
        "top": ranked[: max(1, int(top_n))],
        "best": best,
        "heatmap": heatmap,
        "consistency": {"rerun": rerun, "consistent": consistent},
    }
