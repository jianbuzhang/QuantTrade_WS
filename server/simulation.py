"""Simulation run tracking and daily inspection framework (T10.2)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from .config import APP_VERSION, ROOT

SIM_ROOT = ROOT / "data" / "simulation"
RUN_PATH = SIM_ROOT / "run.json"
CHECKPOINT_PATH = SIM_ROOT / "checkpoints.jsonl"


def _now() -> datetime:
    return datetime.now(UTC)


def start_run(days: int = 28, actor: str = "system") -> dict[str, Any]:
    SIM_ROOT.mkdir(parents=True, exist_ok=True)
    start = _now()
    record = {
        "run_id": f"SIM-{start.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4].upper()}",
        "version": APP_VERSION,
        "started_at": start.isoformat(timespec="seconds"),
        "planned_end": (start + timedelta(days=max(1, days))).isoformat(timespec="seconds"),
        "planned_days": max(1, days),
        "actor": actor,
        "status": "running",
        "checkpoints": 0,
    }
    RUN_PATH.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    return record


def load_run() -> dict[str, Any] | None:
    if not RUN_PATH.exists():
        return None
    try:
        return json.loads(RUN_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def inspect(payload: dict[str, Any]) -> dict[str, Any]:
    checks = [
        {
            "id": "heartbeat",
            "ok": float(payload.get("heartbeat_ms", 999)) < 100,
            "detail": f"{payload.get('heartbeat_ms')} ms",
        },
        {
            "id": "tick_age",
            "ok": float(payload.get("tick_age_s", 99)) <= 5,
            "detail": f"{payload.get('tick_age_s')} s",
        },
        {
            "id": "reconcile",
            "ok": bool(payload.get("reconcile_ok", False)),
            "detail": "ok" if payload.get("reconcile_ok") else "diff",
        },
        {
            "id": "account_sync",
            "ok": bool(payload.get("sync_ok", False)),
            "detail": "ok" if payload.get("sync_ok") else "drift",
        },
        {
            "id": "audit_chain",
            "ok": bool(payload.get("audit_ok", False)),
            "detail": f"#{payload.get('audit_head', 0)}",
        },
        {
            "id": "unack_alerts",
            "ok": int(payload.get("unacknowledged", 0)) == 0,
            "detail": str(payload.get("unacknowledged", 0)),
        },
        {
            "id": "kill_switch",
            "ok": not bool(payload.get("kill_switch", False)),
            "detail": "active" if payload.get("kill_switch") else "off",
        },
    ]
    return {
        "ok": all(item["ok"] for item in checks),
        "checks": checks,
        "ts": _now().isoformat(timespec="seconds"),
    }


def record_checkpoint(
    payload: dict[str, Any], actor: str = "system", notes: str = ""
) -> dict[str, Any]:
    run = load_run()
    if not run:
        raise KeyError("没有运行中的模拟盘")
    result = inspect(payload)
    checkpoint = {
        "ts": _now().isoformat(timespec="seconds"),
        "actor": actor,
        "notes": notes,
        "ok": result["ok"],
        "checks": result["checks"],
    }
    SIM_ROOT.mkdir(parents=True, exist_ok=True)
    with CHECKPOINT_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(checkpoint, ensure_ascii=False) + "\n")
    run["checkpoints"] = int(run.get("checkpoints", 0)) + 1
    RUN_PATH.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    return checkpoint


def status(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    run = load_run()
    if not run:
        return {"status": "not_started", "run": None, "inspection": inspect(payload or {})}
    start = datetime.fromisoformat(run["started_at"])
    planned = datetime.fromisoformat(run["planned_end"])
    now = _now()
    total = max(1.0, (planned - start).total_seconds())
    elapsed = max(0.0, (now - start).total_seconds())
    progress = min(100.0, elapsed / total * 100)
    completed = now >= planned
    return {
        "status": "completed" if completed else "running",
        "run": run,
        "progress_pct": round(progress, 2),
        "elapsed_days": round(elapsed / 86400, 2),
        "remaining_days": round(max(0.0, (planned - now).total_seconds()) / 86400, 2),
        "completed": completed,
        "inspection": inspect(payload or {}),
    }


def checkpoint_count() -> int:
    if not CHECKPOINT_PATH.exists():
        return 0
    return sum(1 for _ in CHECKPOINT_PATH.open(encoding="utf-8"))
