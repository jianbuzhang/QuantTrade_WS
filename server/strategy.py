"""Strategy interface (T3.2) reusable by backtest and future live runner."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

import pandas as pd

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
    order_type: str = "market"
    price: float | None = None
    trigger: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "side": self.side,
            "qty": self.qty,
            "reason": self.reason,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "target_position": self.target_position,
            "type": self.order_type,
            "price": self.price,
            "trigger": self.trigger,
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


STATES = ("idle", "ready", "in_position", "paused", "stopped")


class StrategyValidationError(ValueError):
    pass


class BaseStrategy(Strategy):
    """Strategy base with state machine, signal validation and event log."""

    def __init__(self) -> None:
        self.state = "idle"
        self.events: list[dict[str, Any]] = []

    def set_state(self, state: str) -> None:
        if state not in STATES:
            raise ValueError(f"未知策略状态：{state}")
        self.events.append({"ts": None, "event": "state", "from": self.state, "to": state})
        self.state = state

    def validate_signal(self, signal: Signal, context: StrategyContext) -> None:
        if signal.side not in ("buy", "sell"):
            raise StrategyValidationError("side 必须为 buy/sell")
        if signal.qty <= 0:
            raise StrategyValidationError("qty 必须大于 0")
        if signal.order_type not in ("market", "limit", "stop"):
            raise StrategyValidationError("order_type 必须为 market/limit/stop")
        if signal.order_type == "limit" and not signal.price:
            raise StrategyValidationError("限价信号必须提供 price")
        if signal.order_type == "stop" and not signal.trigger:
            raise StrategyValidationError("止损信号必须提供 trigger")
        close = float(context.bar["close"])
        if signal.stop_loss is not None:
            if signal.side == "buy" and signal.stop_loss >= close:
                raise StrategyValidationError("buy 止损必须低于当前价")
            if signal.side == "sell" and signal.stop_loss <= close:
                raise StrategyValidationError("sell 止损必须高于当前价")

    def on_bar(self, context: StrategyContext) -> Signal | None:
        if self.state == "stopped":
            return None
        signal = self.generate(context)
        if signal is not None:
            self.validate_signal(signal, context)
            self.events.append(
                {
                    "ts": context.ts,
                    "event": "signal",
                    "side": signal.side,
                    "qty": signal.qty,
                    "reason": signal.reason,
                }
            )
        return signal

    @abstractmethod
    def generate(self, context: StrategyContext) -> Signal | None:
        """Generate a validated signal from context."""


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


class S1TrendBreakout(BaseStrategy):
    name = "s1_trend_breakout"
    params_schema = {
        "donchian_period": "Donchian 周期",
        "adx_threshold": "ADX 过滤阈值",
        "atr_multiple": "ATR 止损倍数",
        "qty": "下单手数",
    }

    def __init__(
        self,
        donchian_period: int = 55,
        adx_threshold: float = 20.0,
        atr_multiple: float = 1.5,
        qty: float = 0.1,
    ) -> None:
        super().__init__()
        self.params = {
            "donchian_period": donchian_period,
            "adx_threshold": adx_threshold,
            "atr_multiple": atr_multiple,
            "qty": qty,
        }

    def generate(self, context: StrategyContext) -> Signal | None:
        upper = context.features.get("donchian_upper")
        lower = context.features.get("donchian_lower")
        adx = context.features.get("adx")
        atr = context.features.get("atr")
        if upper is None or lower is None or adx is None or atr is None or atr <= 0:
            return None
        close = float(context.bar["close"])
        qty = float(self.params["qty"])
        multiple = float(self.params["atr_multiple"])
        if context.position <= 0 and close > upper and adx >= float(self.params["adx_threshold"]):
            return Signal(
                side="buy",
                qty=qty,
                stop_loss=round(close - multiple * atr, 5),
                take_profit=round(close + multiple * 2 * atr, 5),
                reason=f"Donchian breakout close={close:.4f} upper={upper:.4f} adx={adx:.1f}",
                target_position=qty,
            )
        if context.position > 0 and close < lower:
            return Signal(
                side="sell",
                qty=min(qty, context.position),
                reason=f"Donchian exit close={close:.4f} lower={lower:.4f}",
                target_position=0.0,
            )
        return None


class S2LondonORB(BaseStrategy):
    name = "s2_london_orb"
    params_schema = {
        "session_hour": "伦敦开盘小时（UTC）",
        "range_minutes": "开盘区间分钟",
        "buffer_pips": "突破缓冲 pips",
        "qty": "下单手数",
        "exit_hour": "日内平仓小时（UTC）",
        "pip_size": "pip 大小",
        "min_range_pips": "最小开盘区间 pips",
        "max_range_pips": "最大开盘区间 pips",
        "spread_z_limit": "点差 z-score 上限",
    }

    def __init__(
        self,
        session_hour: int = 8,
        range_minutes: int = 30,
        buffer_pips: float = 2.0,
        qty: float = 0.1,
        exit_hour: int = 21,
        pip_size: float = 0.01,
        min_range_pips: float = 5.0,
        max_range_pips: float = 500.0,
        spread_z_limit: float = 3.0,
    ) -> None:
        super().__init__()
        self.params = {
            "session_hour": session_hour,
            "range_minutes": range_minutes,
            "buffer_pips": buffer_pips,
            "qty": qty,
            "exit_hour": exit_hour,
            "pip_size": pip_size,
            "min_range_pips": min_range_pips,
            "max_range_pips": max_range_pips,
            "spread_z_limit": spread_z_limit,
        }
        self._day = None
        self._range_high: float | None = None
        self._range_low: float | None = None
        self._entered = False
        self._blocked = False

    def generate(self, context: StrategyContext) -> Signal | None:
        stamp = pd.Timestamp(context.ts)
        day = stamp.date()
        if day != self._day:
            self._day = day
            self._range_high = None
            self._range_low = None
            self._entered = False
            self._blocked = False
        hour = stamp.hour
        minute = stamp.minute
        session_hour = int(self.params["session_hour"])
        range_end = session_hour * 60 + int(self.params["range_minutes"])
        current = hour * 60 + minute
        if session_hour * 60 <= current < range_end:
            high = float(context.bar["high"])
            low = float(context.bar["low"])
            self._range_high = high if self._range_high is None else max(self._range_high, high)
            self._range_low = low if self._range_low is None else min(self._range_low, low)
            return None
        if self._entered and (hour >= int(self.params["exit_hour"]) or hour < session_hour):
            return Signal(
                side="sell",
                qty=min(float(self.params["qty"]), context.position),
                reason="ORB session exit",
                target_position=0.0,
            )
        if self._range_high is None or self._range_low is None or self._entered:
            return None
        if self._blocked:
            return None
        range_pips = abs(self._range_high - self._range_low) / float(self.params["pip_size"])
        spread_z = float(context.features.get("spread_z", 0.0))
        if (
            range_pips < float(self.params["min_range_pips"])
            or range_pips > float(self.params["max_range_pips"])
            or spread_z > float(self.params["spread_z_limit"])
        ):
            self._blocked = True
            return None
        if hour >= int(self.params["exit_hour"]):
            return None
        close = float(context.bar["close"])
        buffer = float(self.params["buffer_pips"]) * float(self.params["pip_size"])
        qty = float(self.params["qty"])
        if close > self._range_high + buffer:
            self._entered = True
            risk = max(0.01, close - self._range_low)
            return Signal(
                side="buy",
                qty=qty,
                stop_loss=round(self._range_low, 5),
                take_profit=round(close + risk * 1.5, 5),
                reason=f"ORB long breakout {self._range_high:.4f}+{buffer:.4f}",
                target_position=qty,
            )
        if close < self._range_low - buffer:
            self._entered = True
            risk = max(0.01, self._range_high - close)
            return Signal(
                side="sell",
                qty=qty,
                stop_loss=round(self._range_high, 5),
                take_profit=round(close - risk * 1.5, 5),
                reason=f"ORB short breakout {self._range_low:.4f}-{buffer:.4f}",
                target_position=-qty,
            )
        return None


class S3MeanReversion(BaseStrategy):
    name = "s3_mean_reversion"
    params_schema = {
        "rsi_low": "RSI 超卖阈值",
        "rsi_high": "RSI 超买阈值",
        "atr_multiple": "ATR 止损倍数",
        "qty": "下单手数",
    }

    def __init__(
        self,
        rsi_low: float = 30.0,
        rsi_high: float = 70.0,
        atr_multiple: float = 1.5,
        qty: float = 0.1,
    ) -> None:
        super().__init__()
        self.params = {
            "rsi_low": rsi_low,
            "rsi_high": rsi_high,
            "atr_multiple": atr_multiple,
            "qty": qty,
        }

    def generate(self, context: StrategyContext) -> Signal | None:
        lower = context.features.get("bb_lower")
        upper = context.features.get("bb_upper")
        mid = context.features.get("bb_mid")
        rsi = context.features.get("rsi")
        atr = context.features.get("atr")
        if lower is None or upper is None or mid is None or rsi is None or atr is None or atr <= 0:
            return None
        lower = float(lower)
        upper = float(upper)
        mid = float(mid)
        rsi = float(rsi)
        atr = float(atr)
        close = float(context.bar["close"])
        qty = float(self.params["qty"])
        multiple = float(self.params["atr_multiple"])
        if context.position <= 0 and close < lower and rsi < float(self.params["rsi_low"]):
            return Signal(
                side="buy",
                qty=qty,
                stop_loss=round(close - multiple * atr, 5),
                take_profit=round(mid, 5),
                reason=f"mean reversion long close={close:.4f} lower={lower:.4f} rsi={rsi:.1f}",
                target_position=qty,
            )
        if context.position > 0 and (close >= mid or rsi > float(self.params["rsi_high"])):
            return Signal(
                side="sell",
                qty=min(qty, context.position),
                reason=f"mean reversion exit close={close:.4f} mid={mid:.4f} rsi={rsi:.1f}",
                target_position=0.0,
            )
        if context.position == 0 and close > upper and rsi > float(self.params["rsi_high"]):
            return Signal(
                side="sell",
                qty=qty,
                stop_loss=round(close + multiple * atr, 5),
                take_profit=round(mid, 5),
                reason=f"mean reversion short close={close:.4f} upper={upper:.4f} rsi={rsi:.1f}",
                target_position=-qty,
            )
        return None


class S4GoldRegime(BaseStrategy):
    name = "s4_gold_regime"
    params_schema = {
        "adx_threshold": "趋势强度阈值",
        "dxy_limit": "美元逆风容忍度",
        "vol_limit": "波动分位上限",
        "atr_multiple": "ATR 止损倍数",
        "qty": "下单手数",
    }

    def __init__(
        self,
        adx_threshold: float = 18.0,
        dxy_limit: float = 0.002,
        vol_limit: float = 0.95,
        atr_multiple: float = 1.5,
        qty: float = 0.1,
    ) -> None:
        super().__init__()
        self.params = {
            "adx_threshold": adx_threshold,
            "dxy_limit": dxy_limit,
            "vol_limit": vol_limit,
            "atr_multiple": atr_multiple,
            "qty": qty,
        }

    def generate(self, context: StrategyContext) -> Signal | None:
        regime = context.features.get("regime")
        adx = context.features.get("adx")
        atr = context.features.get("atr")
        dxy = context.features.get("dxy_proxy_ret", 0.0)
        vol_pct = context.features.get("vol_percentile", 0.5)
        fast = context.features.get("ema_fast")
        slow = context.features.get("ema_slow")
        if regime is None or adx is None or atr is None or atr <= 0 or fast is None or slow is None:
            return None
        close = float(context.bar["close"])
        qty = float(self.params["qty"])
        multiple = float(self.params["atr_multiple"])
        trend_ok = float(adx) >= float(self.params["adx_threshold"])
        vol_ok = float(vol_pct) <= float(self.params["vol_limit"])
        if context.position > 0 and (regime == "ranging" or close < float(slow)):
            return Signal(
                side="sell",
                qty=min(qty, context.position),
                reason=f"S4 regime exit close={close:.4f} regime={regime}",
                target_position=0.0,
            )
        if context.position < 0 and (regime == "ranging" or close > float(slow)):
            return Signal(
                side="buy",
                qty=min(qty, abs(context.position)),
                reason=f"S4 regime exit close={close:.4f} regime={regime}",
                target_position=0.0,
            )
        if context.position != 0 or not (trend_ok and vol_ok):
            return None
        if regime == "trending" and close > float(fast) >= float(slow):
            return Signal(
                side="buy",
                qty=qty,
                stop_loss=round(close - multiple * float(atr), 5),
                take_profit=round(close + multiple * 2 * float(atr), 5),
                reason=f"S4 long trend adx={float(adx):.1f} dxy={float(dxy):.5f}",
                target_position=qty,
            )
        if regime == "trending" and close < float(fast) <= float(slow):
            return Signal(
                side="sell",
                qty=qty,
                stop_loss=round(close + multiple * float(atr), 5),
                take_profit=round(close - multiple * 2 * float(atr), 5),
                reason=f"S4 short trend adx={float(adx):.1f} dxy={float(dxy):.5f}",
                target_position=-qty,
            )
        return None


class S5Cointegration(BaseStrategy):
    name = "s5_cointegration"
    params_schema = {
        "entry_z": "入场 z-score",
        "exit_z": "离场 z-score",
        "stop_z": "止损 z-score",
        "qty": "下单手数",
    }

    def __init__(
        self,
        entry_z: float = 2.0,
        exit_z: float = 0.5,
        stop_z: float = 3.5,
        qty: float = 0.1,
    ) -> None:
        super().__init__()
        self.params = {
            "entry_z": entry_z,
            "exit_z": exit_z,
            "stop_z": stop_z,
            "qty": qty,
        }

    def generate(self, context: StrategyContext) -> Signal | None:
        z = context.features.get("coint_z")
        if z is None or pd.isna(z):
            return None
        z = float(z)
        qty = float(self.params["qty"])
        exit_z = float(self.params["exit_z"])
        stop_z = float(self.params["stop_z"])
        if context.position > 0 and (z >= -exit_z or z <= -stop_z):
            return Signal(
                side="sell",
                qty=min(qty, context.position),
                reason=f"S5 long exit z={z:.2f}",
                target_position=0.0,
            )
        if context.position < 0 and (z <= exit_z or z >= stop_z):
            return Signal(
                side="buy",
                qty=min(qty, abs(context.position)),
                reason=f"S5 short exit z={z:.2f}",
                target_position=0.0,
            )
        if context.position != 0:
            return None
        if z <= -float(self.params["entry_z"]):
            return Signal(
                side="buy",
                qty=qty,
                reason=f"S5 long spread z={z:.2f}",
                target_position=qty,
            )
        if z >= float(self.params["entry_z"]):
            return Signal(
                side="sell",
                qty=qty,
                reason=f"S5 short spread z={z:.2f}",
                target_position=-qty,
            )
        return None


STRATEGIES: dict[str, type[Strategy]] = {
    "ema_cross": EmaCrossStrategy,
    "s1_trend_breakout": S1TrendBreakout,
    "s2_london_orb": S2LondonORB,
    "s3_mean_reversion": S3MeanReversion,
    "s4_gold_regime": S4GoldRegime,
    "s5_cointegration": S5Cointegration,
}


def strategy_catalog() -> list[dict[str, Any]]:
    return [
        {
            "id": key,
            "name": cls.name,
            "params_schema": dict(cls.params_schema),
            "states": list(STATES),
        }
        for key, cls in STRATEGIES.items()
    ]


def strategy_spec() -> dict[str, Any]:
    return {
        "version": "v1",
        "states": list(STATES),
        "signal_fields": [
            "side",
            "qty",
            "reason",
            "stop_loss",
            "take_profit",
            "target_position",
            "order_type",
            "price",
            "trigger",
        ],
        "strategies": strategy_catalog(),
    }
