"""Feature framework with explicit no-lookahead access and reproducible specs."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pandas as pd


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
) -> FeatureSet:
    if frame.empty:
        raise ValueError("空 bar 数据集")
    params = {**DEFAULT_PARAMS, **(params or {})}
    data = frame.copy()
    data["ts"] = pd.to_datetime(data["ts"], utc=True)
    data = data.sort_values("ts").reset_index(drop=True)
    data["ret_1"] = data["close"].pct_change()
    data["sma_20"] = data["close"].rolling(20, min_periods=20).mean()
    return FeatureSet(
        frame=data,
        params=params,
        input_manifest_version=input_manifest_version,
    )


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
        ],
        "guard": "data_at(ts) 禁止访问最后 bar 之后的数据",
    }
