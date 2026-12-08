"""Launch scorecard: Go/No-Go aggregation (T4.7)."""

from __future__ import annotations

from typing import Any

from .backtest_store import load_run
from .monte_carlo import monte_carlo_report

DEFAULT_THRESHOLDS = {
    "total_return_pct": 0.0,
    "sharpe": 1.0,
    "max_drawdown_pct": 15.0,
    "profit_factor": 1.3,
    "trades": 30,
}


def build_scorecard(
    metrics: dict[str, Any],
    stress: dict[str, Any] | None = None,
    monte_carlo: dict[str, Any] | None = None,
    thresholds: dict[str, float] | None = None,
) -> dict[str, Any]:
    thresholds = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    items = [
        {
            "id": "return",
            "label": "总收益 > 0",
            "value": metrics.get("total_return_pct"),
            "threshold": thresholds["total_return_pct"],
            "pass": float(metrics.get("total_return_pct", 0)) > thresholds["total_return_pct"],
            "weight": 20,
        },
        {
            "id": "sharpe",
            "label": "Sharpe ≥ 1",
            "value": metrics.get("sharpe"),
            "threshold": thresholds["sharpe"],
            "pass": float(metrics.get("sharpe", 0)) >= thresholds["sharpe"],
            "weight": 20,
        },
        {
            "id": "drawdown",
            "label": "最大回撤 ≤ 15%",
            "value": metrics.get("max_drawdown_pct"),
            "threshold": thresholds["max_drawdown_pct"],
            "pass": float(metrics.get("max_drawdown_pct", 100)) <= thresholds["max_drawdown_pct"],
            "weight": 20,
        },
        {
            "id": "profit_factor",
            "label": "PF ≥ 1.3",
            "value": metrics.get("profit_factor"),
            "threshold": thresholds["profit_factor"],
            "pass": float(metrics.get("profit_factor", 0)) >= thresholds["profit_factor"],
            "weight": 15,
        },
        {
            "id": "trades",
            "label": "样本 ≥ 30 笔",
            "value": metrics.get("trades"),
            "threshold": thresholds["trades"],
            "pass": int(metrics.get("trades", 0)) >= thresholds["trades"],
            "weight": 10,
        },
    ]
    if stress is not None:
        items.append(
            {
                "id": "cost_stress",
                "label": "成本压力下仍为正",
                "value": stress.get("stressed", {}).get("metrics", {}).get("total_return_pct"),
                "threshold": 0,
                "pass": bool(stress.get("ok")),
                "weight": 10,
            }
        )
    if monte_carlo is not None:
        p05 = monte_carlo.get("trade_bootstrap", {}).get("final_equity", {}).get("p05")
        initial = monte_carlo.get("trade_bootstrap", {}).get("initial_equity", 0)
        items.append(
            {
                "id": "monte_carlo",
                "label": "Monte Carlo 5% 分位 ≥ 初始",
                "value": p05,
                "threshold": initial,
                "pass": bool(monte_carlo.get("ok")) and p05 is not None and p05 >= initial,
                "weight": 15,
            }
        )
    total_weight = 0.0
    earned = 0.0
    for item in items:
        weight = float(str(item["weight"]))
        total_weight += weight
        if bool(item["pass"]):
            earned += weight
    score = earned / total_weight * 100 if total_weight else 0.0
    critical = {"return", "sharpe", "drawdown"}
    critical_ok = all(
        bool(item["pass"]) for item in items if str(item["id"]) in critical
    )
    return {
        "go": critical_ok and score >= 70,
        "score": round(score, 2),
        "items": items,
        "passed": sum(1 for item in items if item["pass"]),
        "total": len(items),
        "critical_ok": critical_ok,
        "thresholds": thresholds,
    }


def scorecard_from_run(run_id: str, simulations: int = 500, seed: int = 42) -> dict[str, Any]:
    run = load_run(run_id)
    if not run:
        raise KeyError(f"backtest run not found: {run_id}")
    monte = monte_carlo_report(
        run.get("equity_curve", []),
        run.get("trades", []),
        float(run.get("metrics", {}).get("initial_equity", 100_000)),
        simulations,
        seed,
    )
    result = build_scorecard(run.get("metrics", {}), None, monte)
    result["run_id"] = run_id
    result["metrics"] = run.get("metrics", {})
    return result
