"""Runbooks for alert handling and drill records (T9.6).

Runbooks live in ``configs/runbooks.yaml``. Matching is keyword based on the
alert title/source/action; every level has a fallback so P0/P1 alerts always
have a documented procedure.
"""

from __future__ import annotations

import json
from typing import Any

import yaml

from .config import CONFIG_DIR

CONFIG_PATH = CONFIG_DIR / "runbooks.yaml"

DEFAULT: dict[str, Any] = {
    "runbooks": [
        {
            "id": "RB-P0-GENERIC",
            "title": "P0 通用应急处置",
            "levels": ["P0"],
            "fallback": True,
            "owner": "on-call",
            "review_minutes": 10,
            "steps": [{"action": "停止新增交易并保留现场", "verify": "无新增订单"}],
            "rollback": "根因修复并通过复核后恢复",
            "escalation": "5 分钟升级至 risk lead",
        },
        {
            "id": "RB-P1-GENERIC",
            "title": "P1 通用处置",
            "levels": ["P1"],
            "fallback": True,
            "owner": "on-call",
            "review_minutes": 30,
            "steps": [{"action": "确认告警与影响范围", "verify": "告警可见"}],
            "rollback": "影响扩大时升级 P0",
            "escalation": "30 分钟升级至 risk lead",
        },
    ]
}


def _load() -> list[dict[str, Any]]:
    try:
        with CONFIG_PATH.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle) or {}
        items = data.get("runbooks")
        if isinstance(items, list) and items:
            return [dict(item) for item in items if isinstance(item, dict)]
    except (OSError, yaml.YAMLError):
        pass
    return json.loads(json.dumps(DEFAULT["runbooks"]))


RUNBOOKS: list[dict[str, Any]] = _load()


def list_runbooks() -> list[dict[str, Any]]:
    return [json.loads(json.dumps(item)) for item in RUNBOOKS]


def get_runbook(runbook_id: str) -> dict[str, Any] | None:
    return next((item for item in RUNBOOKS if item.get("id") == runbook_id), None)


def match_runbook(
    level: str,
    title: str = "",
    source: str = "",
    action: str = "",
) -> dict[str, Any] | None:
    text = f"{title} {source} {action}".lower()
    specific = []
    for runbook in RUNBOOKS:
        if level not in runbook.get("levels", []) or runbook.get("fallback"):
            continue
        keywords = [str(word).lower() for word in runbook.get("match", [])]
        if any(word and word in text for word in keywords):
            specific.append(runbook)
    if specific:
        return json.loads(json.dumps(specific[0]))
    fallback = next(
        (
            runbook
            for runbook in RUNBOOKS
            if level in runbook.get("levels", []) and runbook.get("fallback")
        ),
        None,
    )
    return json.loads(json.dumps(fallback)) if fallback else None


def coverage(
    alerts: list[dict[str, Any]], drills: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    levels = ["P0", "P1", "P2", "P3"]
    level_stats: dict[str, dict[str, Any]] = {}
    details: list[dict[str, Any]] = []
    for level in levels:
        active = [alert for alert in alerts if str(alert.get("level")) == level]
        matched = 0
        for alert in active:
            runbook = match_runbook(
                level,
                str(alert.get("title", "")),
                str(alert.get("source", "")),
                str(alert.get("action", "")),
            )
            is_match = runbook is not None
            matched += 1 if is_match else 0
            details.append(
                {
                    "alert_id": alert.get("id"),
                    "level": level,
                    "title": alert.get("title"),
                    "runbook_id": runbook.get("id") if runbook else None,
                    "runbook_title": runbook.get("title") if runbook else None,
                    "covered": is_match,
                }
            )
        level_stats[level] = {
            "total": len(active),
            "covered": matched,
            "coverage_pct": round(matched / len(active) * 100, 2) if active else 100.0,
        }
    drills = drills or []
    return {
        "ok": all(level_stats[level]["coverage_pct"] >= 100 for level in ("P0", "P1")),
        "levels": level_stats,
        "alerts": details,
        "runbooks": len(RUNBOOKS),
        "fallbacks": sum(1 for item in RUNBOOKS if item.get("fallback")),
        "drills": len(drills),
        "recent_drills": drills[:10],
    }


def summary() -> dict[str, Any]:
    return {
        "items": list_runbooks(),
        "levels": sorted({level for item in RUNBOOKS for level in item.get("levels", [])}),
        "fallbacks": [item["id"] for item in RUNBOOKS if item.get("fallback")],
    }
