"""Research template helpers: load bars/features, summary stats, signal export."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from . import data as data_platform
from .features import compute_feature_set, feature_spec


def research_summary(symbol: str, timeframe: str = "M1", limit: int = 500) -> dict[str, Any]:
    frame = data_platform.load_frame(symbol, timeframe).tail(limit)
    features = compute_feature_set(frame)
    data = features.frame
    ret = data["ret_1"].dropna()
    regimes = data["regime"].value_counts().to_dict() if "regime" in data else {}
    return {
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        "rows": len(data),
        "start": str(data["ts"].iloc[0]) if len(data) else None,
        "end": str(data["ts"].iloc[-1]) if len(data) else None,
        "stats": {
            "mean_return": round(float(ret.mean()), 6) if len(ret) else 0.0,
            "volatility": round(float(ret.std(ddof=0)), 6) if len(ret) else 0.0,
            "atr_mean": (
                round(float(data["atr"].dropna().mean()), 4) if data["atr"].notna().any() else 0.0
            ),
            "rsi_last": (
                round(float(data["rsi"].dropna().iloc[-1]), 2)
                if data["rsi"].notna().any()
                else None
            ),
        },
        "regimes": {str(key): int(value) for key, value in regimes.items()},
        "spec": feature_spec(),
    }


def export_signals(
    symbol: str,
    timeframe: str = "M1",
    output: str | Path | None = None,
    limit: int = 500,
) -> dict[str, Any]:
    frame = data_platform.load_frame(symbol, timeframe).tail(limit)
    features = compute_feature_set(frame).frame
    features["signal"] = (features["ema_fast"] > features["ema_slow"]).map({True: 1, False: -1})
    features["reason"] = features.apply(
        lambda row: "ema_fast>ema_slow" if row["signal"] == 1 else "ema_fast<=ema_slow",
        axis=1,
    )
    path = (
        Path(output)
        if output
        else data_platform.DATA_ROOT / "research" / f"{symbol.upper()}-{timeframe}-signals.csv"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    columns = ["ts", "close", "signal", "reason", "ema_fast", "ema_slow", "atr", "adx", "rsi"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        for _, row in features.iterrows():
            writer.writerow([row[col] for col in columns])
    return {
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        "rows": len(features),
        "path": str(path),
        "buy_signals": int((features["signal"] == 1).sum()),
        "sell_signals": int((features["signal"] == -1).sum()),
    }
