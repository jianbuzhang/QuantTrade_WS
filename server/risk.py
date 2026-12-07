"""Risk parameter catalog, position sizing and small risk helpers."""

from __future__ import annotations

import statistics
from typing import Any

from .config import INSTRUMENTS, LIMITS

RISK_RULES: list[dict[str, Any]] = [
    {"id": "symbol", "label": "品种可交易", "level": "fail"},
    {"id": "routing", "label": "订单路由已配置", "level": "fail"},
    {"id": "limit_price", "label": "限价单价格", "level": "fail"},
    {"id": "trigger_price", "label": "止损单触发价", "level": "fail"},
    {"id": "stop_limit_price", "label": "止损限价", "level": "fail"},
    {"id": "trigger_side", "label": "触发价方向", "level": "fail"},
    {"id": "qty", "label": "手数范围", "level": "fail"},
    {"id": "kill_switch", "label": "Kill Switch", "level": "fail"},
    {"id": "circuit_breaker", "label": "账户级熔断", "level": "fail"},
    {"id": "reconciliation", "label": "账本对账", "level": "fail"},
    {"id": "account_sync", "label": "账户同步", "level": "fail"},
    {"id": "stale_tick", "label": "行情新鲜度", "level": "fail"},
    {"id": "spread", "label": "绝对点差", "level": "warn"},
    {"id": "spread_z", "label": "点差 z-score", "level": "warn"},
    {"id": "open_positions", "label": "持仓数量", "level": "fail"},
    {"id": "stop_loss", "label": "必须止损", "level": "fail"},
    {"id": "sl_side", "label": "止损方向", "level": "fail"},
    {"id": "tp_side", "label": "止盈方向", "level": "fail"},
    {"id": "news_window", "label": "新闻窗口", "level": "warn"},
    {"id": "market_open", "label": "市场开放", "level": "fail"},
    {"id": "price_protection", "label": "价格保护", "level": "fail"},
    {"id": "environment", "label": "环境限制", "level": "warn"},
    {"id": "risk_pct", "label": "单笔风险预算", "level": "fail"},
    {"id": "margin", "label": "保证金充足", "level": "fail"},
]


def position_size(
    symbol: str,
    entry: float,
    stop: float,
    *,
    risk_pct: float | None = None,
    equity: float | None = None,
    atr: float | None = None,
) -> dict[str, Any]:
    inst = INSTRUMENTS[symbol.upper()]
    pip_size = float(inst["pip_size"])
    pip_value = float(inst["pip_value"])
    max_lot = float(inst.get("max_lot", 20))
    risk_pct = float(risk_pct if risk_pct is not None else LIMITS["per_trade_risk_pct"])
    equity = float(equity if equity is not None else 100_000.0)
    stop_distance = abs(float(entry) - float(stop))
    if stop_distance <= 0 and atr is not None:
        stop_distance = abs(float(atr)) * 1.5
    pip_distance = stop_distance / pip_size if pip_size else 0.0
    risk_amount = equity * risk_pct / 100
    raw_lots = risk_amount / (pip_distance * pip_value) if pip_distance * pip_value else 0.0
    lots = min(max_lot, max(0.0, int(raw_lots * 100) / 100))
    actual_risk = lots * pip_distance * pip_value
    return {
        "symbol": symbol.upper(),
        "entry": float(entry),
        "stop": float(stop),
        "stop_distance": round(stop_distance, 6),
        "pip_distance": round(pip_distance, 2),
        "risk_pct": round(risk_pct, 3),
        "equity": round(equity, 2),
        "risk_amount": round(risk_amount, 2),
        "suggested_lots": round(lots, 2),
        "actual_risk": round(actual_risk, 2),
        "actual_risk_pct": round(actual_risk / equity * 100, 3) if equity else 0.0,
        "capped_by_max_lot": lots >= max_lot,
    }


def spread_zscore(history: list[float], current: float) -> float:
    if len(history) < 10:
        return 0.0
    mean = statistics.fmean(history)
    sigma = statistics.pstdev(history)
    if sigma <= 0:
        return 0.0
    return round((float(current) - mean) / sigma, 3)


def risk_parameters() -> dict[str, Any]:
    return {
        "source": "configs/risk.yaml",
        "version": "v1.0",
        "limits": dict(LIMITS),
        "rules": RISK_RULES,
        "rule_count": len(RISK_RULES),
    }
