from __future__ import annotations

from scripts.coverage_gate import CORE_MODULES, evaluate


def report(total: float, core: float = 90.0) -> dict:
    return {
        "totals": {"percent_covered": total},
        "files": {
            name.replace("/", "\\"): {"summary": {"percent_covered": core}} for name in CORE_MODULES
        },
    }


def test_coverage_gate_passes_above_threshold() -> None:
    result = evaluate(report(88.0, 92.0), 80.0)
    assert result["ok"] is True
    assert result["total_pct"] == 88.0
    assert result["below_threshold"] == []
    assert set(result["core"]) == set(CORE_MODULES)


def test_coverage_gate_blocks_low_total_or_core() -> None:
    low_total = evaluate(report(72.0, 95.0), 80.0)
    assert low_total["ok"] is False
    low_core = evaluate(report(90.0, 70.0), 80.0)
    assert low_core["ok"] is False
    assert len(low_core["below_threshold"]) == len(CORE_MODULES)


def test_core_modules_exist() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    for name in CORE_MODULES:
        assert (root / name).exists(), name
