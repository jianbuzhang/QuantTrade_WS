"""Data platform: Parquet bars, manifest, access API, calendar, quality and costs.

The real downloader (T1.1/T1.2) is environment-blocked; this module generates
deterministic SIM bars into the same curated layout so downstream research and
APIs can be built and tested against a stable contract.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import uuid
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import COSTS, INSTRUMENTS, ROOT

DATA_ROOT = Path(os.environ.get("QT_DATA_DIR") or ROOT / "data" / "market")
CURATED_DIR = DATA_ROOT / "curated"
COSTS_PATH = DATA_ROOT / "costs" / "costs.parquet"
MANIFEST_PATH = DATA_ROOT / "manifest.json"

TF_SECONDS = {"M1": 60, "M15": 900, "H1": 3600, "H4": 14400, "D1": 86400}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def _manifest() -> dict[str, Any]:
    if MANIFEST_PATH.exists():
        try:
            return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    return {"version": 0, "datasets": [], "costs": None, "updated_at": None}


def _save_manifest(data: dict[str, Any]) -> dict[str, Any]:
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    data["version"] = int(data.get("version", 0)) + 1
    data["updated_at"] = _now()
    MANIFEST_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def _parse(value: str | date | datetime) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, date):
        parsed = datetime.combine(value, time.min)
    else:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def generate_bars(
    symbol: str,
    timeframe: str = "M1",
    start: str | date | datetime | None = None,
    end: str | date | datetime | None = None,
    *,
    max_rows: int = 300_000,
) -> pd.DataFrame:
    symbol = symbol.upper()
    if symbol not in INSTRUMENTS:
        raise ValueError(f"未知品种：{symbol}")
    if timeframe not in TF_SECONDS:
        raise ValueError(f"未知周期：{timeframe}")
    start_dt = _parse(start or (datetime.now(UTC) - timedelta(days=2)))
    end_dt = _parse(end or datetime.now(UTC))
    if end_dt <= start_dt:
        raise ValueError("end 必须晚于 start")
    step = TF_SECONDS[timeframe]
    index = pd.date_range(start_dt, end_dt, freq=f"{step}s", tz=UTC)
    index = index[index.dayofweek < 5]
    if len(index) > max_rows:
        raise ValueError(f"生成行数 {len(index)} 超过上限 {max_rows}")
    inst = INSTRUMENTS[symbol]
    digits = int(inst["digits"])
    price = float(inst["base_price"])
    vol = float(inst["volatility"])
    spread = float(inst["typical_spread"])
    rng = random.Random(f"{symbol}:{timeframe}:{start_dt.date()}:{end_dt.date()}")
    rows: list[dict[str, Any]] = []
    for ts in index:
        open_ = price
        move = rng.gauss(0, vol * price * 0.35)
        close = max(0.0001, open_ + move)
        wick = abs(rng.gauss(0, vol * price * 0.12)) + abs(move) * 0.1
        high = max(open_, close) + wick
        low = max(0.0001, min(open_, close) - wick)
        current_spread = max(0.0, spread * (1 + 0.2 * rng.gauss(0, 1)))
        rows.append(
            {
                "ts": ts,
                "open": round(open_, digits),
                "high": round(high, digits),
                "low": round(low, digits),
                "close": round(close, digits),
                "volume": int(100 + rng.random() * 1400),
                "bid": round(close - current_spread / 2, digits),
                "ask": round(close + current_spread / 2, digits),
                "spread": round(current_spread, digits),
            }
        )
        price = close
    return pd.DataFrame(rows)


def write_dataset(
    frame: pd.DataFrame,
    symbol: str,
    timeframe: str,
    start: str | date | datetime | None = None,
    end: str | date | datetime | None = None,
    source: str = "sim",
) -> dict[str, Any]:
    symbol = symbol.upper()
    if timeframe not in TF_SECONDS:
        raise ValueError(f"未知周期：{timeframe}")
    if frame.empty:
        raise ValueError("数据集为空")
    start_dt = _parse(start or frame["ts"].iloc[0])
    end_dt = _parse(end or frame["ts"].iloc[-1])
    target = CURATED_DIR / symbol / timeframe
    target.mkdir(parents=True, exist_ok=True)
    dataset_id = f"{symbol}-{timeframe}-{start_dt.date()}_{end_dt.date()}-{uuid.uuid4().hex[:6]}"
    path = target / f"{dataset_id}.parquet"
    frame.to_parquet(path, compression="zstd", index=False)
    entry = {
        "id": dataset_id,
        "kind": "bars",
        "symbol": symbol,
        "timeframe": timeframe,
        "start": start_dt.isoformat(timespec="seconds"),
        "end": end_dt.isoformat(timespec="seconds"),
        "rows": int(len(frame)),
        "path": _rel(path),
        "sha256": _sha256(path),
        "source": source,
        "created_at": _now(),
    }
    manifest = _manifest()
    manifest["datasets"] = [
        item
        for item in manifest.get("datasets", [])
        if not (
            item.get("symbol") == symbol
            and item.get("timeframe") == timeframe
            and item.get("start") == entry["start"]
            and item.get("end") == entry["end"]
        )
    ]
    manifest["datasets"].append(entry)
    _save_manifest(manifest)
    return entry


def generate_and_store(
    symbol: str,
    timeframe: str = "M1",
    start: str | date | datetime | None = None,
    end: str | date | datetime | None = None,
) -> dict[str, Any]:
    frame = generate_bars(symbol, timeframe, start, end)
    return write_dataset(frame, symbol, timeframe, start, end, source="sim")


def manifest() -> dict[str, Any]:
    data = _manifest()
    data["data_root"] = str(DATA_ROOT)
    data["bar_datasets"] = len(
        [item for item in data.get("datasets", []) if item.get("kind") == "bars"]
    )
    return data


def _read_datasets(symbol: str, timeframe: str) -> list[Path]:
    return sorted((CURATED_DIR / symbol.upper() / timeframe).glob("*.parquet"))


def load_frame(
    symbol: str,
    timeframe: str = "M1",
    start: str | date | datetime | None = None,
    end: str | date | datetime | None = None,
) -> pd.DataFrame:
    paths = _read_datasets(symbol, timeframe)
    if not paths:
        raise FileNotFoundError(f"没有数据集：{symbol} {timeframe}")
    frame = pd.concat((pd.read_parquet(path) for path in paths), ignore_index=True)
    frame["ts"] = pd.to_datetime(frame["ts"], utc=True)
    frame = frame.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
    if start:
        frame = frame[frame["ts"] >= _parse(start)]
    if end:
        frame = frame[frame["ts"] <= _parse(end)]
    return frame.reset_index(drop=True)


def load_bars(
    symbol: str,
    timeframe: str = "M1",
    start: str | date | datetime | None = None,
    end: str | date | datetime | None = None,
    limit: int = 500,
    columns: list[str] | None = None,
) -> dict[str, Any]:
    frame = load_frame(symbol, timeframe, start, end)
    limit = max(1, min(int(limit), 5000))
    frame = frame.tail(limit)
    if columns:
        allowed = [col for col in columns if col in frame.columns]
        frame = frame[allowed]
    rows = frame.copy()
    if "ts" in rows.columns:
        rows["ts"] = rows["ts"].dt.strftime("%Y-%m-%dT%H:%M:%S%z")
    return {
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        "rows": len(rows),
        "columns": list(rows.columns),
        "data": rows.to_dict(orient="records"),
        "manifest_version": _manifest().get("version", 0),
    }


def market_calendar(
    start: str | date | datetime | None = None,
    end: str | date | datetime | None = None,
) -> dict[str, Any]:
    start_dt = _parse(start or datetime.now(UTC).date())
    end_dt = _parse(end or start_dt + timedelta(days=7))
    if end_dt < start_dt:
        raise ValueError("end 必须不早于 start")
    days = []
    cursor = start_dt.date()
    while cursor <= end_dt.date():
        days.append(
            {
                "date": cursor.isoformat(),
                "weekday": cursor.strftime("%A"),
                "open": cursor.weekday() < 5,
                "session": "24h" if cursor.weekday() < 5 else "closed",
                "timezone": "UTC",
            }
        )
        cursor += timedelta(days=1)
    return {
        "timezone": "UTC",
        "dst": False,
        "market_hours": "Sun 22:00 UTC – Fri 22:00 UTC（SIM 简化：周一至周五）",
        "days": days,
        "open_days": sum(1 for item in days if item["open"]),
    }


def is_market_open(moment: str | datetime | None = None) -> bool:
    value = _parse(moment or datetime.now(UTC))
    return value.weekday() < 5


def audit_frame(frame: pd.DataFrame) -> dict[str, Any]:
    if frame.empty:
        return {"ok": False, "rows": 0, "checks": [], "issues": ["empty dataset"]}
    ordered = frame.sort_values("ts")
    duplicates = int(ordered["ts"].duplicated().sum())
    invalid_ohlc = int(
        (
            (ordered["high"] < ordered[["open", "close"]].max(axis=1))
            | (ordered["low"] > ordered[["open", "close"]].min(axis=1))
            | (ordered["low"] <= 0)
        ).sum()
    )
    negative_spread = int((ordered["spread"] < 0).sum()) if "spread" in ordered else 0
    zero_spread = int((ordered["spread"] == 0).sum()) if "spread" in ordered else 0
    gaps = ordered["ts"].diff().dt.total_seconds().dropna()
    step = TF_SECONDS.get("M1", 60)
    if len(gaps):
        step = int(gaps.mode().iloc[0]) if not gaps.mode().empty else step
    missing = 0
    stamps = list(ordered["ts"])
    for previous, current in zip(stamps[:-1], stamps[1:], strict=False):
        delta = (current - previous).total_seconds()
        if delta <= step * 1.5:
            continue
        expected = pd.date_range(
            previous + pd.Timedelta(seconds=step),
            current - pd.Timedelta(seconds=step),
            freq=f"{step}s",
            tz=UTC,
        )
        missing += int((expected.dayofweek < 5).sum())
    returns = ordered["close"].pct_change().dropna()
    jumps = int((returns.abs() > 0.05).sum())
    daily = step >= 86400
    missing_check = {"id": "missing_bars", "ok": missing == 0, "count": missing}
    if daily:
        missing_check["level"] = "warn"
    checks = [
        {"id": "duplicates", "ok": duplicates == 0, "count": duplicates},
        {"id": "invalid_ohlc", "ok": invalid_ohlc == 0, "count": invalid_ohlc},
        {"id": "negative_spread", "ok": negative_spread == 0, "count": negative_spread},
        {"id": "zero_spread", "ok": zero_spread == 0, "count": zero_spread, "level": "warn"},
        missing_check,
        {"id": "jumps", "ok": jumps == 0, "count": jumps, "level": "warn"},
    ]
    issues = [item["id"] for item in checks if not item["ok"] and item.get("level") != "warn"]
    return {
        "ok": not issues,
        "rows": len(ordered),
        "start": ordered["ts"].iloc[0].isoformat(),
        "end": ordered["ts"].iloc[-1].isoformat(),
        "checks": checks,
        "issues": issues,
    }


def quality_audit(symbol: str, timeframe: str = "M1") -> dict[str, Any]:
    frame = load_frame(symbol, timeframe)
    result = audit_frame(frame)
    result["symbol"] = symbol.upper()
    result["timeframe"] = timeframe
    return result


def simulate_secondary(frame: pd.DataFrame) -> pd.DataFrame:
    """Deterministic second source: tiny price noise and 10% wider spread."""
    secondary = frame.copy()
    rows = np.arange(len(secondary))
    factor = 1 + np.sin(rows / 17.0) * 0.00015
    for col in ("open", "high", "low", "close", "bid", "ask"):
        secondary[col] = (secondary[col].astype(float) * factor).round(8)
    secondary["spread"] = (secondary["spread"].astype(float) * 1.10).round(8)
    secondary["bid"] = (secondary["close"] - secondary["spread"] / 2).round(8)
    secondary["ask"] = (secondary["close"] + secondary["spread"] / 2).round(8)
    return secondary


def cross_validate(primary: pd.DataFrame, secondary: pd.DataFrame) -> dict[str, Any]:
    left = primary[["ts", "close", "bid", "ask", "spread"]].rename(
        columns={"close": "close_a", "bid": "bid_a", "ask": "ask_a", "spread": "spread_a"}
    )
    right = secondary[["ts", "close", "bid", "ask", "spread"]].rename(
        columns={"close": "close_b", "bid": "bid_b", "ask": "ask_b", "spread": "spread_b"}
    )
    merged = left.merge(right, on="ts", how="inner")
    missing_primary = len(secondary) - len(merged)
    missing_secondary = len(primary) - len(merged)
    if merged.empty:
        return {
            "ok": False,
            "matched": 0,
            "missing_primary": max(0, missing_primary),
            "missing_secondary": max(0, missing_secondary),
            "price_deviation_pct": {"max": None, "mean": None},
            "spread_error_pct": {"max": None, "mean": None},
            "checks": [],
            "issues": ["no matched timestamps"],
        }
    price_dev = (
        ((merged["close_a"] - merged["close_b"]).abs() / merged["close_a"].abs() * 100)
        .replace([np.inf, -np.inf], np.nan)
        .dropna()
    )
    spread_err = (
        (
            (merged["spread_a"] - merged["spread_b"]).abs()
            / merged["spread_a"].abs().replace(0, np.nan)
            * 100
        )
        .replace([np.inf, -np.inf], np.nan)
        .dropna()
    )
    max_price = float(price_dev.max()) if len(price_dev) else 0.0
    max_spread = float(spread_err.max()) if len(spread_err) else 0.0
    checks = [
        {
            "id": "price_deviation",
            "ok": max_price <= 0.1,
            "detail": f"max={max_price:.4f}% / 0.1%",
        },
        {
            "id": "spread_error",
            "ok": max_spread <= 20,
            "detail": f"max={max_spread:.2f}% / 20%",
        },
        {
            "id": "timestamps",
            "ok": missing_primary == 0 and missing_secondary == 0,
            "detail": f"missing_a={max(0, missing_secondary)} missing_b={max(0, missing_primary)}",
        },
    ]
    issues = [item["id"] for item in checks if not item["ok"]]
    return {
        "ok": not issues,
        "matched": len(merged),
        "missing_primary": max(0, missing_secondary),
        "missing_secondary": max(0, missing_primary),
        "price_deviation_pct": {
            "max": round(max_price, 4),
            "mean": round(float(price_dev.mean()), 4) if len(price_dev) else 0.0,
        },
        "spread_error_pct": {
            "max": round(max_spread, 2),
            "mean": round(float(spread_err.mean()), 2) if len(spread_err) else 0.0,
        },
        "checks": checks,
        "issues": issues,
    }


def cross_source_audit(symbol: str, timeframe: str = "M1") -> dict[str, Any]:
    primary = load_frame(symbol, timeframe)
    secondary = simulate_secondary(primary)
    result = cross_validate(primary, secondary)
    result["symbol"] = symbol.upper()
    result["timeframe"] = timeframe
    result["source_a"] = "curated"
    result["source_b"] = "sim-secondary"
    return result

    COSTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for symbol, inst in INSTRUMENTS.items():
        swap = COSTS.get("swaps", {}).get(symbol, {})
        rows.append(
            {
                "symbol": symbol,
                "commission_per_lot_round_trip": float(
                    COSTS.get("commission_per_lot_round_trip", 0)
                ),
                "swap_long": float(swap.get("long", 0)),
                "swap_short": float(swap.get("short", 0)),
                "pip_size": float(inst["pip_size"]),
                "pip_value": float(inst["pip_value"]),
                "contract_size": float(inst["contract_size"]),
                "typical_spread": float(inst["typical_spread"]),
                "updated_at": _now(),
            }
        )
    frame = pd.DataFrame(rows)
    frame.to_parquet(COSTS_PATH, compression="zstd", index=False)
    entry = {
        "kind": "costs",
        "path": _rel(COSTS_PATH),
        "rows": len(frame),
        "sha256": _sha256(COSTS_PATH),
        "created_at": _now(),
        "source": "configs/costs.yaml",
    }
    manifest = _manifest()
    manifest["costs"] = entry
    _save_manifest(manifest)
    return entry


def run_data_ci(write_report: bool = False) -> dict[str, Any]:
    data = manifest()
    datasets = [item for item in data.get("datasets", []) if item.get("kind") == "bars"]
    checks: list[dict[str, Any]] = []
    dataset_results: list[dict[str, Any]] = []
    for item in datasets:
        path = ROOT / item["path"] if not Path(item["path"]).is_absolute() else Path(item["path"])
        hash_ok = path.exists() and _sha256(path) == item.get("sha256")
        try:
            quality = quality_audit(item["symbol"], item["timeframe"])
        except (FileNotFoundError, ValueError):
            quality = {"ok": False, "issues": ["unreadable"], "rows": 0}
        dataset_results.append(
            {
                "id": item.get("id"),
                "symbol": item.get("symbol"),
                "timeframe": item.get("timeframe"),
                "rows": item.get("rows"),
                "hash_ok": hash_ok,
                "quality_ok": bool(quality.get("ok")),
                "issues": quality.get("issues", []),
            }
        )
    checks.append(
        {
            "id": "manifest",
            "ok": len(datasets) > 0,
            "detail": f"datasets={len(datasets)} version={data.get('version')}",
        }
    )
    checks.append(
        {
            "id": "hashes",
            "ok": all(item["hash_ok"] for item in dataset_results),
            "detail": f"{sum(1 for item in dataset_results if item['hash_ok'])}/{len(dataset_results)}",
        }
    )
    checks.append(
        {
            "id": "quality",
            "ok": all(item["quality_ok"] for item in dataset_results),
            "detail": f"{sum(1 for item in dataset_results if item['quality_ok'])}/{len(dataset_results)}",
        }
    )
    costs = data.get("costs") or {}
    costs_path = (
        ROOT / costs["path"]
        if costs.get("path") and not Path(costs["path"]).is_absolute()
        else Path(costs["path"]) if costs.get("path") else None
    )
    costs_ok = bool(
        costs_path and costs_path.exists() and _sha256(costs_path) == costs.get("sha256")
    )
    checks.append(
        {
            "id": "costs",
            "ok": costs_ok,
            "detail": costs.get("path") or "missing",
        }
    )
    calendar = market_calendar(datetime.now(UTC).date(), datetime.now(UTC).date())
    checks.append(
        {
            "id": "calendar",
            "ok": calendar["timezone"] == "UTC",
            "detail": calendar["market_hours"],
        }
    )
    issues = [item["id"] for item in checks if not item["ok"]]
    report = {
        "id": "DATA-CI-" + datetime.now(UTC).strftime("%Y%m%d%H%M%S"),
        "generated_at": _now(),
        "manifest_version": data.get("version", 0),
        "datasets": dataset_results,
        "checks": checks,
        "ok": not issues,
        "issues": issues,
    }
    if write_report:
        reports = DATA_ROOT / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(report, ensure_ascii=False, indent=2)
        (reports / "data-ci-latest.json").write_text(payload, encoding="utf-8")
        (reports / f"data-ci-{report['id']}.json").write_text(payload, encoding="utf-8")
        report["report_path"] = _rel(reports / "data-ci-latest.json")
    return report

    COSTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for symbol, inst in INSTRUMENTS.items():
        swap = COSTS.get("swaps", {}).get(symbol, {})
        rows.append(
            {
                "symbol": symbol,
                "commission_per_lot_round_trip": float(
                    COSTS.get("commission_per_lot_round_trip", 0)
                ),
                "swap_long": float(swap.get("long", 0)),
                "swap_short": float(swap.get("short", 0)),
                "pip_size": float(inst["pip_size"]),
                "pip_value": float(inst["pip_value"]),
                "contract_size": float(inst["contract_size"]),
                "typical_spread": float(inst["typical_spread"]),
                "updated_at": _now(),
            }
        )
    frame = pd.DataFrame(rows)
    frame.to_parquet(COSTS_PATH, compression="zstd", index=False)
    entry = {
        "kind": "costs",
        "path": _rel(COSTS_PATH),
        "rows": len(frame),
        "sha256": _sha256(COSTS_PATH),
        "created_at": _now(),
        "source": "configs/costs.yaml",
    }
    manifest_data = _manifest()
    manifest_data["costs"] = entry
    _save_manifest(manifest_data)
    return entry


def write_cost_table() -> dict[str, Any]:
    COSTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for symbol, inst in INSTRUMENTS.items():
        swap = COSTS.get("swaps", {}).get(symbol, {})
        rows.append(
            {
                "symbol": symbol,
                "commission_per_lot_round_trip": float(
                    COSTS.get("commission_per_lot_round_trip", 0)
                ),
                "swap_long": float(swap.get("long", 0)),
                "swap_short": float(swap.get("short", 0)),
                "pip_size": float(inst["pip_size"]),
                "pip_value": float(inst["pip_value"]),
                "contract_size": float(inst["contract_size"]),
                "typical_spread": float(inst["typical_spread"]),
                "updated_at": _now(),
            }
        )
    frame = pd.DataFrame(rows)
    frame.to_parquet(COSTS_PATH, compression="zstd", index=False)
    entry = {
        "kind": "costs",
        "path": _rel(COSTS_PATH),
        "rows": len(frame),
        "sha256": _sha256(COSTS_PATH),
        "created_at": _now(),
        "source": "configs/costs.yaml",
    }
    manifest_data = _manifest()
    manifest_data["costs"] = entry
    _save_manifest(manifest_data)
    return entry


def load_costs() -> dict[str, Any]:
    if not COSTS_PATH.exists():
        write_cost_table()
    frame = pd.read_parquet(COSTS_PATH)
    return {
        "rows": len(frame),
        "symbols": frame["symbol"].tolist(),
        "data": frame.to_dict(orient="records"),
        "manifest_version": _manifest().get("version", 0),
    }


def data_overview() -> dict[str, Any]:
    data = manifest()
    bars = [item for item in data.get("datasets", []) if item.get("kind") == "bars"]
    quality = []
    for item in bars[:20]:
        try:
            audit = quality_audit(item["symbol"], item["timeframe"])
            quality.append(
                {
                    "id": item["id"],
                    "symbol": item["symbol"],
                    "timeframe": item["timeframe"],
                    "ok": audit["ok"],
                    "rows": audit["rows"],
                    "issues": audit["issues"],
                }
            )
        except (OSError, FileNotFoundError, ValueError):
            quality.append(
                {
                    "id": item.get("id"),
                    "symbol": item.get("symbol"),
                    "timeframe": item.get("timeframe"),
                    "ok": False,
                    "rows": 0,
                    "issues": ["unreadable"],
                }
            )
    return {
        "manifest_version": data.get("version", 0),
        "data_root": str(DATA_ROOT),
        "datasets": len(bars),
        "rows": sum(int(item.get("rows", 0)) for item in bars),
        "costs": data.get("costs"),
        "quality": quality,
        "calendar": market_calendar(datetime.now(UTC).date(), datetime.now(UTC).date()),
    }
