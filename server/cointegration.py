"""EUR/GBP cointegration features and pair diagnostics (T12.3)."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd


def _prepare(frame: pd.DataFrame) -> pd.DataFrame:
    data = frame.copy()
    data["ts"] = pd.to_datetime(data["ts"], utc=True)
    return data.sort_values("ts").reset_index(drop=True)


def build_pair_frame(
    primary: pd.DataFrame,
    hedge: pd.DataFrame,
    window: int = 60,
) -> pd.DataFrame:
    a = _prepare(primary)
    b = _prepare(hedge)[["ts", "close"]].rename(columns={"close": "hedge_close"})
    merged = a.merge(b, on="ts", how="inner").reset_index(drop=True)
    if len(merged) < max(20, int(window)):
        raise ValueError("配对数据不足")
    log_a = np.log(merged["close"].astype(float))
    log_b = np.log(merged["hedge_close"].astype(float))
    cov = log_a.rolling(int(window), min_periods=int(window)).cov(log_b)
    var = log_b.rolling(int(window), min_periods=int(window)).var()
    beta = (cov / var.replace(0, np.nan)).fillna(1.0)
    spread = log_a - beta * log_b
    mean = spread.rolling(int(window), min_periods=int(window)).mean()
    std = spread.rolling(int(window), min_periods=int(window)).std(ddof=0)
    merged["coint_beta"] = beta.to_numpy()
    merged["coint_spread"] = spread.to_numpy()
    merged["coint_z"] = ((spread - mean) / std.replace(0, np.nan)).to_numpy()
    return merged


def pair_backtest(
    primary: pd.DataFrame,
    hedge: pd.DataFrame,
    window: int = 60,
    entry_z: float = 2.0,
    exit_z: float = 0.5,
    stop_z: float = 3.5,
    qty: float = 0.1,
    initial_equity: float = 100_000.0,
) -> dict[str, Any]:
    from .performance import report_engine_result
    from .strategy import S5Cointegration
    from .strategy_analysis import _run

    diagnostics = cointegration_report(primary, hedge, window)
    if not diagnostics["ok"]:
        return {
            "ok": False,
            "params": S5Cointegration(entry_z, exit_z, stop_z, qty).snapshot()["params"],
            "diagnostics": diagnostics,
            "metrics": {},
            "costs": {},
            "trades": 0,
            "bars": 0,
            "detail": "价差相关性不足，禁止配对交易",
        }
    frame = build_pair_frame(primary, hedge, window)
    strategy = S5Cointegration(entry_z, exit_z, stop_z, qty)
    result, _ = _run(frame, strategy, initial_equity)
    report = report_engine_result(result, initial_equity)
    return {
        "ok": True,
        "params": strategy.snapshot()["params"],
        "diagnostics": diagnostics,
        "metrics": report["metrics"],
        "costs": report["costs"],
        "trades": len(result.trades),
        "bars": len(frame),
    }


def cointegration_report(
    primary: pd.DataFrame,
    hedge: pd.DataFrame,
    window: int = 60,
    min_corr: float = 0.3,
) -> dict[str, Any]:
    merged = build_pair_frame(primary, hedge, window)
    valid = merged.dropna(subset=["coint_z"])
    if valid.empty:
        return {
            "ok": False,
            "samples": 0,
            "window": window,
            "detail": "没有足够的配对样本",
        }
    returns_corr = merged["close"].pct_change().corr(merged["hedge_close"].pct_change())
    spread = merged["coint_spread"].dropna()
    half_life = None
    if len(spread) >= 20:
        lag = spread.shift(1).dropna()
        current = spread.loc[lag.index]
        if len(lag) >= 20:
            lam = float(np.polyfit(lag.to_numpy(), current.to_numpy(), 1)[0])
            if 0 < lam < 1:
                half_life = round(-math.log(2) / math.log(lam), 2)
    latest = valid.iloc[-1]
    corr = float(returns_corr) if pd.notna(returns_corr) else 0.0
    return {
        "ok": abs(corr) >= min_corr and (half_life is None or half_life > 0),
        "samples": len(merged),
        "window": window,
        "returns_correlation": round(corr, 4),
        "latest_beta": round(float(latest["coint_beta"]), 4),
        "latest_z": round(float(latest["coint_z"]), 4),
        "half_life_bars": half_life,
        "min_corr": min_corr,
        "detail": "价差 z-score 可用于配对均值回归" if abs(corr) >= min_corr else "相关性不足",
    }
