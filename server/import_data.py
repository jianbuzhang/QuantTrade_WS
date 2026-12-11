"""CSV import adapter for user-provided historical bars (T12.3 / T1.2).

CSV files live under ``data/import`` (gitignored). The importer validates
timestamps, OHLC relationships, duplicates and positive prices before writing a
curated Parquet dataset with manifest provenance ``csv_import``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from . import data as data_platform
from .config import ROOT

IMPORT_ROOT = ROOT / "data" / "import"
COLUMN_ALIASES = {
    "timestamp": "ts",
    "time": "ts",
    "datetime": "ts",
    "date": "ts",
    "open": "open",
    "high": "high",
    "low": "low",
    "close": "close",
    "volume": "volume",
    "vol": "volume",
    "spread": "spread",
}


def _resolve(path: str) -> Path:
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = IMPORT_ROOT / candidate
    resolved = candidate.resolve()
    root = IMPORT_ROOT.resolve()
    if root not in resolved.parents and resolved != root:
        raise ValueError("CSV 必须位于 data/import 目录")
    return resolved


def list_files() -> list[dict[str, Any]]:
    if not IMPORT_ROOT.exists():
        return []
    items = []
    for path in sorted(IMPORT_ROOT.glob("*.csv")):
        items.append(
            {
                "name": path.name,
                "size_bytes": path.stat().st_size,
                "modified_at": datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(
                    timespec="seconds"
                ),
            }
        )
    return items


def read_csv(path: str) -> tuple[pd.DataFrame, dict[str, Any]]:
    file = _resolve(path)
    if not file.exists():
        raise FileNotFoundError(f"CSV 不存在：{path}")
    raw = pd.read_csv(file)
    if raw.empty:
        raise ValueError("CSV 为空")
    mapping = {
        column: COLUMN_ALIASES[str(column).strip().lower()]
        for column in raw.columns
        if str(column).strip().lower() in COLUMN_ALIASES
    }
    frame = raw.rename(columns=mapping)
    required = {"ts", "open", "high", "low", "close"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError("缺少列：" + "、".join(sorted(missing)))
    frame = frame[
        [
            column
            for column in ("ts", "open", "high", "low", "close", "volume", "spread")
            if column in frame.columns
        ]
    ].copy()
    frame["ts"] = pd.to_datetime(frame["ts"], utc=True, errors="coerce")
    if frame["ts"].isna().any():
        raise ValueError("存在无法解析的时间戳")
    for column in ("open", "high", "low", "close"):
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
        if frame[column].isna().any():
            raise ValueError(f"{column} 存在非数字值")
        if (frame[column] <= 0).any():
            raise ValueError(f"{column} 必须大于 0")
    frame["volume"] = (
        pd.to_numeric(frame["volume"], errors="coerce").fillna(0.0)
        if "volume" in frame.columns
        else 0.0
    )
    if frame["ts"].duplicated().any():
        raise ValueError("存在重复时间戳")
    bad_high = frame["high"] < frame[["open", "close", "low"]].max(axis=1)
    bad_low = frame["low"] > frame[["open", "close", "high"]].min(axis=1)
    if bad_high.any() or bad_low.any():
        raise ValueError("OHLC 关系不合法")
    frame = frame.sort_values("ts").reset_index(drop=True)
    quality = data_platform.audit_frame(frame)
    return frame, quality


def import_csv(path: str, symbol: str, timeframe: str = "M15") -> dict[str, Any]:
    frame, quality = read_csv(path)
    entry = data_platform.write_dataset(
        frame,
        symbol,
        timeframe,
        start=frame["ts"].iloc[0],
        end=frame["ts"].iloc[-1],
        source="csv_import",
    )
    return {
        "ok": quality.get("ok", False),
        "dataset": entry,
        "quality": quality,
        "rows": len(frame),
        "symbol": symbol.upper(),
        "timeframe": timeframe,
    }
