from __future__ import annotations

from fastapi.testclient import TestClient

from server.main import app
from server.scorecard import build_scorecard


def test_scorecard_go_and_no_go() -> None:
    metrics = {
        "total_return_pct": 12.0,
        "sharpe": 1.5,
        "max_drawdown_pct": 8.0,
        "profit_factor": 1.8,
        "trades": 50,
    }
    mc = {
        "ok": True,
        "trade_bootstrap": {"initial_equity": 100_000, "final_equity": {"p05": 101_000}},
    }
    good = build_scorecard(metrics, None, mc)
    assert good["go"] is True
    assert good["score"] >= 70
    assert good["critical_ok"] is True

    bad = build_scorecard(
        {
            "total_return_pct": -2,
            "sharpe": 0.2,
            "max_drawdown_pct": 25,
            "profit_factor": 0.8,
            "trades": 5,
        },
        None,
        {
            "ok": False,
            "trade_bootstrap": {"initial_equity": 100_000, "final_equity": {"p05": 90_000}},
        },
    )
    assert bad["go"] is False
    assert bad["score"] < 70


def test_scorecard_api_missing_run() -> None:
    with TestClient(app) as client:
        assert client.get("/api/v1/validation/scorecard/BT-NOT-FOUND").status_code == 404
