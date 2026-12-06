from __future__ import annotations

import re
from pathlib import Path

from server.config import APP_VERSION

ROOT = Path(__file__).resolve().parent.parent
TASKLIST = ROOT / "外汇黄金量化交易系统_开发任务清单_v1.0.html"
PROGRESS = ROOT / "docs" / "开发进度.md"
MANUAL = ROOT / "docs" / "软件说明书.md"
README = ROOT / "README.md"


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_task_ids_are_unique_and_complete() -> None:
    source = text(TASKLIST)
    ids = re.findall(r'\{id:"(T[0-9A-Z.]+)"', source)
    assert len(ids) == 124, f"expected 124 tasks, got {len(ids)}"
    assert len(set(ids)) == len(ids), "duplicate task ids found"
    assert "const TOTAL = allTasks.length;" in source


def test_static_impl_counts_match_task_badges() -> None:
    source = text(TASKLIST)
    done = len(re.findall(r'impl:"done"', source))
    partial = len(re.findall(r'impl:"partial"', source))
    todo = 124 - done - partial

    for element_id, expected in (
        ("implDone", done),
        ("implPartial", partial),
        ("implTodo", todo),
    ):
        match = re.search(rf'<b id="{element_id}">(\d+)</b>', source)
        assert match, f"missing static counter {element_id}"
        assert (
            int(match.group(1)) == expected
        ), f"{element_id} shows {match.group(1)}, task badges say {expected}"


def test_tasklist_banner_matches_app_version() -> None:
    source = text(TASKLIST)
    assert (
        f"当前实现进度（v{APP_VERSION}" in source
    ), "task list banner version is stale; update it after each iteration"


def test_release_documents_match_app_version() -> None:
    assert f"当前版本：**v{APP_VERSION}" in text(PROGRESS), "docs/开发进度.md version is stale"
    assert f"当前版本：**v{APP_VERSION}" in text(MANUAL), "docs/软件说明书.md version is stale"
    assert f"## 当前版本（v{APP_VERSION}" in text(README), "README version is stale"
