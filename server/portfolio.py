"""Portfolio initial test: combined equity, correlation and risk budget (T5.8)."""

from __future__ import annotations

from typing import Any

import pandas as pd

from .performance import performance_report, report_engine_result
from .strategy import S1TrendBreakout, S2LondonORB, S3MeanReversion, Strategy
from .strategy_analysis import _run

DEFAULT_STRATEGIES: dict[str, Any] = {
    "s1": S1TrendBreakout,
    "s2": S2LondonORB,
    "s3": S3MeanReversion,
}


def _strategy_curve(
    frame: pd.DataFrame, strategy: Strategy, initial_equity: float
) -> dict[str, Any]:
    result, _ = _run(frame, strategy, initial_equity)
    report = report_engine_result(result, initial_equity)
    return {
        "equity_curve": result.equity_curve,
        "trades": result.trades,
        "metrics": report["metrics"],
        "costs": report["costs"],
    }


def _returns(curve: list[dict[str, Any]]) -> pd.Series:
    frame = pd.DataFrame(curve)
    frame["ts"] = pd.to_datetime(frame["ts"], utc=True)
    frame = frame.sort_values("ts")
    return frame.set_index("ts")["equity"].astype(float).pct_change().dropna()


def correlation_matrix(series: dict[str, pd.Series]) -> dict[str, Any]:
    frame = pd.DataFrame(series).dropna()
    if frame.empty:
        return {"columns": list(series), "matrix": []}
    corr = frame.corr().fillna(0.0)
    return {
        "columns": list(corr.columns),
        "matrix": [[round(float(value), 3) for value in row] for row in corr.to_numpy()],
    }


def portfolio_report(
    frame: pd.DataFrame,
    strategies: dict[str, type[Strategy]] | None = None,
    weights: dict[str, float] | None = None,
    initial_equity: float = 100_000.0,
) -> dict[str, Any]:
    factories = strategies or DEFAULT_STRATEGIES
    names = list(factories)
    if weights is None:
        weights = {name: 1 / len(names) for name in names}
    total_weight = sum(float(weights.get(name, 0)) for name in names)
    weights = {name: float(weights.get(name, 0)) / total_weight for name in names}

    curves: dict[str, Any] = {}
    returns: dict[str, pd.Series] = {}
    combined_curve: dict[str, list[float]] = {}
    combined_trades: list[dict[str, Any]] = []
    for name, factory in factories.items():
        curve = _strategy_curve(frame, factory(), initial_equity)
        curves[name] = curve
        returns[name] = _returns(curve["equity_curve"])
        for item in curve["equity_curve"]:
            combined_curve.setdefault(item["ts"], []).append(float(item["equity"]) * weights[name])
        for trade in curve["trades"]:
            scaled = dict(trade)
            scaled["realized"] = float(trade.get("realized", 0)) * weights[name]
            scaled["qty"] = float(trade.get("qty", 0)) * weights[name]
            combined_trades.append(scaled)
    portfolio_curve = [
        {"ts": ts, "equity": round(sum(values), 2)} for ts, values in sorted(combined_curve.items())
    ]
    report = performance_report(portfolio_curve, combined_trades, initial_equity)
    best_single = max(
        curves,
        key=lambda name: curves[name]["metrics"]["total_return_pct"],
    )
    return {
        "ok": bool(curves),
        "weights": weights,
        "strategies": {
            name: {
                "metrics": curves[name]["metrics"],
                "costs": curves[name]["costs"],
                "trades": len(curves[name]["trades"]),
            }
            for name in curves
        },
        "correlation": correlation_matrix(returns),
        "portfolio": report["metrics"],
        "best_single": best_single,
        "diversified": report["metrics"]["sharpe"] >= curves[best_single]["metrics"]["sharpe"],
        "equity_curve": portfolio_curve,
    }
