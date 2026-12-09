from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ADR_DIR = ROOT / "docs" / "adr"


def test_adr_files_have_required_sections_and_unique_numbers() -> None:
    files = sorted(ADR_DIR.glob("[0-9][0-9][0-9][0-9]-*.md"))
    assert len(files) >= 5
    numbers = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        number = path.name[:4]
        numbers.append(number)
        assert re.search(r"^# ADR-\d{4}：", text), path.name
        assert "状态：" in text, path.name
        assert "日期：" in text, path.name
        assert "## 背景" in text, path.name
        assert "## 决策" in text, path.name
        assert "## 后果" in text, path.name
    assert len(numbers) == len(set(numbers))


def test_adr_index_lists_every_decision() -> None:
    index = (ADR_DIR / "README.md").read_text(encoding="utf-8")
    for path in sorted(ADR_DIR.glob("[0-9][0-9][0-9][0-9]-*.md")):
        assert path.name[:4] in index, path.name
    assert "新 ADR 模板" in index


def test_no_go_adr_keeps_hard_gate() -> None:
    text = (ADR_DIR / "0005-simulation-go-no-go.md").read_text(encoding="utf-8")
    assert "NO-GO" in text
    assert "T10.2" in text
    assert "risk" in text and "approver" in text
    assert "config_fallback" in text
