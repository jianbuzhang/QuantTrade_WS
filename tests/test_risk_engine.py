from __future__ import annotations

from fastapi.testclient import TestClient

from server.main import app
from server.risk import position_size, risk_parameters, spread_zscore
from server.state import TradingState


def test_risk_parameter_catalog_and_rules(tmp_path) -> None:
    params = risk_parameters()
    assert params["limits"]["per_trade_risk_pct"] == 0.5
    assert params["limits"]["spread_z_limit"] == 3.0
    assert params["rule_count"] >= 20
    ids = {item["id"] for item in params["rules"]}
    assert {"kill_switch", "circuit_breaker", "spread_z", "price_protection"} <= ids

    st = TradingState(db_path=str(tmp_path / "params.sqlite3"))
    quote = st.quotes["XAUUSD"]
    preview = st.preview(
        {
            "symbol": "XAUUSD",
            "side": "buy",
            "qty": 0.1,
            "type": "market",
            "sl": round(quote["ask"] - 5, 2),
            "tp": round(quote["ask"] + 10, 2),
        }
    )
    check_rules = {item["rule"] for item in preview["checks"]}
    assert check_rules <= ids
    assert preview["suggested_lots"] >= 0


def test_position_size_formula_and_cap() -> None:
    result = position_size("XAUUSD", 2650.0, 2645.0, risk_pct=0.5, equity=100_000)
    assert result["pip_distance"] == 500
    assert result["suggested_lots"] > 0
    assert result["actual_risk_pct"] <= 0.5
    capped = position_size("XAUUSD", 2650.0, 2649.99, risk_pct=5, equity=100_000)
    assert capped["suggested_lots"] <= 20
    assert capped["capped_by_max_lot"] is True
    assert spread_zscore([1, 1.2, 0.8, 1.1, 0.9, 1.0, 1.3, 0.7, 1.1, 0.9], 2.0) > 0


def test_risk_engine_api() -> None:
    with TestClient(app) as client:
        params = client.get("/api/v1/risk/parameters")
        assert params.status_code == 200
        assert params.json()["limits"]["hard_trade_risk_pct"] == 1.0

        rules = client.get("/api/v1/risk/rules")
        assert rules.status_code == 200
        assert rules.json()["rules"]

        sized = client.post(
            "/api/v1/risk/position-size",
            json={"symbol": "EURUSD", "entry": 1.0850, "stop": 1.0800, "risk_pct": 0.5},
        )
        assert sized.status_code == 200
        assert sized.json()["suggested_lots"] > 0
