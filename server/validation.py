"""Validation utilities: live/backtest signal parity (T3.9)."""

from __future__ import annotations

from typing import Any

import pandas as pd

from .features import compute_feature_set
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
