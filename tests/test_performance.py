from __future__ import annotations

from datetime import UTC, datetime, timedelta

from server.performance import performance_report


def curve(values: list[float]) -> list[dict]:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    return [
        {"ts": (start + timedelta(hours=i)).isoformat(), "equity": value}
        for i, value in enumerate(values)
    ]


def test_performance_metrics() -> None:
    report = performance_report(
        curve([100_000, 101_000, 99_000, 105_000, 103_000]),
        [
            {"realized": 500, "qty": 1.0},
            {"realized": -200, "qty": 0.5},
            {"realized": 800, "qty": 1.5},
        ],
        100_000,
    )
    metrics = report["metrics"]
    assert metrics["total_return_pct"] == 3.0
    assert metrics["max_drawdown_pct"] > 1.9
    assert metrics["profit_factor"] == 6.5
    assert metrics["win_rate_pct"] == 66.67
    assert metrics["expectancy"] == 366.67
    assert metrics["trades"] == 3
    assert metrics["sharpe"] != 0


def test_performance_empty_and_edge() -> None:
    empty = performance_report([], [], 100_000)
    assert empty["ok"] is False
    flat = performance_report(curve([100_000, 100_000]), [], 100_000)
    assert flat["metrics"]["total_return_pct"] == 0.0
    assert flat["metrics"]["sharpe"] == 0.0
