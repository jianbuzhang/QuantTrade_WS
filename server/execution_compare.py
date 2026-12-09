"""Theoretical vs actual execution quality comparison (T10.3)."""

from __future__ import annotations

from typing import Any

from .config import COSTS


def compare_execution(
    theoretical_slippage_pips: float,
    actual_slippage_pips: float,
    theoretical_fill_rate_pct: float = 100.0,
    actual_fill_rate_pct: float = 100.0,
    theoretical_latency_ms: float = 0.0,
    actual_latency_ms: float = 0.0,
    slippage_multiplier: float = 1.5,
) -> dict[str, Any]:
    slippage_ratio = (
        actual_slippage_pips / theoretical_slippage_pips if theoretical_slippage_pips > 0 else 0.0
    )
    fill_ratio = (
        actual_fill_rate_pct / theoretical_fill_rate_pct if theoretical_fill_rate_pct > 0 else 0.0
    )
    checks = [
        {
            "id": "slippage",
            "ok": actual_slippage_pips <= theoretical_slippage_pips * slippage_multiplier,
            "detail": f"actual={actual_slippage_pips} assumed={theoretical_slippage_pips} "
            f"ratio={slippage_ratio:.2f} / {slippage_multiplier}",
        },
        {
            "id": "fill_rate",
            "ok": actual_fill_rate_pct >= theoretical_fill_rate_pct * 0.8,
            "detail": f"actual={actual_fill_rate_pct}% ratio={fill_ratio:.2f}",
        },
        {
            "id": "latency",
            "ok": theoretical_latency_ms <= 0 or actual_latency_ms <= theoretical_latency_ms * 3,
            "detail": f"actual={actual_latency_ms}ms",
        },
    ]
    return {
        "ok": all(item["ok"] for item in checks),
        "theoretical": {
            "slippage_pips": theoretical_slippage_pips,
            "fill_rate_pct": theoretical_fill_rate_pct,
            "latency_ms": theoretical_latency_ms,
        },
        "actual": {
            "slippage_pips": actual_slippage_pips,
            "fill_rate_pct": actual_fill_rate_pct,
            "latency_ms": actual_latency_ms,
        },
        "slippage_ratio": round(slippage_ratio, 3),
        "fill_rate_ratio": round(fill_ratio, 3),
        "slippage_multiplier": slippage_multiplier,
        "checks": checks,
    }


def default_theoretical() -> dict[str, float]:
    return {
        "slippage_pips": float(COSTS.get("slippage_pips_default", 0.2)),
        "fill_rate_pct": 100.0,
        "latency_ms": 0.0,
    }
