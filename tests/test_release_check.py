from __future__ import annotations

from pathlib import Path

from scripts.release_check import REQUIRED_DOCS, evaluate, version_sources

ROOT = Path(__file__).resolve().parent.parent


def test_current_versions_are_consistent() -> None:
    versions = version_sources(ROOT)
    values = {value for value in versions.values() if value}
    assert len(values) == 1, versions
    assert versions["config"] == versions["package"] == versions["tasklist"]


def test_required_release_docs_exist() -> None:
    for relative in REQUIRED_DOCS:
        assert (ROOT / relative).exists(), relative


def test_release_check_blocks_mismatch_dirty_tree_and_missing_tag() -> None:
    versions = {"config": "1.2.3", "package": "1.2.4", "readme": "1.2.3"}
    result = evaluate(
        versions,
        docs_ok=False,
        git={"available": True, "dirty": True, "branch": "main", "head": "abc", "changes": 2},
        expect_tag=True,
    )
    failed = {item["id"] for item in result["checks"] if not item["ok"]}
    assert result["ok"] is False
    assert {"version_consistency", "required_docs", "git_clean", "tag_state"} <= failed


def test_release_check_passes_clean_synthetic_state() -> None:
    versions = {"config": "1.2.3", "package": "1.2.3", "readme": "1.2.3"}
    result = evaluate(
        versions,
        docs_ok=True,
        git={"available": True, "dirty": False, "branch": "main", "head": "abc", "changes": 0},
        expect_tag=False,
    )
    assert result["ok"] is True
