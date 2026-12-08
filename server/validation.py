"""Validation utilities: live/backtest signal parity (T3.9)."""

from __future__ import annotations

import hashlib
import json
from contextlib import suppress
from pathlib import Path
from typing import Any

import pandas as pd

from . import data as data_platform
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


def _frozen_root() -> Path:
    return data_platform.DATA_ROOT / "frozen"


def split_is_oos(
    frame: pd.DataFrame,
    is_months: int = 24,
    oos_months: int = 6,
) -> dict[str, Any]:
    data = frame.copy()
    data["ts"] = pd.to_datetime(data["ts"], utc=True)
    data = data.sort_values("ts").reset_index(drop=True)
    if len(data) < 10:
        raise ValueError("数据不足以划分 IS/OOS")
    end = data["ts"].iloc[-1]
    cutoff = end - pd.DateOffset(months=oos_months)
    train = data[data["ts"] < cutoff].reset_index(drop=True)
    test = data[data["ts"] >= cutoff].reset_index(drop=True)
    if train.empty or test.empty:
        raise ValueError("IS/OOS 划分后为空")
    return {
        "is_months": is_months,
        "oos_months": oos_months,
        "cutoff": cutoff.isoformat(),
        "is": {
            "start": train["ts"].iloc[0].isoformat(),
            "end": train["ts"].iloc[-1].isoformat(),
            "rows": len(train),
        },
        "oos": {
            "start": test["ts"].iloc[0].isoformat(),
            "end": test["ts"].iloc[-1].isoformat(),
            "rows": len(test),
        },
        "train": train,
        "test": test,
    }


def freeze_frame(
    frame: pd.DataFrame,
    name: str,
    source_manifest_version: int = 0,
) -> dict[str, Any]:
    root = _frozen_root()
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{name}.parquet"
    data = frame.copy()
    data["ts"] = pd.to_datetime(data["ts"], utc=True)
    data = data.sort_values("ts").reset_index(drop=True)
    data.to_parquet(path, compression="zstd", index=False)
    entry = {
        "name": name,
        "path": str(path).replace("\\", "/"),
        "rows": len(data),
        "start": data["ts"].iloc[0].isoformat(),
        "end": data["ts"].iloc[-1].isoformat(),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "source_manifest_version": int(source_manifest_version),
        "frozen_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
    }
    manifest_path = root / "manifest.json"
    manifest: dict[str, Any] = {"frozen": []}
    if manifest_path.exists():
        with suppress(OSError, json.JSONDecodeError):
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["frozen"] = [item for item in manifest.get("frozen", []) if item.get("name") != name]
    manifest["frozen"].append(entry)
    manifest["updated_at"] = entry["frozen_at"]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return entry


def frozen_manifest() -> dict[str, Any]:
    path = _frozen_root() / "manifest.json"
    if not path.exists():
        return {"frozen": []}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"frozen": []}


def log_oos_access(name: str, actor: str, reason: str) -> dict[str, Any]:
    if not any(item.get("name") == name for item in frozen_manifest().get("frozen", [])):
        raise KeyError(f"frozen dataset not found: {name}")
    root = _frozen_root()
    root.mkdir(parents=True, exist_ok=True)
    entry = {
        "name": name,
        "actor": actor,
        "reason": reason,
        "ts": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
    }
    with (root / "oos_access.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry


def oos_access_log() -> list[dict[str, Any]]:
    path = _frozen_root() / "oos_access.jsonl"
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows
