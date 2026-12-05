"""Deterministic market simulator.

The simulator is intentionally simple, but it is deterministic per symbol /
timeframe / bucket so the UI can be refreshed without the chart jumping around
on every poll. It is **not** a price predictor and must never be presented as
real market data.
"""
from __future__ import annotations

import hashlib
import math
import random
import time
from datetime import datetime, timedelta, timezone
from statistics import pstdev
from typing import Any

from .config import INSTRUMENTS

TF_SECONDS: dict[str, int] = {
    "M15": 15 * 60,
    "H1": 60 * 60,
    "H4": 4 * 60 * 60,
    "D1": 24 * 60 * 60,
}
TF_LABEL: dict[str, str] = {"M15": "15 分钟", "H1": "1 小时", "H4": "4 小时", "D1": "日线"}


def _seed(*parts: Any) -> int:
    raw = ":".join(str(p) for p in parts).encode("utf-8")
    return int(hashlib.sha1(raw).hexdigest()[:12], 16)


def _ema(values: list[float], period: int, digits: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if not values:
        return out
    k = 2 / (period + 1)
    current = values[0]
    out[0] = round(current, digits)
    for i, value in enumerate(values[1:], start=1):
        current = k * value + (1 - k) * current
        out[i] = round(current, digits)
    return out


def _bollinger(values: list[float], period: int, mult: float, digits: int) -> dict[str, list[float | None]]:
    mid: list[float | None] = [None] * len(values)
    upper: list[float | None] = [None] * len(values)
    lower: list[float | None] = [None] * len(values)
    for i in range(len(values)):
        if i + 1 < period:
            continue
        window = values[i + 1 - period : i + 1]
        mean = sum(window) / period
        sd = pstdev(window)
        mid[i] = round(mean, digits)
        upper[i] = round(mean + mult * sd, digits)
        lower[i] = round(mean - mult * sd, digits)
    return {"mid": mid, "upper": upper, "lower": lower}


class MarketSimulator:
    """Small, dependency-free market simulator."""

    def __init__(self) -> None:
        self.symbols = list(INSTRUMENTS.keys())

    # ------------------------------------------------------------------ quotes
    def quote(self, symbol: str) -> dict[str, Any]:
        inst = INSTRUMENTS[symbol]
        digits = int(inst["digits"])
        now = time.time()
        idx = self.symbols.index(symbol)
        phase = now / 53 + idx * 1.7
        base = float(inst["base_price"])
        vol = float(inst["volatility"])

        drift = (math.sin(phase) * 0.55 + math.sin(phase * 2.3 + 1.1) * 0.20) * vol * base
        slow = math.sin(now / 900 + idx) * 0.25 * vol * base
        rng = random.Random(int(now * 5) ^ (idx * 991))
        noise = rng.uniform(-1, 1) * vol * base * 0.18
        mid = base + drift + slow + noise

        spread = float(inst["spread"]) * (1 + 0.30 * max(0.0, math.sin(now / 31 + idx)))
        bid = round(mid - spread / 2, digits)
        ask = round(mid + spread / 2, digits)
        change_pct = round((mid / base - 1) * 100, 2)

        return {
            "symbol": symbol,
            "name": inst["name"],
            "bid": bid,
            "ask": ask,
            "mid": round(mid, digits),
            "spread": round(ask - bid, digits),
            "change_pct": change_pct,
            "day_high": round(max(mid, base) + vol * base * 0.8, digits),
            "day_low": round(min(mid, base) - vol * base * 0.8, digits),
            "session": inst["session"],
            "pip_size": inst["pip_size"],
            "digits": digits,
            "contract_size": inst["contract_size"],
            "pip_value": inst["pip_value"],
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    def quotes(self) -> dict[str, dict[str, Any]]:
        return {s: self.quote(s) for s in self.symbols}

    # ----------------------------------------------------------------- candles
    def candles(self, symbol: str, tf: str = "H1", limit: int = 90) -> dict[str, Any]:
        if symbol not in INSTRUMENTS:
            raise KeyError(f"unknown symbol: {symbol}")
        if tf not in TF_SECONDS:
            raise KeyError(f"unknown timeframe: {tf}")
        limit = max(30, min(int(limit), 240))
        step = TF_SECONDS[tf]
        inst = INSTRUMENTS[symbol]
        digits = int(inst["digits"])
        base = float(inst["base_price"])
        vol = float(inst["volatility"])
        now = time.time()
        bucket = int(now // step)
        rng = random.Random(_seed(symbol, tf, bucket))

        # Generate a path then shift it so the last close tracks the live quote.
        price = base * (1 + rng.uniform(-0.008, 0.008))
        rows: list[dict[str, Any]] = []
        start = datetime.now(timezone.utc) - timedelta(seconds=step * (limit - 1))
        for i in range(limit):
            open_ = price
            move = rng.gauss(0, vol * base * 0.85)
            close = open_ + move
            wick = abs(rng.gauss(0, vol * base * 0.35)) + abs(move) * 0.15
            high = max(open_, close) + wick
            low = min(open_, close) - wick
            volume = rng.randint(120, 1600)
            ts = start + timedelta(seconds=step * i)
            label = ts.strftime("%Y-%m-%d") if tf == "D1" else ts.strftime("%m-%d %H:%M")
            rows.append(
                {
                    "t": label,
                    "iso": ts.isoformat(timespec="minutes"),
                    "o": round(open_, digits),
                    "h": round(high, digits),
                    "l": round(low, digits),
                    "c": round(close, digits),
                    "v": volume,
                }
            )
            price = close

        live = float(self.quote(symbol)["mid"])
        shift = live - rows[-1]["c"]
        for row in rows:
            for key in ("o", "h", "l", "c"):
                row[key] = round(row[key] + shift, digits)

        closes = [r["c"] for r in rows]
        ema20 = _ema(closes, 20, digits)
        ema50 = _ema(closes, 50, digits)
        bb = _bollinger(closes, 20, 2.0, digits)
        atr = _atr(rows, 14, digits)

        return {
            "symbol": symbol,
            "tf": tf,
            "tf_label": TF_LABEL[tf],
            "candles": rows,
            "indicators": {
                "ema20": ema20,
                "ema50": ema50,
                "bb_mid": bb["mid"],
                "bb_upper": bb["upper"],
                "bb_lower": bb["lower"],
                "atr14": atr,
            },
            "meta": {
                "source": "simulator",
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "digits": digits,
            },
        }


def _atr(rows: list[dict[str, Any]], period: int, digits: int) -> float:
    trs: list[float] = []
    prev_close: float | None = None
    for row in rows:
        if prev_close is None:
            tr = row["h"] - row["l"]
        else:
            tr = max(row["h"] - row["l"], abs(row["h"] - prev_close), abs(row["l"] - prev_close))
        trs.append(tr)
        prev_close = row["c"]
    window = trs[-period:]
    return round(sum(window) / len(window), digits)
