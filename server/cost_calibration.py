"""Cost model calibration against observed SIM quotes and fills (T10.5).

The report compares configured spread/commission/slippage/swap assumptions with
observations. When an observation is unavailable (for example commission in the
SIM ledger), the row is explicitly marked ``config_fallback`` instead of
pretending to be measured. Applying a report writes a proposal under ``data/``;
it never mutates ``configs/costs.yaml`` automatically.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from .config import COSTS, INSTRUMENTS, ROOT

CALIBRATION_ROOT = ROOT / "data" / "market" / "costs"
THRESHOLD_PCT = 20.0


def _round(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


def _row(
    component: str,
    assumed: float,
    observed: float,
    source: str,
    unit: str,
    available: bool = True,
    threshold_pct: float = THRESHOLD_PCT,
) -> dict[str, Any]:
    deviation = abs(observed - assumed) / assumed * 100 if assumed else 0.0
    return {
        "component": component,
        "unit": unit,
        "assumed": _round(assumed),
        "observed": _round(observed),
        "deviation_pct": round(deviation, 2),
        "threshold_pct": threshold_pct,
        "ok": (not available) or deviation <= threshold_pct,
        "available": available,
        "source": source,
    }


def compare_costs(
    assumed: dict[str, float],
    observed: dict[str, float],
    sources: dict[str, str] | None = None,
    available: dict[str, bool] | None = None,
    units: dict[str, str] | None = None,
    threshold_pct: float = THRESHOLD_PCT,
) -> dict[str, Any]:
    sources = sources or {}
    available = available or {}
    units = units or {}
    rows = [
        _row(
            name,
            float(assumed[name]),
            float(observed.get(name, assumed[name])),
            sources.get(name, "config_fallback"),
            units.get(name, ""),
            available.get(name, True),
            threshold_pct,
        )
        for name in assumed
    ]
    measured = [row for row in rows if row["available"]]
    return {
        "ok": bool(measured) and all(row["ok"] for row in measured),
        "threshold_pct": threshold_pct,
        "rows": rows,
        "measured": len(measured),
        "failed": [row["component"] for row in rows if not row["ok"]],
        "max_deviation_pct": max((row["deviation_pct"] for row in measured), default=0.0),
    }


def build_report(
    symbol: str,
    quote: dict[str, Any] | None,
    spread_history: list[float],
    execution: dict[str, Any],
    threshold_pct: float = THRESHOLD_PCT,
) -> dict[str, Any]:
    symbol = symbol.upper()
    inst = INSTRUMENTS[symbol]
    pip = float(inst["pip_size"])
    recent = [float(value) for value in spread_history[-200:] if float(value) > 0]
    observed_spread = (
        sum(recent) / len(recent)
        if recent
        else (
            float(quote["spread"])
            if quote and quote.get("spread") is not None
            else float(inst["typical_spread"])
        )
    )
    spread_source = "SIM spread_history" if recent else "SIM quote" if quote else "config_fallback"
    reported_slippage = float(execution.get("avg_slippage_pips", 0) or 0)
    has_slippage = reported_slippage > 0
    observed_slippage = (
        reported_slippage if has_slippage else float(COSTS.get("slippage_pips_default", 0.2))
    )
    swaps = COSTS.get("swaps", {}).get(symbol, {})
    assumed_swap = (abs(float(swaps.get("long", 0))) + abs(float(swaps.get("short", 0)))) / 2
    assumed = {
        "spread": float(inst["typical_spread"]),
        "commission": float(COSTS.get("commission_per_lot_round_trip", 7.0)),
        "slippage": float(COSTS.get("slippage_pips_default", 0.2)),
        "swap": assumed_swap,
    }
    observed = {
        "spread": observed_spread,
        "commission": assumed["commission"],
        "slippage": observed_slippage,
        "swap": assumed_swap,
    }
    sources = {
        "spread": spread_source,
        "commission": "config_fallback",
        "slippage": "SIM execution_summary" if has_slippage else "config_fallback",
        "swap": "config_fallback",
    }
    available = {
        "spread": bool(recent) or bool(quote),
        "commission": False,
        "slippage": has_slippage,
        "swap": False,
    }
    units = {"spread": "price", "commission": "USD/lot", "slippage": "pips", "swap": "USD/lot/day"}
    report = compare_costs(assumed, observed, sources, available, units, threshold_pct)
    report.update(
        {
            "kind": "cost-calibration",
            "symbol": symbol,
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "pip_size": pip,
            "observation": {
                "spread_samples": len(recent),
                "orders_submitted": int(execution.get("orders_submitted", 0)),
                "orders_rejected": int(execution.get("orders_rejected", 0)),
                "fill_rate_pct": execution.get("fill_rate_pct", 0),
                "slippage_reported_pips": reported_slippage,
            },
            "recommendation": {
                "spread": _round(observed_spread),
                "commission_per_lot_round_trip": _round(assumed["commission"], 4),
                "slippage_pips_default": _round(observed_slippage, 4),
                "swap_long": _round(float(swaps.get("long", 0)), 4),
                "swap_short": _round(float(swaps.get("short", 0)), 4),
            },
            "note": "commission/swap 在 SIM 账本中无独立观测，标记为 config_fallback，不伪造实测值。",
        }
    )
    return report


def apply_report(report: dict[str, Any], actor: str) -> dict[str, Any]:
    if not report.get("measured"):
        raise ValueError("缺少可用成本观测，不能生成校准提案")
    CALIBRATION_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    proposal = {
        "id": f"CAL-{uuid.uuid4().hex[:8].upper()}",
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "actor": actor,
        "symbol": report.get("symbol"),
        "status": "within_threshold" if report.get("ok") else "requires_review",
        "current_ok": bool(report.get("ok")),
        "failed": report.get("failed", []),
        "recommendation": report.get("recommendation", {}),
        "max_deviation_pct": report.get("max_deviation_pct", 0.0),
        "note": "写入提案文件，需人工评审后更新 configs/costs.yaml；不会自动热加载。",
    }
    path = CALIBRATION_ROOT / f"calibration-{report.get('symbol', 'NA')}-{stamp}.json"
    path.write_text(json.dumps(proposal, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        proposal["path"] = str(path.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        proposal["path"] = str(path).replace("\\", "/")
    return proposal
