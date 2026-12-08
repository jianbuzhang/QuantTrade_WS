"""Configurable backtest cost model (T3.4)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .config import COSTS, INSTRUMENTS


@dataclass
class CostModel:
    commission_per_lot_round_trip: float = float(COSTS.get("commission_per_lot_round_trip", 7.0))
    slippage_pips: float = float(COSTS.get("slippage_pips_default", 0.2))
    spread_multiplier: float = 1.0
    spread_enabled: bool = True
    slippage_enabled: bool = True
    commission_enabled: bool = True
    swap_enabled: bool = True

    def spread(self, symbol: str, bar_spread: float | None = None) -> float:
        if not self.spread_enabled:
            return 0.0
        if bar_spread is not None and float(bar_spread) > 0:
            return float(bar_spread) * self.spread_multiplier
        return float(INSTRUMENTS[symbol]["typical_spread"]) * self.spread_multiplier

    def execution_price(
        self, symbol: str, side: str, base: float, bar_spread: float | None = None
    ) -> float:
        spread = self.spread(symbol, bar_spread)
        pip = float(INSTRUMENTS[symbol]["pip_size"])
        slip = self.slippage_pips * pip if self.slippage_enabled else 0.0
        if symbol == "XAUUSD" and self.slippage_enabled:
            slip = max(slip, float(COSTS.get("gold_slippage_usd_default", 0.03)))
        digits = int(INSTRUMENTS[symbol]["digits"])
        if side == "buy":
            return round(base + spread / 2 + slip, digits)
        return round(base - spread / 2 - slip, digits)

    def commission(self, symbol: str, qty: float) -> float:
        if not self.commission_enabled:
            return 0.0
        return round(float(qty) * self.commission_per_lot_round_trip / 2, 4)

    def swap(self, symbol: str, side: str, qty: float, days: int) -> float:
        if not self.swap_enabled or days <= 0:
            return 0.0
        table = COSTS.get("swaps", {}).get(symbol, {})
        rate = float(table.get("long", 0) if side == "buy" else table.get("short", 0))
        return round(rate * float(qty) * days, 4)

    def breakdown(
        self,
        symbol: str,
        side: str,
        base: float,
        fill_price: float,
        qty: float,
        bar_spread: float | None = None,
        swap: float = 0.0,
    ) -> dict[str, Any]:
        contract = float(INSTRUMENTS[symbol]["contract_size"])
        spread = self.spread(symbol, bar_spread)
        expected = base + spread / 2 if side == "buy" else base - spread / 2
        spread_cost = abs(expected - base) * contract * float(qty) if self.spread_enabled else 0.0
        slip_cost = (
            abs(fill_price - expected) * contract * float(qty) if self.slippage_enabled else 0.0
        )
        commission = self.commission(symbol, qty)
        total = spread_cost + slip_cost + commission + swap
        return {
            "spread": round(spread_cost, 4),
            "slippage": round(slip_cost, 4),
            "commission": round(commission, 4),
            "swap": round(swap, 4),
            "total": round(total, 4),
        }
