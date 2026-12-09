from __future__ import annotations

from fastapi.testclient import TestClient

from server import cost_calibration
from server.main import app


def test_cost_calibration_within_and_over_threshold() -> None:
    ok = cost_calibration.compare_costs(
        {"spread": 0.22, "slippage": 0.2},
        {"spread": 0.24, "slippage": 0.19},
    )
    assert ok["ok"] is True
    assert ok["max_deviation_pct"] <= 20
    bad = cost_calibration.compare_costs(
        {"spread": 0.22, "slippage": 0.2},
        {"spread": 0.31, "slippage": 0.29},
    )
    assert bad["ok"] is False
    assert bad["failed"] == ["spread", "slippage"]


def test_cost_calibration_marks_config_fallback() -> None:
    report = cost_calibration.build_report(
        "XAUUSD",
        {"spread": 0.23},
        [0.22, 0.23, 0.24],
        {"orders_submitted": 4, "orders_rejected": 0, "avg_slippage_pips": 0.18},
    )
    rows = {row["component"]: row for row in report["rows"]}
    assert rows["spread"]["source"] == "SIM spread_history"
    assert rows["slippage"]["source"] == "SIM execution_summary"
    assert rows["commission"]["available"] is False
    assert rows["commission"]["source"] == "config_fallback"
    assert report["ok"] is True
    assert report["recommendation"]["slippage_pips_default"] == 0.18


def test_cost_calibration_zero_slippage_falls_back() -> None:
    report = cost_calibration.build_report(
        "XAUUSD",
        {"spread": 0.23},
        [0.22, 0.23],
        {"orders_submitted": 2, "orders_rejected": 0, "avg_slippage_pips": 0.0},
    )
    rows = {row["component"]: row for row in report["rows"]}
    assert rows["slippage"]["available"] is False
    assert rows["slippage"]["source"] == "config_fallback"
    assert report["recommendation"]["slippage_pips_default"] == 0.2


def test_cost_calibration_apply_writes_proposal(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(cost_calibration, "CALIBRATION_ROOT", tmp_path / "costs")
    report = cost_calibration.build_report(
        "XAUUSD",
        {"spread": 0.23},
        [0.22, 0.23],
        {"orders_submitted": 3, "orders_rejected": 0, "avg_slippage_pips": 0.2},
    )
    proposal = cost_calibration.apply_report(report, "risk.demo")
    assert proposal["status"] == "within_threshold"
    assert proposal["current_ok"] is True
    assert (tmp_path / "costs" / proposal["path"].split("/")[-1]).exists()

    failed = cost_calibration.build_report(
        "XAUUSD",
        {"spread": 0.3},
        [0.3, 0.31],
        {"orders_submitted": 3, "orders_rejected": 0, "avg_slippage_pips": 0.2},
    )
    proposal = cost_calibration.apply_report(failed, "risk.demo")
    assert proposal["status"] == "requires_review"
    assert proposal["current_ok"] is False

    empty = cost_calibration.compare_costs(
        {"spread": 0.22},
        {"spread": 0.22},
        available={"spread": False},
        sources={"spread": "config_fallback"},
    )
    try:
        cost_calibration.apply_report(empty, "risk.demo")
    except ValueError as exc:
        assert "观测" in str(exc)
    else:
        raise AssertionError("calibration without observations must be rejected")


def test_cost_calibration_api_permissions() -> None:
    with TestClient(app) as client:
        assert client.get("/api/v1/validation/cost-calibration").status_code == 200
        assert (
            client.post(
                "/api/v1/validation/cost-calibration/apply", json={"confirm": "CALIBRATE"}
            ).status_code
            == 401
        )
