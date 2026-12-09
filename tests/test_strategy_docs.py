from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_strategy_docs_and_adr_exist() -> None:
    strategy_doc = (ROOT / "docs" / "策略说明.md").read_text(encoding="utf-8")
    adr = (ROOT / "docs" / "adr" / "0004-strategy-freeze.md").read_text(encoding="utf-8")
    for name in ("S1 趋势突破", "S2 伦敦 ORB", "S3 均值回归"):
        assert name in strategy_doc
    assert "v1.0" in adr
    assert "gold" in adr and "fx" in adr
    assert "复现" in strategy_doc and "复现" in adr
