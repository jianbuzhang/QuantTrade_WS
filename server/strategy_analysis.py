"""S1 parameter/regime analysis and multi-symbol parameter grouping (T5.3/T5.7)."""

from __future__ import annotations

from typing import Any

import pandas as pd

from .backtest_engine import BacktestEngine
from .costs import CostModel
from .features import compute_feature_set
from .performance import report_engine_result
from .strategy import S1TrendBreakout, Strategy, StrategyContext


def _run(frame: pd.DataFrame, strategy: Strategy, initial_equity: float = 100_000.0):
    features = compute_feature_set(frame).frame
    engine = BacktestEngine(
        frame,
        initial_equity=initial_equity,
        cost_model=CostModel(),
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
    return result, features


def _bucket(trades: list[dict[str, Any]], features: pd.DataFrame, key: str) -> dict[str, Any]:
    regime_by_ts = dict(zip(features["ts"].astype(str), features["regime"], strict=False))
    buckets: dict[str, list[float]] = {}
    for trade in trades:
        if key == "regime":
            label = regime_by_ts.get(str(pd.Timestamp(trade["ts"]))) or regime_by_ts.get(
                str(trade["ts"])
            )
        else:
            label = str(pd.Timestamp(trade["ts"]).year)
        label = label or "unknown"
        buckets.setdefault(str(label), []).append(float(trade.get("realized", 0)))
    return {
        label: {
            "trades": len(values),
            "realized": round(sum(values), 2),
            "win_rate_pct": round(sum(1 for value in values if value > 0) / len(values) * 100, 2),
        }
        for label, values in buckets.items()
    }


def s1_regime_analysis(
    frame: pd.DataFrame,
    donchian_grid: tuple[int, ...] = (44, 55, 66),
    adx_grid: tuple[float, ...] = (16, 20, 24),
    atr_grid: tuple[float, ...] = (1.2, 1.5, 1.8),
) -> dict[str, Any]:
    result, features = _run(frame, S1TrendBreakout())
    report = report_engine_result(result, 100_000)
    grid: list[dict[str, Any]] = []
    for donchian in donchian_grid:
        for adx in adx_grid:
            for atr in atr_grid:
                strategy = S1TrendBreakout(
                    donchian_period=donchian,
                    adx_threshold=adx,
                    atr_multiple=atr,
                )
                run_result, _ = _run(frame, strategy)
                run_report = report_engine_result(run_result, 100_000)
                grid.append(
                    {
                        "params": {
                            "donchian_period": donchian,
                            "adx_threshold": adx,
                            "atr_multiple": atr,
                        },
                        "total_return_pct": run_report["metrics"]["total_return_pct"],
                        "sharpe": run_report["metrics"]["sharpe"],
                        "max_drawdown_pct": run_report["metrics"]["max_drawdown_pct"],
                    }
                )
    best = max(grid, key=lambda item: item["total_return_pct"]) if grid else None
    return {
        "ok": True,
        "metrics": report["metrics"],
        "regimes": _bucket(result.trades, features, "regime"),
        "years": _bucket(result.trades, features, "year"),
        "grid": grid,
        "best": best,
        "grid_size": len(grid),
    }


def multi_symbol_parameter_groups(
    frames: dict[str, pd.DataFrame],
    grid: dict[str, tuple[Any, ...]] | None = None,
    initial_equity: float = 100_000.0,
) -> dict[str, Any]:
    grid = grid or {"fast": (5, 10), "slow": (20, 30)}
    results: dict[str, Any] = {}
    groups: dict[str, list[str]] = {"gold": [], "fx": []}
    for symbol, frame in frames.items():
        best = None
        best_metric = float("-inf")
        for fast in grid["fast"]:
            for slow in grid["slow"]:
                if fast >= slow:
                    continue
                from .strategy import EmaCrossStrategy

                run_result, _ = _run(frame, EmaCrossStrategy(int(fast), int(slow)), initial_equity)
                report = report_engine_result(run_result, initial_equity)
                metric = report["metrics"]["total_return_pct"]
                if metric > best_metric:
                    best_metric = metric
                    best = {
                        "params": {"fast": fast, "slow": slow},
                        "total_return_pct": metric,
                        "sharpe": report["metrics"]["sharpe"],
                        "max_drawdown_pct": report["metrics"]["max_drawdown_pct"],
                    }
        results[symbol.upper()] = {"best": best, "rows": len(frame)}
        group = "gold" if symbol.upper() == "XAUUSD" else "fx"
        groups[group].append(symbol.upper())

    def _recommend(symbols: list[str]) -> dict[str, Any]:
        keys = [
            tuple(sorted(results[symbol]["best"]["params"].items()))
            for symbol in symbols
            if results[symbol]["best"]
        ]
        if not keys:
            return {"params": {}, "rationale": "无可用结果"}
        winner = max(set(keys), key=keys.count)
        return {
            "params": dict(winner),
            "rationale": (
                "黄金与外汇分开标定：黄金波动/点差结构与货币对不同，"
                "禁止一套参数通吃；每组独立回测后取组内共识参数。"
            ),
            "symbols": symbols,
        }

    groups_detail = {name: _recommend(values) for name, values in groups.items() if values}
    return {
        "ok": bool(results),
        "symbols": results,
        "groups": groups,
        "group_details": groups_detail,
        "group_count": sum(1 for values in groups.values() if values),
    }
