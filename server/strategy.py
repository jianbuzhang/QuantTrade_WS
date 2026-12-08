"""Strategy interface (T3.2) reusable by backtest and future live runner."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

Side = Literal["buy", "sell"]


@dataclass
class StrategyContext:
    ts: str
    index: int
    bar: dict[str, float]
    position: float
    entry: float
    equity: float
    features: dict[str, float] = field(default_factory=dict)


@dataclass
class Signal:
    side: Side
    qty: float
    reason: str
    stop_loss: float | None = None
    take_profit: float | None = None
    target_position: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "side": self.side,
            "qty": self.qty,
            "reason": self.reason,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "target_position": self.target_position,
        }


class Strategy(ABC):
    name = "base"
    params: dict[str, Any] = {}
    params_schema: dict[str, str] = {}

    @abstractmethod
    def on_bar(self, context: StrategyContext) -> Signal | None:
        """Return a signal or None; must not access backtester internals."""

    def snapshot(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "params": dict(self.params),
            "params_schema": dict(self.params_schema),
        }


class EmaCrossStrategy(Strategy):
    name = "ema_cross"
    params_schema = {"fast": "EMA 快线周期", "slow": "EMA 慢线周期", "qty": "下单手数"}

    def __init__(self, fast: int = 20, slow: int = 50, qty: float = 0.1) -> None:
        self.params = {"fast": fast, "slow": slow, "qty": qty}

    def on_bar(self, context: StrategyContext) -> Signal | None:
        fast = context.features.get("ema_fast")
        slow = context.features.get("ema_slow")
        if fast is None or slow is None:
            return None
        qty = float(self.params["qty"])
        close = float(context.bar["close"])
        if context.position <= 0 and fast > slow:
            return Signal(
                side="buy",
                qty=qty,
                stop_loss=round(close * 0.99, 5),
                take_profit=round(close * 1.02, 5),
                reason=f"ema_fast {fast:.4f} > ema_slow {slow:.4f}",
                target_position=qty,
            )
        if context.position > 0 and fast < slow:
            return Signal(
                side="sell",
                qty=min(qty, context.position),
                stop_loss=None,
                take_profit=None,
                reason=f"ema_fast {fast:.4f} < ema_slow {slow:.4f}",
                target_position=0.0,
            )
        return None


STRATEGIES: dict[str, type[Strategy]] = {"ema_cross": EmaCrossStrategy}


def strategy_catalog() -> list[dict[str, Any]]:
    return [
        {
            "id": key,
            "name": cls.name,
            "params_schema": dict(cls.params_schema),
        }
        for key, cls in STRATEGIES.items()
    ]
