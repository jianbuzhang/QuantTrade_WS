from __future__ import annotations

from fastapi.testclient import TestClient

from server.main import app
from server.monte_carlo import block_bootstrap, monte_carlo_report, trade_bootstrap


def test_trade_bootstrap_reproducible_and_percentiles() -> None:
    trades = [{"realized": 100}, {"realized": -50}, {"realized": 200}, {"realized": -30}]
    first = trade_bootstrap(trades, 100_000, 500, seed=7)
    second = trade_bootstrap(trades, 100_000, 500, seed=7)
    assert first["final_equity"] == second["final_equity"]
    assert (
        first["final_equity"]["p05"] <= first["final_equity"]["p50"] <= first["final_equity"]["p95"]
    )
    assert 0 <= first["probability_profit"] <= 100
    assert first["simulations"] == 500


def test_block_bootstrap_and_empty() -> None:
    block = block_bootstrap([0.01, -0.005, 0.002, 0.0, 0.004], block_size=2, n_simulations=100)
    assert block["method"] == "block_bootstrap"
    assert block["final_equity"]["p50"] > 0
    assert trade_bootstrap([], 100_000)["ok"] is False


def test_monte_carlo_report_and_api_missing_run() -> None:
    report = monte_carlo_report(
        [{"equity": 100_000}, {"equity": 101_000}, {"equity": 100_500}],
        [{"realized": 1000}, {"realized": -500}],
        100_000,
        n_simulations=100,
    )
    assert "trade_bootstrap" in report and "block_bootstrap" in report
    with TestClient(app) as client:
        assert client.get("/api/v1/validation/monte-carlo/BT-NOT-FOUND").status_code == 404
