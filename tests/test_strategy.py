from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import pytest

from server.backtest import event_timestamps_monotonic, run_strategy_backtest
from server.strategy import (
    BaseStrategy,
    EmaCrossStrategy,
    S1TrendBreakout,
    S2LondonORB,
    S3MeanReversion,
    S4GoldRegime,
    S5Cointegration,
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


def test_s1_trend_breakout_signals() -> None:
    strategy = S1TrendBreakout()
    breakout = StrategyContext(
        ts="2026-12-01T00:00:00+00:00",
        index=0,
        bar={"close": 105.0},
        position=0.0,
        entry=0.0,
        equity=100_000.0,
        features={"donchian_upper": 104.0, "donchian_lower": 98.0, "adx": 25.0, "atr": 2.0},
    )
    signal = strategy.on_bar(breakout)
    assert signal is not None and signal.side == "buy"
    assert signal.stop_loss == 102.0
    assert signal.take_profit == 111.0
    assert "Donchian" in signal.reason

    exit_context = StrategyContext(
        ts="2026-12-01T01:00:00+00:00",
        index=1,
        bar={"close": 97.0},
        position=0.1,
        entry=105.0,
        equity=99_000.0,
        features={"donchian_upper": 104.0, "donchian_lower": 98.0, "adx": 15.0, "atr": 2.0},
    )
    exit_signal = strategy.on_bar(exit_context)
    assert exit_signal is not None and exit_signal.side == "sell"
    assert exit_signal.target_position == 0.0

    weak = StrategyContext(
        ts="2026-12-01T02:00:00+00:00",
        index=2,
        bar={"close": 106.0},
        position=0.0,
        entry=0.0,
        equity=100_000.0,
        features={"donchian_upper": 104.0, "donchian_lower": 98.0, "adx": 15.0, "atr": 2.0},
    )
    assert strategy.on_bar(weak) is None
    assert any(item["id"] == "s1_trend_breakout" for item in strategy_catalog())


def test_s2_london_orb_range_breakout_and_exit() -> None:
    strategy = S2LondonORB(buffer_pips=2, pip_size=0.01)

    def ctx(ts: str, high: float, low: float, close: float, position: float = 0.0):
        return StrategyContext(
            ts=ts,
            index=0,
            bar={"high": high, "low": low, "close": close},
            position=position,
            entry=close,
            equity=100_000.0,
            features={},
        )

    assert strategy.on_bar(ctx("2026-12-01T08:00:00+00:00", 101.0, 99.0, 100.0)) is None
    assert strategy.on_bar(ctx("2026-12-01T08:15:00+00:00", 101.5, 99.5, 100.5)) is None
    buy = strategy.on_bar(ctx("2026-12-01T08:40:00+00:00", 102.8, 101.8, 102.6))
    assert buy is not None and buy.side == "buy"
    assert buy.stop_loss == 99.0
    assert "ORB" in buy.reason
    exit_signal = strategy.on_bar(ctx("2026-12-01T21:00:00+00:00", 102.0, 101.0, 101.5, 0.1))
    assert exit_signal is not None and exit_signal.side == "sell"


def test_s2_filters_block_low_range_and_high_spread() -> None:
    strategy = S2LondonORB(min_range_pips=300, spread_z_limit=3.0)

    def ctx(ts, high, low, close, spread_z=0.0):
        return StrategyContext(
            ts=ts,
            index=0,
            bar={"high": high, "low": low, "close": close},
            position=0.0,
            entry=close,
            equity=100_000.0,
            features={"spread_z": spread_z},
        )

    assert strategy.on_bar(ctx("2026-12-01T08:00:00+00:00", 101.0, 99.0, 100.0)) is None
    assert strategy.on_bar(ctx("2026-12-01T08:40:00+00:00", 102.8, 101.8, 102.6)) is None

    high_spread = S2LondonORB(spread_z_limit=1.0)
    assert high_spread.on_bar(ctx("2026-12-01T08:00:00+00:00", 101.0, 99.0, 100.0, 4.0)) is None
    assert high_spread.on_bar(ctx("2026-12-01T08:40:00+00:00", 102.8, 101.8, 102.6, 4.0)) is None


def test_s3_mean_reversion_long_short_and_exit() -> None:
    strategy = S3MeanReversion()

    def ctx(close, position=0.0, rsi=20.0, lower=96.0, mid=100.0, upper=104.0):
        return StrategyContext(
            ts="2026-12-01T00:00:00+00:00",
            index=0,
            bar={"close": close},
            position=position,
            entry=close,
            equity=100_000.0,
            features={"bb_lower": lower, "bb_mid": mid, "bb_upper": upper, "rsi": rsi, "atr": 2.0},
        )

    long_signal = strategy.on_bar(ctx(95.0, rsi=25.0))
    assert long_signal is not None and long_signal.side == "buy"
    assert long_signal.stop_loss == 92.0
    assert long_signal.take_profit == 100.0
    exit_signal = strategy.on_bar(ctx(100.5, position=0.1, rsi=55.0))
    assert exit_signal is not None and exit_signal.side == "sell"
    short_signal = strategy.on_bar(ctx(105.0, rsi=75.0))
    assert short_signal is not None and short_signal.side == "sell"
    assert strategy.on_bar(ctx(100.0, rsi=50.0)) is None


def test_s4_gold_regime_long_exit_and_short() -> None:
    strategy = S4GoldRegime()

    def ctx(close, position=0.0, regime="trending", adx=25.0, fast=100.0, slow=99.0):
        return StrategyContext(
            ts="2026-12-01T00:00:00+00:00",
            index=0,
            bar={"close": close},
            position=position,
            entry=close,
            equity=100_000.0,
            features={
                "regime": regime,
                "adx": adx,
                "atr": 2.0,
                "dxy_proxy_ret": -0.001,
                "vol_percentile": 0.5,
                "ema_fast": fast,
                "ema_slow": slow,
            },
        )

    long_signal = strategy.on_bar(ctx(101.0))
    assert long_signal is not None and long_signal.side == "buy"
    assert long_signal.stop_loss == 98.0
    assert strategy.on_bar(ctx(100.0, adx=10.0)) is None
    exit_signal = strategy.on_bar(ctx(98.0, position=0.1))
    assert exit_signal is not None and exit_signal.side == "sell"
    short_signal = strategy.on_bar(ctx(98.0, fast=99.0, slow=100.0))
    assert short_signal is not None and short_signal.side == "sell"


def test_s5_cointegration_entry_exit_and_stop() -> None:
    strategy = S5Cointegration()

    def ctx(z, position=0.0):
        return StrategyContext(
            ts="2026-12-01T00:00:00+00:00",
            index=0,
            bar={"close": 1.08},
            position=position,
            entry=1.08,
            equity=100_000.0,
            features={"coint_z": z},
        )

    assert strategy.on_bar(ctx(-2.2)).side == "buy"
    assert strategy.on_bar(ctx(2.2)).side == "sell"
    assert strategy.on_bar(ctx(-0.4, position=0.1)).side == "sell"
    assert strategy.on_bar(ctx(0.4, position=-0.1)).side == "buy"
    assert strategy.on_bar(ctx(-3.6, position=0.1)).side == "sell"
    assert strategy.on_bar(ctx(0.0)) is None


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
