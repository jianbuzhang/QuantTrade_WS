"""Backtest run storage with version, data manifest and metrics (T3.8)."""

from __future__ import annotations

import inspect
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import data as data_platform
from . import freeze
from .backtest_engine import BacktestEngine
from .config import APP_VERSION, ROOT
from .costs import CostModel
from .features import compute_feature_set
from .performance import report_engine_result
from .strategy import STRATEGIES, StrategyContext

BACKTEST_ROOT = Path(os.environ.get("QT_BACKTEST_DIR") or ROOT / "data" / "backtests")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _path(run_id: str) -> Path:
    return BACKTEST_ROOT / f"{run_id}.json"


def run_backtest(
    symbol: str = "XAUUSD",
    timeframe: str = "M15",
    strategy: str = "ema_cross",
    params: dict[str, Any] | None = None,
    initial_equity: float = 100_000.0,
    limit: int = 2000,
    persist: bool = True,
) -> dict[str, Any]:
    if strategy not in STRATEGIES:
        raise ValueError(f"未知策略：{strategy}")
    frame = data_platform.load_frame(symbol, timeframe).tail(limit)
    features = compute_feature_set(frame).frame
    params = {**(params or {})}
    strategy_cls = STRATEGIES[strategy]
    allowed = set(inspect.signature(strategy_cls.__init__).parameters) - {"self"}
    filtered = {key: value for key, value in params.items() if key in allowed}
    instance = strategy_cls(**filtered)
    engine = BacktestEngine(
        frame,
        initial_equity=initial_equity,
        cost_model=CostModel(),
        symbol=symbol,
        features=features,
    )

    def signal_fn(context: dict[str, Any]) -> dict[str, Any] | None:
        signal = instance.on_bar(
            StrategyContext(
                ts=context["ts"],
                index=context["index"],
                bar=context["bar"],
                position=context["position"],
                entry=context["entry"],
                equity=context["equity"],
                features=context.get("features", {}),
            )
        )
        return signal.as_dict() if signal else None

    result = engine.run(signal_fn)
    report = report_engine_result(result, initial_equity)
    run_id = f"BT-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4].upper()}"
    record = {
        "run_id": run_id,
        "created_at": _now(),
        "version": APP_VERSION,
        "git_commit": freeze.git_commit(),
        "data_manifest_version": data_platform.manifest().get("version", 0),
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        "strategy": {"id": strategy, "params": instance.params},
        "bars": result.bars,
        "start": result.equity_curve[0]["ts"] if result.equity_curve else None,
        "end": result.equity_curve[-1]["ts"] if result.equity_curve else None,
        "metrics": report["metrics"],
        "costs": report.get("costs", {}),
        "account": report.get("account", {}),
        "event_counts": result.event_counts(),
        "orders": [
            {
                "id": order.id,
                "side": order.side,
                "qty": order.qty,
                "type": order.type,
                "status": order.status,
                "filled_qty": order.filled_qty,
                "avg_price": order.avg_price,
            }
            for order in result.orders
        ],
        "trades": result.trades,
        "equity_curve": result.equity_curve[-500:],
    }
    if persist:
        BACKTEST_ROOT.mkdir(parents=True, exist_ok=True)
        _path(run_id).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        index = list_runs()
        index["runs"] = [item for item in index["runs"] if item.get("run_id") != run_id]
        index["runs"].append(
            {
                "run_id": run_id,
                "created_at": record["created_at"],
                "symbol": record["symbol"],
                "timeframe": record["timeframe"],
                "strategy": strategy,
                "metrics": record["metrics"],
                "data_manifest_version": record["data_manifest_version"],
                "git_commit": record["git_commit"],
            }
        )
        (BACKTEST_ROOT / "index.json").write_text(
            json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return record


def list_runs() -> dict[str, Any]:
    path = BACKTEST_ROOT / "index.json"
    if not path.exists():
        return {"runs": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"runs": []}
    return {"runs": data.get("runs", [])}


def load_run(run_id: str) -> dict[str, Any] | None:
    path = _path(run_id)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
