"""Backtest execution engine: next-bar matching, limit/stop, partial fills (T3.3)."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from .account import AccountSimulator
from .backtest import Event, EventBus, _ts
from .config import INSTRUMENTS
from .costs import CostModel


@dataclass
class Order:
    id: str
    side: str
    qty: float
    type: str = "market"
    price: float | None = None
    trigger: float | None = None
    reason: str = ""
    created_index: int = 0
    status: str = "PENDING"
    remaining: float = 0.0
    filled_qty: float = 0.0
    avg_price: float = 0.0
    fills: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class EngineResult:
    events: list[Event]
    orders: list[Order]
    fills: list[dict[str, Any]]
    equity_curve: list[dict[str, Any]]
    trades: list[dict[str, Any]]
    bars: int
    elapsed_ms: float
    final_equity: float
    position: float
    position_entry: float
    costs: list[dict[str, Any]] = field(default_factory=list)
    account: dict[str, Any] = field(default_factory=dict)

    def event_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for event in self.events:
            counts[event.type] = counts.get(event.type, 0) + 1
        return counts

    def cost_summary(self) -> dict[str, float]:
        keys = ("spread", "slippage", "commission", "swap", "total")
        return {key: round(sum(float(item.get(key, 0)) for item in self.costs), 4) for key in keys}


def _new_order(signal: dict[str, Any], index: int) -> Order:
    qty = float(signal.get("qty", 0))
    return Order(
        id=f"BT-{uuid.uuid4().hex[:8].upper()}",
        side=str(signal.get("side", "buy")),
        qty=qty,
        type=str(signal.get("type", "market")),
        price=float(signal["price"]) if signal.get("price") is not None else None,
        trigger=float(signal["trigger"]) if signal.get("trigger") is not None else None,
        reason=str(signal.get("reason", "")),
        created_index=index,
        remaining=qty,
    )


class BacktestEngine:
    def __init__(
        self,
        bars: pd.DataFrame,
        initial_equity: float = 100_000.0,
        fill_ratio: float = 1.0,
        cost_model: CostModel | None = None,
        symbol: str = "XAUUSD",
        features: pd.DataFrame | None = None,
    ) -> None:
        if bars.empty:
            raise ValueError("空 bar 数据集")
        frame = bars.copy()
        frame["ts"] = pd.to_datetime(frame["ts"], utc=True)
        self.frame = frame.sort_values("ts").reset_index(drop=True)
        self.initial_equity = float(initial_equity)
        self.fill_ratio = max(0.01, min(float(fill_ratio), 1.0))
        self.cost_model = cost_model
        self.symbol = symbol.upper()
        self.features = features
        self.bus = EventBus()
        self.orders: list[Order] = []
        self.pending: list[Order] = []
        self.fills: list[dict[str, Any]] = []
        self.trades: list[dict[str, Any]] = []
        self.costs: list[dict[str, Any]] = []
        self.equity_curve: list[dict[str, Any]] = []
        self.position = 0.0
        self.entry = 0.0
        self.entry_ts: pd.Timestamp | None = None
        self.equity = self.initial_equity
        self.account = AccountSimulator(self.initial_equity)
        self._stop_out = False

    def run(
        self, signal_fn: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None
    ) -> EngineResult:
        started = time.perf_counter()
        self.bus.publish("clock_start", _ts(self.frame["ts"].iloc[0]), {"bars": len(self.frame)})
        for index, row in self.frame.iterrows():
            ts = _ts(row["ts"])
            bar = self._bar(row)
            self.bus.publish("bar", ts, {"index": index, "bar": bar})
            self._process_pending(index, ts)
            if signal_fn is not None:
                signal = signal_fn(self._context(index, bar, ts))
                if signal:
                    self.bus.publish("signal", ts, signal)
                    self._submit(signal, index, ts)
            self._mark_to_market(ts, bar)
        for order in self.pending:
            order.status = "EXPIRED"
            self.bus.publish("order_expired", _ts(self.frame["ts"].iloc[-1]), {"order": order.id})
        self.bus.publish("clock_end", _ts(self.frame["ts"].iloc[-1]), {"bars": len(self.frame)})
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        return EngineResult(
            events=self.bus.events,
            orders=self.orders,
            fills=self.fills,
            equity_curve=self.equity_curve,
            trades=self.trades,
            bars=len(self.frame),
            elapsed_ms=elapsed,
            final_equity=round(self.equity, 2),
            position=round(self.position, 4),
            position_entry=round(self.entry, 5),
            costs=self.costs,
            account=self.account.snapshot().__dict__,
        )

    def _bar(self, row: pd.Series) -> dict[str, float]:
        return {
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row.get("volume", 0)),
        }

    def _context(self, index: int, bar: dict[str, float], ts: str) -> dict[str, Any]:
        feature_row: dict[str, Any] = {}
        if self.features is not None and index < len(self.features):
            feature_row = {
                key: value
                for key, value in self.features.iloc[index].to_dict().items()
                if key not in ("ts", "open", "high", "low", "close", "volume", "regime", "spread")
            }
        return {
            "ts": ts,
            "index": index,
            "bar": bar,
            "position": self.position,
            "entry": self.entry,
            "equity": self.equity,
            "features": feature_row,
        }

    def _submit(self, signal: dict[str, Any], index: int, ts: str) -> None:
        order = _new_order(signal, index)
        if (
            order.qty <= 0
            or order.side not in ("buy", "sell")
            or order.type
            not in (
                "market",
                "limit",
                "stop",
            )
        ):
            order.status = "REJECTED"
            self.bus.publish("reject", ts, {"order": order.id, "reason": "invalid signal"})
            self.orders.append(order)
            return
        self.orders.append(order)
        self.pending.append(order)
        self.bus.publish(
            "order",
            ts,
            {
                "order": order.id,
                "side": order.side,
                "qty": order.qty,
                "type": order.type,
                "price": order.price,
                "trigger": order.trigger,
                "reason": order.reason,
            },
        )

    def _process_pending(self, index: int, ts: str) -> None:
        for order in list(self.pending):
            if order.created_index >= index:
                continue
            row = self.frame.iloc[index]
            bar = self._bar(row)
            fill_price = self._fill_price(order, bar)
            if fill_price is None:
                continue
            base_price = fill_price
            bar_spread = (
                float(row["spread"]) if "spread" in row and pd.notna(row["spread"]) else None
            )
            if self.cost_model is not None:
                fill_price = self.cost_model.execution_price(
                    self.symbol, order.side, fill_price, bar_spread
                )
            qty = order.remaining
            if self.fill_ratio < 1.0:
                qty = min(order.remaining, max(0.0001, round(order.qty * self.fill_ratio, 4)))
            self._fill(order, qty, fill_price, ts, index, base_price, bar_spread)
            if order.remaining <= 1e-9:
                order.status = "FILLED"
                self.pending.remove(order)
            else:
                order.status = "PARTIALLY_FILLED"

    def _fill_price(self, order: Order, bar: dict[str, float]) -> float | None:
        if order.type == "market":
            return bar["open"]
        if order.type == "limit":
            if order.price is None:
                return None
            if order.side == "buy" and bar["low"] <= order.price:
                return min(bar["open"], order.price)
            if order.side == "sell" and bar["high"] >= order.price:
                return max(bar["open"], order.price)
            return None
        if order.type == "stop":
            if order.trigger is None:
                return None
            if order.side == "buy" and bar["high"] >= order.trigger:
                return max(bar["open"], order.trigger)
            if order.side == "sell" and bar["low"] <= order.trigger:
                return min(bar["open"], order.trigger)
            return None
        return None

    def _fill(
        self,
        order: Order,
        qty: float,
        price: float,
        ts: str,
        index: int,
        base_price: float,
        bar_spread: float | None,
    ) -> None:
        signed = qty if order.side == "buy" else -qty
        previous = self.position
        closing = previous != 0 and (previous > 0) != (previous + signed > 0)
        swap = 0.0
        if closing and self.cost_model is not None and self.entry_ts is not None:
            days = max(0, (pd.Timestamp(ts) - self.entry_ts).days)
            swap = self.cost_model.swap(self.symbol, order.side, qty, days)
        breakdown = (
            self.cost_model.breakdown(
                self.symbol,
                order.side,
                base_price,
                price,
                qty,
                bar_spread,
                swap,
            )
            if self.cost_model is not None
            else {"spread": 0.0, "slippage": 0.0, "commission": 0.0, "swap": 0.0, "total": 0.0}
        )
        self.costs.append(breakdown)
        self.position = round(previous + signed, 4)
        if previous == 0 and self.position != 0:
            self.entry = price
            self.entry_ts = pd.Timestamp(ts)
        if closing:
            realized = (
                (price - self.entry) * previous * float(INSTRUMENTS[self.symbol]["contract_size"])
            )
            self.trades.append(
                {
                    "ts": ts,
                    "side": order.side,
                    "qty": qty,
                    "price": price,
                    "realized": round(realized, 2),
                    "costs": breakdown["total"],
                    "order_id": order.id,
                }
            )
            self.entry = price if self.position != 0 else 0.0
            self.entry_ts = pd.Timestamp(ts) if self.position != 0 else None
        else:
            realized = 0.0
        self.account.on_fill(
            realized,
            self.position,
            self.entry,
            float(INSTRUMENTS[self.symbol]["contract_size"]),
            price,
        )
        old_filled = order.filled_qty
        order.filled_qty = round(old_filled + qty, 4)
        order.avg_price = round((order.avg_price * old_filled + price * qty) / order.filled_qty, 5)
        order.remaining = round(order.remaining - qty, 4)
        fill = {
            "ts": ts,
            "order_id": order.id,
            "side": order.side,
            "qty": qty,
            "price": price,
            "base_price": base_price,
            "remaining": order.remaining,
            "index": index,
            "costs": breakdown,
        }
        order.fills.append(fill)
        self.fills.append(fill)
        self.bus.publish("fill", ts, fill)

    def _mark_to_market(self, ts: str, bar: dict[str, float]) -> None:
        total_costs = sum(item["total"] for item in self.costs)
        snapshot = self.account.mark(
            bar["close"],
            float(INSTRUMENTS[self.symbol]["contract_size"]),
            total_costs,
        )
        self.equity = snapshot.equity
        self.equity_curve.append(
            {
                "ts": ts,
                "equity": snapshot.equity,
                "balance": snapshot.balance,
                "margin_used": snapshot.margin_used,
                "free_margin": snapshot.free_margin,
                "margin_level": snapshot.margin_level,
                "position": snapshot.position,
                "close": bar["close"],
            }
        )
        self.bus.publish(
            "account",
            ts,
            {
                "equity": snapshot.equity,
                "balance": snapshot.balance,
                "margin_used": snapshot.margin_used,
                "free_margin": snapshot.free_margin,
                "margin_level": snapshot.margin_level,
                "position": snapshot.position,
            },
        )
        if snapshot.stop_out and not self._stop_out:
            self._stop_out = True
            self.bus.publish(
                "stop_out",
                ts,
                {"equity": snapshot.equity, "margin_level": snapshot.margin_level},
            )
