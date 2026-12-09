"""Alert postmortem review and runbook SLA tracking (T10.4).

Reviews are append-only JSONL records. A review is only counted as complete
when the operator records a disposition and at least one concrete action; the
response time is compared with the matched runbook's ``review_minutes``.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from .config import ROOT
from .runbooks import match_runbook

REVIEW_ROOT = ROOT / "data" / "alert_reviews"
REVIEW_PATH = REVIEW_ROOT / "reviews.jsonl"
DISPOSITIONS = {"true_positive", "false_positive", "expected", "degraded"}


def _now() -> datetime:
    return datetime.now(UTC)


def _parse(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def load_reviews() -> list[dict[str, Any]]:
    if not REVIEW_PATH.exists():
        return []
    items: list[dict[str, Any]] = []
    for line in REVIEW_PATH.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return items


def _append(record: dict[str, Any]) -> None:
    REVIEW_ROOT.mkdir(parents=True, exist_ok=True)
    with REVIEW_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def latest_by_alert(reviews: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    latest: dict[str, dict[str, Any]] = {}
    for review in reviews:
        alert_id = str(review.get("alert_id") or "")
        if alert_id:
            latest[alert_id] = review
    return latest


def _timing(alert: dict[str, Any], resolved_at: Any, review_minutes: float) -> dict[str, Any]:
    detected = _parse(alert.get("ts"))
    acknowledged = _parse(alert.get("acknowledged_at"))
    resolved = _parse(resolved_at) if resolved_at else None
    now = _now()
    mtta_minutes = None
    if detected and acknowledged:
        mtta_minutes = round(max(0.0, (acknowledged - detected).total_seconds()) / 60, 2)
    mttr_minutes = None
    if detected and resolved:
        mttr_minutes = round(max(0.0, (resolved - detected).total_seconds()) / 60, 2)
    reference = mtta_minutes
    if reference is None:
        reference = round(max(0.0, (now - detected).total_seconds()) / 60, 2) if detected else None
    within_sla = reference is not None and reference <= review_minutes
    return {
        "mtta_minutes": mtta_minutes,
        "mttr_minutes": mttr_minutes,
        "sla_minutes": round(float(review_minutes), 2),
        "response_minutes": reference,
        "within_sla": within_sla,
        "acknowledged": acknowledged is not None,
    }


def review_alert(
    alert: dict[str, Any],
    runbook: dict[str, Any] | None,
    actor: str,
    disposition: str,
    actions: list[str],
    notes: str = "",
    resolved_at: str | None = None,
) -> dict[str, Any]:
    if disposition not in DISPOSITIONS:
        raise ValueError("disposition 必须为 " + "/".join(sorted(DISPOSITIONS)))
    cleaned = [item.strip() for item in actions if str(item).strip()]
    if not cleaned:
        raise ValueError("至少记录 1 条处置动作")
    if not runbook:
        raise ValueError("告警没有匹配的 Runbook，无法完成复盘")
    review_minutes = float(runbook.get("review_minutes", 30) or 30)
    timing = _timing(alert, resolved_at, review_minutes)
    record = {
        "id": f"RV-{uuid.uuid4().hex[:10].upper()}",
        "alert_id": alert.get("id"),
        "level": alert.get("level"),
        "title": alert.get("title"),
        "runbook_id": runbook.get("id"),
        "runbook_title": runbook.get("title"),
        "actor": actor,
        "disposition": disposition,
        "actions": cleaned,
        "notes": notes,
        "resolved_at": resolved_at,
        "reviewed_at": _now().isoformat(timespec="seconds"),
        **timing,
    }
    _append(record)
    return record


def summary(
    alerts: list[dict[str, Any]], reviews: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    reviews = reviews if reviews is not None else load_reviews()
    latest = latest_by_alert(reviews)
    details: list[dict[str, Any]] = []
    for alert in alerts:
        level = str(alert.get("level", ""))
        runbook = match_runbook(
            level,
            str(alert.get("title", "")),
            str(alert.get("source", "")),
            str(alert.get("action", "")),
        )
        review = latest.get(str(alert.get("id")))
        details.append(
            {
                "alert_id": alert.get("id"),
                "level": level,
                "title": alert.get("title"),
                "ts": alert.get("ts"),
                "acknowledged": bool(alert.get("acknowledged")),
                "runbook_id": (runbook or {}).get("id"),
                "runbook_title": (runbook or {}).get("title"),
                "review_minutes": (runbook or {}).get("review_minutes"),
                "reviewed": review is not None,
                "review_id": (review or {}).get("id"),
                "disposition": (review or {}).get("disposition"),
                "within_sla": (review or {}).get("within_sla"),
                "mtta_minutes": (review or {}).get("mtta_minutes"),
            }
        )
    reviewed = [item for item in details if item["reviewed"]]
    sla_ok = [item for item in reviewed if item["within_sla"]]
    critical = [item for item in details if item["level"] in {"P0", "P1"}]
    critical_reviewed = [item for item in critical if item["reviewed"]]
    by_level: dict[str, dict[str, int]] = {}
    for item in details:
        stats = by_level.setdefault(item["level"], {"total": 0, "reviewed": 0})
        stats["total"] += 1
        stats["reviewed"] += 1 if item["reviewed"] else 0
    return {
        "ok": len(reviewed) >= 3 and len(sla_ok) == len(reviewed),
        "total_alerts": len(details),
        "reviewed": len(reviewed),
        "review_coverage_pct": round(len(reviewed) / len(details) * 100, 2) if details else 100.0,
        "sla_compliant": len(sla_ok),
        "sla_compliance_pct": round(len(sla_ok) / len(reviewed) * 100, 2) if reviewed else 0.0,
        "critical_total": len(critical),
        "critical_reviewed": len(critical_reviewed),
        "minimum_reviews": 3,
        "by_level": by_level,
        "alerts": details,
        "pending": [item for item in details if not item["reviewed"]][:10],
    }
