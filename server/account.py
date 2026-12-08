"""Backtest account and margin simulation (T3.5)."""

from __future__ import annotations

from dataclasses import dataclass

from .config import ACCOUNT


@dataclass
class AccountSnapshot:
    balance: float
    equity: float
    margin_used: float
    free_margin: float
    margin_level: float
    position: float
    margin_call: bool
    stop_out: bool


class AccountSimulator:
    def __init__(self, initial_balance: float = 100_000.0, leverage: float | None = None) -> None:
        self.initial_balance = float(initial_balance)
        self.balance = float(initial_balance)
        self.leverage = float(leverage or ACCOUNT.get("leverage", 30))
        self.equity = self.balance
        self.position = 0.0
        self.entry = 0.0
        self.margin_used = 0.0
        self.free_margin = self.balance
        self.margin_level = 0.0
        self.margin_call = False
        self.stop_out = False
        self.peak_equity = self.balance
        self.max_drawdown_pct = 0.0
        self.realized_pnl = 0.0

    def on_fill(
        self, realized: float, position: float, entry: float, contract: float, price: float
    ) -> AccountSnapshot:
        self.realized_pnl += float(realized)
        self.balance += float(realized)
        self.position = round(float(position), 4)
        self.entry = float(entry)
        self.margin_used = self._margin(self.position, self.entry, contract)
        self.mark(price, contract)
        return self.snapshot()

    def mark(self, price: float, contract: float, costs: float = 0.0) -> AccountSnapshot:
        unrealized = (
            (float(price) - self.entry) * self.position * float(contract) if self.position else 0.0
        )
        self.equity = self.balance + unrealized - float(costs)
        self.margin_used = self._margin(self.position, self.entry, contract)
        self.free_margin = self.equity - self.margin_used
        self.margin_level = self.equity / self.margin_used * 100 if self.margin_used > 0 else 0.0
        self.margin_call = self.margin_used > 0 and self.margin_level < 100
        self.stop_out = self.margin_used > 0 and self.margin_level < 50
        self.peak_equity = max(self.peak_equity, self.equity)
        if self.peak_equity > 0:
            self.max_drawdown_pct = max(
                self.max_drawdown_pct,
                (self.peak_equity - self.equity) / self.peak_equity * 100,
            )
        return self.snapshot()

    def snapshot(self) -> AccountSnapshot:
        return AccountSnapshot(
            balance=round(self.balance, 2),
            equity=round(self.equity, 2),
            margin_used=round(self.margin_used, 2),
            free_margin=round(self.free_margin, 2),
            margin_level=round(self.margin_level, 2),
            position=round(self.position, 4),
            margin_call=self.margin_call,
            stop_out=self.stop_out,
        )

    def _margin(self, position: float, entry: float, contract: float) -> float:
        if not position or not entry:
            return 0.0
        return abs(position) * entry * contract / self.leverage
