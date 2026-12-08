"""Event-driven backtest kernel (T3.1) and strategy integration (T3.2)."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import pandas as pd

from .features import compute_feature_set
from .strategy import Strategy, StrategyContext


@dataclass
class Event:
    seq: int
    ts: str
    type: str
    payload: dict[str, Any] = field(default_factory=dict)


class EventBus:
    def __init__(self) -> None:
        self.events: list[Event] = []
        self._handlers: dict[str, list[Callable[[Event], None]]] = {}

    def subscribe(self, event_type: str, handler: Callable[[Event], None]) -> None:
        self._handlers.setdefault(event_type, []).append(handler)

    def publish(self, event_type: str, ts: str, payload: dict[str, Any] | None = None) -> Event:
        event = Event(seq=len(self.events) + 1, ts=ts, type=event_type, payload=payload or {})
        self.events.append(event)
        for handler in self._handlers.get(event_type, ()):
            handler(event)
        return event


@dataclass
class BacktestResult:
    events: list[Event]
    bars: int
    signals: int
    fills: int
    elapsed_ms: float
    final_equity: float

    def event_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for event in self.events:
            counts[event.type] = counts.get(event.type, 0) + 1
        return counts


def _ts(value: Any) -> str:
    stamp = pd.Timestamp(value)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    return stamp.isoformat()


def run_event_backtest(
    bars: pd.DataFrame,
    signal_fn: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
    initial_equity: float = 100_000.0,
    features: pd.DataFrame | None = None,
) -> BacktestResult:
    """Replay bars in chronological order and emit typed events.

    ``signal_fn`` receives a context dict (ts/bar/index/equity) and may return
    a signal with ``side``, ``qty``, ``stop_loss``, ``take_profit``, ``reason``.
    T3.1 deliberately keeps matching simple; T3.3 replaces it with a full
    execution model.
    """
    if bars.empty:
        raise ValueError("空 bar 数据集")
    frame = bars.copy()
    frame["ts"] = pd.to_datetime(frame["ts"], utc=True)
    frame = frame.sort_values("ts").reset_index(drop=True)
    bus = EventBus()
    started = time.perf_counter()
    equity = float(initial_equity)
    position = 0.0
    entry = 0.0
    signals = 0
    fills = 0
    bus.publish("clock_start", _ts(frame["ts"].iloc[0]), {"bars": len(frame)})
    for index, row in frame.iterrows():
        ts = _ts(row["ts"])
        bar = {
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row.get("volume", 0)),
        }
        bus.publish("bar", ts, {"index": index, "bar": bar})
        if signal_fn is not None:
            feature_row: dict[str, Any] = {}
            if features is not None and index < len(features):
                feature_row = {
                    key: value
                    for key, value in features.iloc[index].to_dict().items()
                    if key not in ("ts", "open", "high", "low", "close", "volume", "regime")
                }
            context = {
                "ts": ts,
                "index": index,
                "bar": bar,
                "position": position,
                "entry": entry,
                "equity": equity,
                "features": feature_row,
            }
            signal = signal_fn(context)
            if signal:
                signals += 1
                bus.publish("signal", ts, signal)
                qty = float(signal.get("qty", 1.0))
                side = str(signal.get("side", "buy"))
                bus.publish("order", ts, {"side": side, "qty": qty, "reason": signal.get("reason")})
                signed = qty if side == "buy" else -qty
                previous = position
                position += signed
                if previous == 0 and position != 0:
                    entry = bar["close"]
                elif position == 0:
                    entry = 0.0
                fills += 1
                bus.publish(
                    "fill",
                    ts,
                    {
                        "side": side,
                        "qty": qty,
                        "price": bar["close"],
                        "position": round(position, 4),
                    },
                )
        unrealized = (bar["close"] - entry) * position if position else 0.0
        equity = float(initial_equity) + unrealized
        bus.publish("account", ts, {"equity": round(equity, 2), "position": round(position, 4)})
    bus.publish("clock_end", _ts(frame["ts"].iloc[-1]), {"bars": len(frame)})
    elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
    return BacktestResult(
        events=bus.events,
        bars=len(frame),
        signals=signals,
        fills=fills,
        elapsed_ms=elapsed_ms,
        final_equity=round(equity, 2),
    )


def event_timestamps_monotonic(events: list[Event]) -> bool:
    return all(
        datetime.fromisoformat(left.ts) <= datetime.fromisoformat(right.ts)
        for left, right in zip(events, events[1:], strict=False)
    )


def run_strategy_backtest(
    bars: pd.DataFrame,
    strategy: Strategy,
    initial_equity: float = 100_000.0,
) -> BacktestResult:
    """Run a Strategy through the event kernel without exposing internals."""
    features = compute_feature_set(bars).frame

    def signal_fn(context: dict[str, Any]) -> dict[str, Any] | None:
        signal = strategy.on_bar(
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

    return run_event_backtest(
        bars,
        signal_fn=signal_fn,
        initial_equity=initial_equity,
        features=features,
    )
