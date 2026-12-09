"""Simulation acceptance report and sign-off (T10.6).

The report aggregates simulation progress, execution quality, cost calibration,
alert postmortems and strategy freeze status into GO / NO-GO gates. Signatures
are append-only and do not change the computed decision.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from .config import ROOT

ACCEPTANCE_ROOT = ROOT / "data" / "simulation" / "acceptance"
SIGNATURE_PATH = ACCEPTANCE_ROOT / "signatures.jsonl"
REQUIRED_ROLES = ("risk", "approver")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _gate(
    gate_id: str,
    title: str,
    ok: bool,
    detail: str,
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "id": gate_id,
        "title": title,
        "status": "pass" if ok else "blocked",
        "ok": ok,
        "detail": detail,
        "metrics": metrics or {},
    }


def build_report(
    simulation: dict[str, Any],
    execution: dict[str, Any],
    cost: dict[str, Any],
    alerts: dict[str, Any],
    freeze: dict[str, Any],
) -> dict[str, Any]:
    run = simulation.get("run") or {}
    checkpoints = int(run.get("checkpoints", 0) or 0)
    simulation_ok = bool(simulation.get("completed")) and checkpoints >= 20
    execution_ok = bool(execution.get("ok"))
    cost_ok = bool(cost.get("ok"))
    alerts_ok = bool(alerts.get("ok"))
    freeze_ok = bool(freeze.get("ready"))
    critical_total = int(alerts.get("critical_total", 0) or 0)
    critical_reviewed = int(alerts.get("critical_reviewed", 0) or 0)
    critical_ok = critical_total == 0 or critical_reviewed == critical_total
    gates = [
        _gate(
            "simulation",
            "模拟盘运行完成度",
            simulation_ok,
            f"{simulation.get('status', 'not_started')} · 检查点 {checkpoints}",
            {
                "status": simulation.get("status"),
                "progress_pct": simulation.get("progress_pct", 0),
                "checkpoints": checkpoints,
                "planned_days": run.get("planned_days"),
            },
        ),
        _gate(
            "execution",
            "成交质量",
            execution_ok,
            f"滑点比 {execution.get('slippage_ratio')} · 成交率比 {execution.get('fill_rate_ratio')}",
            execution.get("actual", {}),
        ),
        _gate(
            "cost",
            "成本校准偏差",
            cost_ok,
            f"最大偏差 {cost.get('max_deviation_pct', 0)}% / {cost.get('threshold_pct', 20)}%",
            {
                "failed": cost.get("failed", []),
                "measured": cost.get("measured", 0),
            },
        ),
        _gate(
            "alerts",
            "告警复盘",
            alerts_ok,
            f"复盘 {alerts.get('reviewed', 0)} 条 · SLA {alerts.get('sla_compliance_pct', 0)}%",
            {
                "reviewed": alerts.get("reviewed", 0),
                "minimum_reviews": alerts.get("minimum_reviews", 3),
                "sla_compliance_pct": alerts.get("sla_compliance_pct", 0),
            },
        ),
        _gate(
            "critical_alerts",
            "P0/P1 告警闭环",
            critical_ok,
            f"{critical_reviewed}/{critical_total} 条已复盘",
            {"critical_total": critical_total, "critical_reviewed": critical_reviewed},
        ),
        _gate(
            "freeze",
            "策略冻结",
            freeze_ok,
            f"{freeze.get('version', 'n/a')} · ready={freeze_ok}",
            {
                "strategies": len(freeze.get("strategies", [])),
                "data_manifest_version": freeze.get("data_manifest_version"),
            },
        ),
    ]
    blockers = [item["title"] + "：" + item["detail"] for item in gates if not item["ok"]]
    report_id = f"ACC-{datetime.now(UTC).strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
    return {
        "kind": "simulation-acceptance",
        "report_id": report_id,
        "generated_at": _now(),
        "decision": "GO" if not blockers else "NO-GO",
        "ok": not blockers,
        "gates": gates,
        "blockers": blockers,
        "summary": {
            "gates": len(gates),
            "passed": sum(1 for item in gates if item["ok"]),
            "blocked": len(blockers),
            "simulation": simulation.get("status"),
            "checkpoints": checkpoints,
        },
        "signature": {
            "required_roles": list(REQUIRED_ROLES),
            "signed": False,
            "fully_signed": False,
            "signatures": [],
        },
    }


def save_report(report: dict[str, Any]) -> str:
    ACCEPTANCE_ROOT.mkdir(parents=True, exist_ok=True)
    path = ACCEPTANCE_ROOT / f"{report.get('report_id')}.json"
    if not path.exists():
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        return str(path.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def load_report(report_id: str) -> dict[str, Any] | None:
    if not report_id.startswith("ACC-") or "/" in report_id or "\\" in report_id:
        return None
    path = ACCEPTANCE_ROOT / f"{report_id}.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _signatures() -> list[dict[str, Any]]:
    if not SIGNATURE_PATH.exists():
        return []
    rows = []
    for line in SIGNATURE_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def sign_report(
    report: dict[str, Any],
    actor: str,
    role: str,
    decision: str,
    comment: str = "",
    confirm: str = "",
) -> dict[str, Any]:
    if confirm != "SIGN":
        raise ValueError("confirm 必须为 SIGN")
    if role not in REQUIRED_ROLES:
        raise ValueError("签字角色必须为 risk 或 approver")
    decision = decision.upper()
    if decision not in {"APPROVED", "REJECTED"}:
        raise ValueError("decision 必须为 APPROVED 或 REJECTED")
    signature = {
        "id": f"SIG-{uuid.uuid4().hex[:8].upper()}",
        "report_id": report.get("report_id"),
        "actor": actor or "system",
        "role": role,
        "decision": decision,
        "comment": comment,
        "report_decision": report.get("decision"),
        "signed_at": _now(),
    }
    ACCEPTANCE_ROOT.mkdir(parents=True, exist_ok=True)
    path = ACCEPTANCE_ROOT / f"{report.get('report_id')}.json"
    existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else dict(report)
    signatures = list(existing.get("signature", {}).get("signatures", []))
    signatures.append(signature)
    existing["signature"] = {
        "required_roles": list(REQUIRED_ROLES),
        "signed": True,
        "fully_signed": {item.get("role") for item in signatures} >= set(REQUIRED_ROLES),
        "signatures": signatures,
    }
    existing["signed_at"] = _now()
    path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    with SIGNATURE_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(signature, ensure_ascii=False) + "\n")
    try:
        relative = str(path.relative_to(ROOT)).replace("\\", "/")
    except ValueError:
        relative = str(path).replace("\\", "/")
    return {"signature": signature, "report": existing, "path": relative}


def recent_signatures(limit: int = 20) -> list[dict[str, Any]]:
    return _signatures()[-limit:][::-1]
