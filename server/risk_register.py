"""Weekly risk register (T13.5).

Entries are persisted as a JSON list under ``data/risk_register``. Scores are
likelihood x impact (1–5 each); high/critical open items and overdue reviews are
surfaced in the summary for the weekly review.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, date, datetime
from typing import Any

from .config import ROOT

REGISTER_ROOT = ROOT / "data" / "risk_register"
ENTRIES_PATH = REGISTER_ROOT / "entries.json"
WEEK_RE = re.compile(r"^\d{4}-W\d{2}$")
STATUSES = {"open", "monitoring", "closed"}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def load_entries() -> list[dict[str, Any]]:
    if not ENTRIES_PATH.exists():
        return []
    try:
        data = json.loads(ENTRIES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return [dict(item) for item in data if isinstance(item, dict)]


def _save(entries: list[dict[str, Any]]) -> None:
    REGISTER_ROOT.mkdir(parents=True, exist_ok=True)
    temp = ENTRIES_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(ENTRIES_PATH)


def _score(likelihood: int, impact: int) -> tuple[int, str]:
    score = likelihood * impact
    if score >= 20:
        return score, "critical"
    if score >= 12:
        return score, "high"
    if score >= 6:
        return score, "medium"
    return score, "low"


def create_entry(
    week: str,
    title: str,
    owner: str,
    actor: str,
    likelihood: int = 3,
    impact: int = 3,
    category: str = "operations",
    mitigation: str = "",
    review_date: str | None = None,
    status: str = "open",
) -> dict[str, Any]:
    if not WEEK_RE.match(week):
        raise ValueError("week 必须为 YYYY-Www")
    if not title.strip():
        raise ValueError("title 不能为空")
    if not owner.strip():
        raise ValueError("owner 不能为空")
    if status not in STATUSES:
        raise ValueError("status 必须为 open/monitoring/closed")
    if not 1 <= int(likelihood) <= 5 or not 1 <= int(impact) <= 5:
        raise ValueError("likelihood/impact 必须为 1–5")
    if review_date:
        try:
            date.fromisoformat(review_date)
        except ValueError as exc:
            raise ValueError("review_date 必须为 YYYY-MM-DD") from exc
    score, level = _score(int(likelihood), int(impact))
    entry = {
        "id": f"RR-{uuid.uuid4().hex[:8].upper()}",
        "week": week,
        "title": title.strip(),
        "category": category,
        "likelihood": int(likelihood),
        "impact": int(impact),
        "score": score,
        "level": level,
        "owner": owner.strip(),
        "status": status,
        "mitigation": mitigation,
        "review_date": review_date,
        "created_by": actor or "system",
        "created_at": _now(),
        "updated_at": _now(),
        "history": [],
    }
    entries = load_entries()
    entries.append(entry)
    _save(entries)
    return entry


def update_status(entry_id: str, status: str, reason: str, actor: str) -> dict[str, Any]:
    if status not in STATUSES:
        raise ValueError("status 必须为 open/monitoring/closed")
    if status == "closed" and not reason.strip():
        raise ValueError("关闭风险必须填写 reason")
    entries = load_entries()
    entry = next((item for item in entries if item.get("id") == entry_id), None)
    if not entry:
        raise KeyError(f"风险条目不存在：{entry_id}")
    before = entry.get("status")
    entry["status"] = status
    entry["updated_at"] = _now()
    entry.setdefault("history", []).append(
        {
            "ts": entry["updated_at"],
            "actor": actor or "system",
            "from": before,
            "to": status,
            "reason": reason,
        }
    )
    _save(entries)
    return entry


def summary(entries: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    entries = entries if entries is not None else load_entries()
    today = date.today().isoformat()
    open_items = [item for item in entries if item.get("status") != "closed"]
    critical = [item for item in open_items if item.get("level") in {"critical", "high"}]
    overdue = [
        item for item in open_items if item.get("review_date") and str(item["review_date"]) < today
    ]
    by_level: dict[str, int] = {}
    for item in open_items:
        level = str(item.get("level", "low"))
        by_level[level] = by_level.get(level, 0) + 1
    return {
        "ok": not overdue,
        "total": len(entries),
        "open": len(open_items),
        "critical_open": len(critical),
        "overdue_reviews": len(overdue),
        "by_level": by_level,
        "weeks": sorted({str(item.get("week")) for item in entries}),
        "items": entries[:50],
        "overdue": overdue[:10],
    }
