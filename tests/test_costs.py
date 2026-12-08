from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd

from server.backtest_engine import BacktestEngine
from server.costs import CostModel


def bars(rows: int = 6) -> pd.DataFrame:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    close = [100 + i for i in range(rows)]
    return pd.DataFrame(
        {
            "ts": pd.date_range(start, periods=rows, freq="1h", tz=UTC),
            "open": close,
            "high": [value + 0.5 for value in close],
            "low": [value - 0.5 for value in close],
            "close": close,
            "volume": [1000] * rows,
            "spread": [0.2] * rows,
        }
    )


def test_cost_model_breakdown_and_engine_summary() -> None:
    model = CostModel(commission_per_lot_round_trip=7.0, slippage_pips=0.2)
    result = BacktestEngine(
        bars(),
        initial_equity=100_000,
        cost_model=model,
        symbol="XAUUSD",
    ).run(lambda ctx: {"side": "buy", "qty": 1.0, "type": "market"} if ctx["index"] == 0 else None)
    assert result.fills
    fill = result.fills[0]
    assert fill["price"] > fill["base_price"]
    costs = fill["costs"]
    assert costs["spread"] > 0
    assert costs["slippage"] > 0
    assert costs["commission"] == 3.5
    assert costs["total"] == round(
        costs["spread"] + costs["slippage"] + costs["commission"] + costs["swap"], 4
    )
    summary = result.cost_summary()
    assert summary["total"] > 0
    assert result.final_equity < 100_000


def test_cost_model_swap_and_configuration() -> None:
    model = CostModel()
    assert model.swap("XAUUSD", "buy", 1.0, 2) == -37.0
    assert model.swap("XAUUSD", "sell", 1.0, 1) == 6.2
    disabled = CostModel(spread_enabled=False, slippage_enabled=False, commission_enabled=False)
    assert disabled.execution_price("XAUUSD", "buy", 100.0) == 100.0
    assert disabled.breakdown("XAUUSD", "buy", 100.0, 100.0, 1.0)["total"] == 0.0
