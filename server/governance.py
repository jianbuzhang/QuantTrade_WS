"""Iteration governance board (T0.7).

Aggregates the task list source of truth, weekly risk register, ADR index and
release state for the console. The task list HTML is parsed read-only so there
is no second backlog to drift.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import risk_register
from .config import APP_VERSION, ROOT
from .freeze import git_commit

TASKLIST = ROOT / "外汇黄金量化交易系统_开发任务清单_v1.0.html"
PROGRESS = ROOT / "docs" / "开发进度.md"
ADR_DIR = ROOT / "docs" / "adr"

PARTIAL_REASONS = {
    "T0.4": "Docker/CI 运行时验证待可用环境",
    "T0.7": "治理看板/风险登记可视化待接入",
    "T9A.1": "React/TS/Vite 迁移未启动",
    "T10.2": "真实连续 4 周运行待墙钟时间",
    "T12.3": "真实 EUR/GBP 历史数据待验证协整",
}


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def load_tasks() -> list[dict[str, Any]]:
    source = _read(TASKLIST)
    tasks: list[dict[str, Any]] = []
    for match in re.finditer(r'\{id:"(T[^"]+)"', source):
        start = match.start()
        end = source.index("}", start)
        block = source[start:end]
        fields: dict[str, Any] = {"id": match.group(1)}
        for key, pattern in (
            ("title", r'title:"([^"]*)"'),
            ("desc", r'desc:"([^"]*)"'),
            ("acceptance", r'acc:"([^"]*)"'),
            ("dep", r'dep:"([^"]*)"'),
            ("priority", r'p:"(P\d)"'),
            ("impl", r'impl:"(done|partial)"'),
        ):
            found = re.search(pattern, block)
            fields[key] = found.group(1) if found else None
        est = re.search(r"est:(\d+)", block)
        fields["estimate"] = int(est.group(1)) if est else 0
        fields["impl"] = fields["impl"] or "todo"
        epic_match = re.match(r"(T[0-9A-Z]+)", fields["id"])
        fields["epic"] = epic_match.group(1) if epic_match else "—"
        tasks.append(fields)
    return tasks


def _iteration() -> int:
    found = re.search(r"Iteration (\d+)", _read(PROGRESS))
    return int(found.group(1)) if found else 0


def _adrs() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not ADR_DIR.exists():
        return items
    for path in sorted(ADR_DIR.glob("[0-9][0-9][0-9][0-9]-*.md")):
        text = _read(path)
        title = re.search(r"^# ADR-\d{4}：(.+)$", text, re.MULTILINE)
        status = re.search(r"状态：(.+)", text)
        date = re.search(r"日期：(.+)", text)
        items.append(
            {
                "id": path.name[:4],
                "title": title.group(1).strip() if title else path.stem,
                "status": status.group(1).strip() if status else "unknown",
                "date": date.group(1).strip() if date else "",
            }
        )
    return items


def board() -> dict[str, Any]:
    tasks = load_tasks()
    counts = {"done": 0, "partial": 0, "todo": 0}
    by_priority: dict[str, dict[str, int]] = {}
    by_epic: dict[str, dict[str, int]] = {}
    partials: list[dict[str, Any]] = []
    todo_p0: list[dict[str, Any]] = []
    for task in tasks:
        status = str(task["impl"])
        counts[status] += 1
        priority = task.get("priority") or "—"
        priority_stats = by_priority.setdefault(priority, {"done": 0, "partial": 0, "todo": 0})
        priority_stats[status] += 1
        epic_stats = by_epic.setdefault(str(task["epic"]), {"done": 0, "partial": 0, "todo": 0})
        epic_stats[status] += 1
        if status == "partial":
            partials.append(
                {
                    "id": task["id"],
                    "title": task["title"],
                    "priority": priority,
                    "reason": PARTIAL_REASONS.get(str(task["id"]), "待补充阻塞原因"),
                }
            )
        if status == "todo" and priority == "P0":
            todo_p0.append({"id": task["id"], "title": task["title"], "estimate": task["estimate"]})
    total = len(tasks)
    remaining_days = sum(task["estimate"] for task in tasks if task["impl"] == "todo") + 0.5 * sum(
        task["estimate"] for task in tasks if task["impl"] == "partial"
    )
    risks = risk_register.summary()
    return {
        "ok": total == 124 and sum(counts.values()) == total,
        "version": APP_VERSION,
        "iteration": _iteration(),
        "commit": git_commit(),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "tasks": {
            "total": total,
            **counts,
            "done_pct": round(counts["done"] / total * 100, 2) if total else 0.0,
            "weighted_pct": (
                round((counts["done"] + 0.5 * counts["partial"]) / total * 100, 2) if total else 0.0
            ),
            "remaining_days": round(remaining_days, 1),
            "by_priority": by_priority,
            "by_epic": by_epic,
        },
        "partials": partials,
        "todo_p0": todo_p0[:20],
        "risks": {
            "ok": risks["ok"],
            "total": risks["total"],
            "open": risks["open"],
            "critical_open": risks["critical_open"],
            "overdue_reviews": risks["overdue_reviews"],
            "items": risks["items"][:10],
        },
        "adrs": _adrs(),
        "release": {
            "version": f"v{APP_VERSION}",
            "tag": f"v{APP_VERSION}",
            "commit": git_commit(),
        },
        "blockers": [{"id": "E11", "title": "小资金实盘", "reason": "需 MT5、真实账户与验收 GO"}],
    }
