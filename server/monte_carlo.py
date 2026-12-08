"""Monte Carlo trade bootstrap and block bootstrap (T4.6)."""

from __future__ import annotations

import random
from typing import Any

import numpy as np


def _percentiles(values: list[float]) -> dict[str, float]:
    if not values:
        return {"p05": 0.0, "p50": 0.0, "p95": 0.0, "mean": 0.0}
    array = np.asarray(values, dtype=float)
    return {
        "p05": round(float(np.percentile(array, 5)), 2),
        "p50": round(float(np.percentile(array, 50)), 2),
        "p95": round(float(np.percentile(array, 95)), 2),
        "mean": round(float(array.mean()), 2),
    }


def trade_bootstrap(
    trades: list[dict[str, Any]],
    initial_equity: float = 100_000.0,
    n_simulations: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    realized = [float(item.get("realized", 0)) for item in trades]
    if not realized:
        return {"ok": False, "reason": "no trades", "simulations": 0}
    rng = random.Random(seed)
    finals: list[float] = []
    drawdowns: list[float] = []
    for _ in range(max(1, int(n_simulations))):
        sample = [rng.choice(realized) for _ in range(len(realized))]
        equity = float(initial_equity)
        peak = equity
        max_dd = 0.0
        for pnl in sample:
            equity += pnl
            peak = max(peak, equity)
            max_dd = max(max_dd, (peak - equity) / peak * 100 if peak else 0)
        finals.append(equity)
        drawdowns.append(max_dd)
    final_stats = _percentiles(finals)
    dd_stats = _percentiles(drawdowns)
    return {
        "ok": final_stats["p05"] > initial_equity,
        "method": "trade_bootstrap",
        "simulations": len(finals),
        "trades_per_sim": len(realized),
        "seed": seed,
        "initial_equity": initial_equity,
        "final_equity": final_stats,
        "max_drawdown_pct": dd_stats,
        "probability_profit": round(
            sum(1 for value in finals if value > initial_equity) / len(finals) * 100, 2
        ),
    }


def block_bootstrap(
    returns: list[float],
    block_size: int = 5,
    n_simulations: int = 500,
    seed: int = 42,
    initial_equity: float = 100_000.0,
) -> dict[str, Any]:
    if not returns:
        return {"ok": False, "reason": "no returns", "simulations": 0}
    rng = random.Random(seed)
    size = max(1, min(int(block_size), len(returns)))
    finals: list[float] = []
    for _ in range(max(1, int(n_simulations))):
        path: list[float] = []
        while len(path) < len(returns):
            start = rng.randrange(0, len(returns))
            path.extend(returns[start : start + size])
        equity = float(initial_equity)
        for value in path[: len(returns)]:
            equity *= 1 + float(value)
        finals.append(equity)
    stats = _percentiles(finals)
    return {
        "ok": stats["p05"] > initial_equity,
        "method": "block_bootstrap",
        "simulations": len(finals),
        "block_size": size,
        "seed": seed,
        "initial_equity": initial_equity,
        "final_equity": stats,
        "probability_profit": round(
            sum(1 for value in finals if value > initial_equity) / len(finals) * 100, 2
        ),
    }


def monte_carlo_report(
    equity_curve: list[dict[str, Any]],
    trades: list[dict[str, Any]],
    initial_equity: float,
    n_simulations: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    trade_result = trade_bootstrap(trades, initial_equity, n_simulations, seed)
    equity = [float(item.get("equity", 0)) for item in equity_curve]
    returns = [(equity[i] / equity[i - 1] - 1) for i in range(1, len(equity)) if equity[i - 1]]
    block_result = block_bootstrap(returns, 5, max(100, n_simulations // 2), seed, initial_equity)
    return {
        "ok": bool(trade_result.get("ok")) and bool(block_result.get("ok")),
        "trade_bootstrap": trade_result,
        "block_bootstrap": block_result,
        "seed": seed,
    }
