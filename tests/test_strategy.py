from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import pytest

from server.backtest import event_timestamps_monotonic, run_strategy_backtest
from server.strategy import (
    BaseStrategy,
    EmaCrossStrategy,
    Signal,
    StrategyContext,
    StrategyValidationError,
    strategy_catalog,
    strategy_spec,
)


def bars(rows: int = 160) -> pd.DataFrame:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    close = [100 + i * 0.03 + (i % 20) * 0.2 for i in range(rows)]
    return pd.DataFrame(
        {
            "ts": pd.date_range(start, periods=rows, freq="1h", tz=UTC),
            "open": close,
            "high": [value + 0.2 for value in close],
            "low": [value - 0.2 for value in close],
            "close": close,
            "volume": [100] * rows,
        }
    )


def context(fast: float, slow: float, position: float = 0.0) -> StrategyContext:
    return StrategyContext(
        ts="2026-12-01T00:00:00+00:00",
        index=0,
        bar={"close": 100.0},
        position=position,
        entry=100.0,
        equity=100_000.0,
        features={"ema_fast": fast, "ema_slow": slow},
    )


def test_strategy_interface_signals_without_backtester() -> None:
    strategy = EmaCrossStrategy(fast=20, slow=50, qty=0.2)
    buy = strategy.on_bar(context(101, 100))
    assert buy is not None and buy.side == "buy" and buy.qty == 0.2
    assert buy.target_position == 0.2
    assert "ema_fast" in buy.reason

    sell = strategy.on_bar(context(99, 100, position=0.2))
    assert sell is not None and sell.side == "sell"
    assert sell.qty == 0.2
    assert strategy.on_bar(context(99, 100, position=0)) is None
    assert strategy.on_bar(context(100, 100)) is None
    assert strategy.snapshot()["params"]["fast"] == 20


def test_strategy_runs_through_event_kernel() -> None:
    strategy = EmaCrossStrategy(fast=5, slow=20, qty=0.1)
    result = run_strategy_backtest(bars(), strategy)
    assert result.bars == 160
    assert result.signals > 0
    assert result.fills > 0
    assert event_timestamps_monotonic(result.events)
    assert {"signal", "order", "fill", "account"} <= set(result.event_counts())


def test_strategy_catalog() -> None:
    catalog = strategy_catalog()
    assert catalog[0]["id"] == "ema_cross"
    assert "fast" in catalog[0]["params_schema"]


class DummyStrategy(BaseStrategy):
    name = "dummy"
    params_schema = {"qty": "数量"}

    def generate(self, context: StrategyContext) -> Signal | None:
        return Signal(
            side="buy",
            qty=0.1,
            reason="dummy",
            stop_loss=context.bar["close"] - 1,
            take_profit=context.bar["close"] + 2,
        )


def test_base_strategy_state_machine_and_validation() -> None:
    strategy = DummyStrategy()
    assert strategy.state == "idle"
    strategy.set_state("ready")
    signal = strategy.on_bar(context(101, 100))
    assert signal is not None
    assert strategy.events[-1]["event"] == "signal"
    strategy.set_state("stopped")
    assert strategy.on_bar(context(101, 100)) is None
    with pytest.raises(StrategyValidationError):
        strategy.state = "ready"
        strategy.validate_signal(Signal(side="buy", qty=0, reason="bad"), context(101, 100))
    spec = strategy_spec()
    assert "signal_fields" in spec
    assert "in_position" in spec["states"]
