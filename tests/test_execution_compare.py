from __future__ import annotations

from fastapi.testclient import TestClient

from server.execution_compare import compare_execution, default_theoretical
from server.main import app


def test_execution_compare_passes_within_tolerance() -> None:
    result = compare_execution(0.2, 0.25, 100.0, 96.0, 0.0, 40.0)
    assert result["ok"] is True
    assert result["slippage_ratio"] == 1.25
    assert result["fill_rate_ratio"] == 0.96
    assert all(item["ok"] for item in result["checks"])


def test_execution_compare_flags_slippage_and_fill_rate() -> None:
    result = compare_execution(0.2, 0.5, 100.0, 60.0)
    assert result["ok"] is False
    failed = {item["id"] for item in result["checks"] if not item["ok"]}
    assert failed == {"slippage", "fill_rate"}


def test_execution_compare_zero_theoretical_is_safe() -> None:
    result = compare_execution(0.0, 0.1, 0.0, 100.0)
    assert result["slippage_ratio"] == 0.0
    assert result["fill_rate_ratio"] == 0.0


def test_default_theoretical_uses_cost_config() -> None:
    theory = default_theoretical()
    assert theory["slippage_pips"] > 0
    assert theory["fill_rate_pct"] == 100.0


def test_execution_compare_api_and_missing_run() -> None:
    with TestClient(app) as client:
        ok = client.get("/api/v1/validation/execution-compare")
        assert ok.status_code == 200
        assert "checks" in ok.json()
        missing = client.get(
            "/api/v1/validation/execution-compare", params={"run_id": "BT-NOT-EXIST"}
        )
        assert missing.status_code == 404
