"""Disaster drill scenarios (T9.8)."""

from __future__ import annotations

from typing import Any

SCENARIOS: dict[str, dict[str, Any]] = {
    "process_restart": {
        "title": "进程重启恢复",
        "runbook": "RB-P1-RECONCILE",
        "target_seconds": 300,
        "steps": [
            "确认快照、订单、持仓与审计链可读",
            "比对账本与内存状态",
            "记录恢复耗时",
        ],
    },
    "network_partition": {
        "title": "网络分区与重连",
        "runbook": "RB-P1-RECONCILE",
        "target_seconds": 300,
        "steps": [
            "验证对账结果与审计链",
            "验证断线期间无重复订单",
            "确认恢复后状态一致",
        ],
    },
    "disk_full": {
        "title": "磁盘写满保护",
        "runbook": "RB-P1-GENERIC",
        "target_seconds": 300,
        "steps": [
            "检查状态库可写与剩余空间",
            "验证审计链未被破坏",
            "确认可清理/降级",
        ],
    },
    "mt5_crash": {
        "title": "MT5 网关崩溃",
        "runbook": "RB-P1-ACCOUNT",
        "target_seconds": 300,
        "steps": [
            "验证账户同步与保证金",
            "验证对账与审计链",
            "确认网关恢复前禁止下单",
        ],
    },
}


def list_scenarios() -> list[dict[str, Any]]:
    return [{"id": key, **value} for key, value in SCENARIOS.items()]


def get_scenario(scenario: str) -> dict[str, Any] | None:
    item = SCENARIOS.get(scenario)
    return {"id": scenario, **item} if item else None


RISK_SCENARIOS: dict[str, dict[str, Any]] = {
    "extreme_move": {
        "title": "极端行情风控",
        "runbook": "RB-P0-GENERIC",
        "steps": ["大额/无止损订单必须被拒绝", "预检结果可回放"],
    },
    "disconnect": {
        "title": "断线重连风控",
        "runbook": "RB-P1-RECONCILE",
        "steps": ["断线期间禁止下单", "重连后对账与审计一致"],
    },
    "duplicate_signal": {
        "title": "重复信号去重",
        "runbook": "RB-P1-RECONCILE",
        "steps": ["重复 client_order_id 不产生重复订单", "账本无重复键"],
    },
}


def list_risk_scenarios() -> list[dict[str, Any]]:
    return [{"id": key, **value} for key, value in RISK_SCENARIOS.items()]


def get_risk_scenario(scenario: str) -> dict[str, Any] | None:
    item = RISK_SCENARIOS.get(scenario)
    return {"id": scenario, **item} if item else None
