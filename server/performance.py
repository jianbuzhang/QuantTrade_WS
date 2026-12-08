"""Backtest performance metrics (T3.6)."""

from __future__ import annotations

import math
from typing import Any

import pandas as pd

TRADING_DAYS = 365.25


def performance_report(
    equity_curve: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    initial_equity: float,
) -> dict[str, Any]:
    if not equity_curve:
        return {
            "ok": False,
            "reason": "empty equity curve",
            "metrics": {},
        }
    frame = pd.DataFrame(equity_curve)
    frame["ts"] = pd.to_datetime(frame["ts"], utc=True)
    frame = frame.sort_values("ts")
    equity = frame["equity"].astype(float)
    initial = float(initial_equity)
    final = float(equity.iloc[-1])
    total_return = final / initial - 1 if initial else 0.0
    seconds = max(1.0, (frame["ts"].iloc[-1] - frame["ts"].iloc[0]).total_seconds())
    years = seconds / (TRADING_DAYS * 86400)
    cagr = (final / initial) ** (1 / years) - 1 if years > 0 and initial > 0 and final > 0 else 0.0
    returns = equity.pct_change().dropna()
    median_seconds = float(frame["ts"].diff().dt.total_seconds().dropna().median() or 1)
    periods_per_year = max(1.0, TRADING_DAYS * 86400 / median_seconds)
    mean_return = float(returns.mean()) if len(returns) else 0.0
    std = float(returns.std(ddof=0)) if len(returns) else 0.0
    downside = returns[returns < 0]
    downside_std = float(downside.std(ddof=0)) if len(downside) else 0.0
    sharpe = mean_return / std * math.sqrt(periods_per_year) if std > 0 else 0.0
    sortino = mean_return / downside_std * math.sqrt(periods_per_year) if downside_std > 0 else 0.0
    running_max = equity.cummax()
    drawdown = (equity - running_max) / running_max.replace(0, 1)
    max_drawdown = abs(float(drawdown.min())) if len(drawdown) else 0.0
    calmar = cagr / max_drawdown if max_drawdown > 0 else 0.0
    realized = [float(item.get("realized", 0)) for item in trades]
    wins = [value for value in realized if value > 0]
    losses = [value for value in realized if value < 0]
    profit_factor = (
        sum(wins) / abs(sum(losses))
        if losses and abs(sum(losses)) > 0
        else (999.0 if wins else 0.0)
    )
    expectancy = sum(realized) / len(realized) if realized else 0.0
    win_rate = len(wins) / len(realized) * 100 if realized else 0.0
    turnover = sum(float(item.get("qty", 0)) for item in trades)
    return {
        "ok": True,
        "metrics": {
            "initial_equity": round(initial, 2),
            "final_equity": round(final, 2),
            "total_return_pct": round(total_return * 100, 3),
            "cagr_pct": round(cagr * 100, 3),
            "sharpe": round(sharpe, 3),
            "sortino": round(sortino, 3),
            "calmar": round(calmar, 3),
            "max_drawdown_pct": round(max_drawdown * 100, 3),
            "profit_factor": round(profit_factor, 3),
            "expectancy": round(expectancy, 2),
            "win_rate_pct": round(win_rate, 2),
            "turnover_lots": round(turnover, 4),
            "trades": len(realized),
            "periods_per_year": round(periods_per_year, 1),
        },
    }


def report_engine_result(result: Any, initial_equity: float) -> dict[str, Any]:
    report = performance_report(result.equity_curve, result.trades, initial_equity)
    report["costs"] = result.cost_summary() if hasattr(result, "cost_summary") else {}
    report["bars"] = result.bars
    report["account"] = result.account if hasattr(result, "account") else {}
    return report
