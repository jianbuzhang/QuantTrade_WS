"""Feature framework with explicit no-lookahead access and reproducible specs."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from . import data as data_platform
from .config import INSTRUMENTS


class LookaheadError(RuntimeError):
    """Raised when a caller requests data after the last observed bar."""


DEFAULT_PARAMS: dict[str, Any] = {
    "ema_fast": 20,
    "ema_slow": 50,
    "atr_period": 14,
    "adx_period": 14,
    "donchian_period": 20,
    "bb_period": 20,
    "bb_std": 2.0,
    "rsi_period": 14,
}


def _hash_params(params: dict[str, Any]) -> str:
    payload = json.dumps(params, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class FeatureSet:
    frame: pd.DataFrame
    params: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_PARAMS))
    input_manifest_version: int = 0
    generated_at: str = field(
        default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds")
    )

    @property
    def last_ts(self) -> pd.Timestamp:
        return pd.Timestamp(self.frame["ts"].max())

    def data_at(
        self, moment: str | datetime | pd.Timestamp, columns: list[str] | None = None
    ) -> pd.DataFrame:
        requested = pd.Timestamp(moment)
        if requested.tzinfo is None:
            requested = requested.tz_localize("UTC")
        if requested > self.last_ts:
            raise LookaheadError(f"请求 {requested} 晚于最后 bar {self.last_ts}")
        result = self.frame[self.frame["ts"] <= requested].copy()
        if columns:
            keep = ["ts"] + [col for col in columns if col in result.columns]
            result = result[keep]
        return result.reset_index(drop=True)

    def manifest(self) -> dict[str, Any]:
        return {
            "kind": "feature-set",
            "generated_at": self.generated_at,
            "rows": len(self.frame),
            "params": self.params,
            "params_hash": _hash_params(self.params),
            "input_manifest_version": self.input_manifest_version,
            "last_ts": self.last_ts.isoformat(),
            "columns": list(self.frame.columns),
        }


def compute_feature_set(
    frame: pd.DataFrame,
    params: dict[str, Any] | None = None,
    input_manifest_version: int = 0,
    context: dict[str, pd.DataFrame] | None = None,
) -> FeatureSet:
    if frame.empty:
        raise ValueError("空 bar 数据集")
    params = {**DEFAULT_PARAMS, **(params or {})}
    data = frame.copy()
    data["ts"] = pd.to_datetime(data["ts"], utc=True)
    data = data.sort_values("ts").reset_index(drop=True)
    data["ret_1"] = data["close"].pct_change()
    data["sma_20"] = data["close"].rolling(20, min_periods=20).mean()

    fast = int(params["ema_fast"])
    slow = int(params["ema_slow"])
    data["ema_fast"] = data["close"].ewm(span=fast, adjust=False).mean()
    data["ema_slow"] = data["close"].ewm(span=slow, adjust=False).mean()
    data["atr"] = _atr(data, int(params["atr_period"]))
    data["adx"] = _adx(data, int(params["adx_period"]))
    donchian = data["high"].rolling(int(params["donchian_period"])).max().shift(1)
    donchian_low = data["low"].rolling(int(params["donchian_period"])).min().shift(1)
    data["donchian_upper"] = donchian
    data["donchian_lower"] = donchian_low
    bb = data["close"].rolling(int(params["bb_period"]), min_periods=int(params["bb_period"]))
    data["bb_mid"] = bb.mean()
    std = bb.std(ddof=0)
    data["bb_upper"] = data["bb_mid"] + float(params["bb_std"]) * std
    data["bb_lower"] = data["bb_mid"] - float(params["bb_std"]) * std
    data["rsi"] = _rsi(data["close"], int(params["rsi_period"]))
    spread_series = (
        data["spread"]
        if "spread" in data.columns
        else pd.Series(0.0, index=data.index, dtype=float)
    )
    data["spread_z"] = _spread_z(spread_series, 20)
    data["tick_imbalance"] = (
        ((data["close"] - data["open"]) / (data["high"] - data["low"]).replace(0, np.nan))
        .clip(-1, 1)
        .fillna(0.0)
    )
    data["trade_frequency"] = (
        data["volume"] / data["volume"].rolling(20, min_periods=5).mean().replace(0, np.nan)
    ).fillna(1.0)
    data["vol_percentile"] = data["atr"].rolling(100, min_periods=20).rank(pct=True).fillna(0.5)
    data["trend_strength"] = (data["adx"].fillna(0) / 100).clip(0, 1)
    data["regime"] = np.select(
        [data["vol_percentile"] >= 0.8, data["adx"].fillna(0) >= 20],
        ["high_vol", "trending"],
        default="ranging",
    )
    data["dxy_proxy_ret"] = 0.0
    data["usd_beta_60"] = 0.0
    data["corr_eurusd_20"] = 0.0
    if context and "EURUSD" in context and not context["EURUSD"].empty:
        eur = context["EURUSD"].copy()
        eur["ts"] = pd.to_datetime(eur["ts"], utc=True)
        eur = eur.sort_values("ts").reset_index(drop=True)
        eur["ctx_ret"] = eur["close"].pct_change()
        merged = data[["ts", "ret_1"]].merge(eur[["ts", "ctx_ret"]], on="ts", how="left")
        data["dxy_proxy_ret"] = (-merged["ctx_ret"]).fillna(0.0).to_numpy()
        cov = merged["ret_1"].rolling(60, min_periods=20).cov(merged["ctx_ret"])
        var = merged["ctx_ret"].rolling(60, min_periods=20).var()
        data["usd_beta_60"] = (cov / var.replace(0, np.nan)).fillna(0.0).to_numpy()
        data["corr_eurusd_20"] = (
            merged["ret_1"]
            .rolling(20, min_periods=10)
            .corr(merged["ctx_ret"])
            .fillna(0.0)
            .clip(-1, 1)
        ).to_numpy()
    return FeatureSet(
        frame=data,
        params=params,
        input_manifest_version=input_manifest_version,
    )


def _atr(data: pd.DataFrame, period: int) -> pd.Series:
    prev_close = data["close"].shift(1)
    tr = pd.concat(
        [
            data["high"] - data["low"],
            (data["high"] - prev_close).abs(),
            (data["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def _adx(data: pd.DataFrame, period: int) -> pd.Series:
    up = data["high"].diff()
    down = -data["low"].diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    atr = _atr(data, period)
    plus_di = 100 * plus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr
    minus_di = 100 * minus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr
    dx = ((plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)) * 100
    return dx.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def _rsi(close: pd.Series, period: int) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def _spread_z(spread: pd.Series, window: int) -> pd.Series:
    series = pd.to_numeric(spread, errors="coerce")
    mean = series.rolling(window, min_periods=5).mean()
    std = series.rolling(window, min_periods=5).std(ddof=0)
    return ((series - mean) / std.replace(0, np.nan)).fillna(0.0)


def feature_spec() -> dict[str, Any]:
    return {
        "version": "v1",
        "params": dict(DEFAULT_PARAMS),
        "columns": [
            "ret_1",
            "ema_fast",
            "ema_slow",
            "atr",
            "adx",
            "donchian_upper",
            "donchian_lower",
            "bb_mid",
            "bb_upper",
            "bb_lower",
            "rsi",
            "spread_z",
            "tick_imbalance",
            "trade_frequency",
            "vol_percentile",
            "trend_strength",
            "regime",
            "dxy_proxy_ret",
            "usd_beta_60",
            "corr_eurusd_20",
        ],
        "guard": "data_at(ts) 禁止访问最后 bar 之后的数据",
    }


def _feature_root() -> Path:
    return data_platform.DATA_ROOT / "features"


def _feature_manifest_path() -> Path:
    return _feature_root() / "manifest.json"


def _feature_manifest() -> dict[str, Any]:
    path = _feature_manifest_path()
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    return {"version": 0, "datasets": [], "updated_at": None}


def _save_feature_manifest(data: dict[str, Any]) -> dict[str, Any]:
    root = _feature_root()
    root.mkdir(parents=True, exist_ok=True)
    data["version"] = int(data.get("version", 0)) + 1
    data["updated_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    _feature_manifest_path().write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return data


def write_feature_snapshot(
    symbol: str,
    timeframe: str = "M1",
    start: str | None = None,
    end: str | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    frame = data_platform.load_frame(symbol, timeframe, start, end)
    data_manifest = data_platform.manifest()
    context: dict[str, pd.DataFrame] = {}
    for other in INSTRUMENTS:
        if other == symbol.upper():
            continue
        try:
            context[other] = data_platform.load_frame(other, timeframe, start, end)
        except FileNotFoundError:
            continue
    feature_set = compute_feature_set(
        frame,
        params,
        input_manifest_version=int(data_manifest.get("version", 0)),
        context=context,
    )
    target = _feature_root() / symbol.upper() / timeframe
    target.mkdir(parents=True, exist_ok=True)
    dataset_id = f"FEAT-{symbol.upper()}-{timeframe}-{uuid.uuid4().hex[:6]}"
    path = target / f"{dataset_id}.parquet"
    feature_set.frame.to_parquet(path, compression="zstd", index=False)
    entry = {
        "id": dataset_id,
        "kind": "features",
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        "start": str(feature_set.frame["ts"].iloc[0]),
        "end": str(feature_set.frame["ts"].iloc[-1]),
        "rows": len(feature_set.frame),
        "path": str(path).replace("\\", "/"),
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "params": feature_set.params,
        "params_hash": feature_set.manifest()["params_hash"],
        "input_manifest_version": feature_set.input_manifest_version,
        "created_at": feature_set.generated_at,
    }
    manifest = _feature_manifest()
    manifest["datasets"].append(entry)
    manifest["datasets"] = manifest["datasets"][-200:]
    _save_feature_manifest(manifest)
    return entry


def load_feature_snapshot(
    symbol: str,
    timeframe: str = "M1",
    limit: int = 200,
) -> dict[str, Any]:
    target = _feature_root() / symbol.upper() / timeframe
    paths = sorted(target.glob("*.parquet"))
    if not paths:
        raise FileNotFoundError(f"没有特征快照：{symbol} {timeframe}")
    frame = pd.concat((pd.read_parquet(path) for path in paths), ignore_index=True)
    frame = frame.sort_values("ts").tail(max(1, min(int(limit), 5000)))
    return {
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        "rows": len(frame),
        "columns": list(frame.columns),
        "data": frame.assign(ts=frame["ts"].astype(str)).to_dict(orient="records"),
        "feature_manifest_version": _feature_manifest().get("version", 0),
    }


def feature_overview() -> dict[str, Any]:
    data = _feature_manifest()
    items = data.get("datasets", [])
    return {
        "manifest_version": data.get("version", 0),
        "datasets": len(items),
        "rows": sum(int(item.get("rows", 0)) for item in items),
        "recent": items[-10:],
        "spec": feature_spec(),
    }
