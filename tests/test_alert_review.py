from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from server import alert_review
from server.main import app
from server.runbooks import get_runbook


def patch_paths(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(alert_review, "REVIEW_ROOT", tmp_path / "alert_reviews")
    monkeypatch.setattr(alert_review, "REVIEW_PATH", tmp_path / "alert_reviews" / "reviews.jsonl")


def alert(alert_id: str, minutes: float, level: str = "P1") -> dict:
    start = datetime(2026, 12, 9, 8, 0, tzinfo=UTC)
    return {
        "id": alert_id,
        "level": level,
        "title": "测试告警",
        "source": "test",
        "ts": start.isoformat(timespec="seconds"),
        "acknowledged": True,
        "acknowledged_at": (start + timedelta(minutes=minutes)).isoformat(timespec="seconds"),
    }


def test_alert_review_records_sla_and_actions(tmp_path, monkeypatch) -> None:
    patch_paths(monkeypatch, tmp_path)
    runbook = get_runbook("RB-P1-GENERIC")
    record = alert_review.review_alert(
        alert("AL-1", 3),
        runbook,
        "risk.demo",
        "true_positive",
        ["确认告警", "暂停相关策略"],
        "演练复盘",
    )
    assert record["runbook_id"] == "RB-P1-GENERIC"
    assert record["within_sla"] is True
    assert record["mtta_minutes"] == 3.0
    assert alert_review.load_reviews()[0]["id"] == record["id"]


def test_alert_review_requires_actions_and_matching_runbook(tmp_path, monkeypatch) -> None:
    patch_paths(monkeypatch, tmp_path)
    runbook = get_runbook("RB-P1-GENERIC")
    for actions in ([], ["  "]):
        try:
            alert_review.review_alert(alert("AL-2", 1), runbook, "risk", "expected", actions)
        except ValueError as exc:
            assert "处置动作" in str(exc)
        else:
            raise AssertionError("empty actions must be rejected")
    try:
        alert_review.review_alert(alert("AL-3", 1), None, "risk", "expected", ["检查"])
    except ValueError as exc:
        assert "Runbook" in str(exc)
    else:
        raise AssertionError("missing runbook must be rejected")


def test_alert_review_summary_requires_three_reviews(tmp_path, monkeypatch) -> None:
    patch_paths(monkeypatch, tmp_path)
    runbook = get_runbook("RB-P1-GENERIC")
    alerts = [alert(f"AL-{index}", 2) for index in range(3)]
    alert_review.review_alert(alerts[0], runbook, "risk", "true_positive", ["检查"], "")
    alert_review.review_alert(alerts[1], runbook, "risk", "expected", ["检查"], "")
    summary = alert_review.summary(alerts)
    assert summary["ok"] is False
    assert summary["reviewed"] == 2
    assert summary["minimum_reviews"] == 3
    alert_review.review_alert(alerts[2], runbook, "risk", "true_positive", ["检查"], "")
    summary = alert_review.summary(alerts)
    assert summary["ok"] is True
    assert summary["sla_compliance_pct"] == 100.0


def test_alert_review_api_permissions() -> None:
    with TestClient(app) as client:
        assert client.get("/api/v1/alerts/reviews").status_code == 200
        assert client.post("/api/v1/alerts/AL-NOPE/review", json={}).status_code == 401
