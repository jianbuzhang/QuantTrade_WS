"""Release consistency check (T13.6).

Verifies version strings, required documents and Git state before tagging.
It never creates or deletes tags; tagging remains an explicit operator step.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
REQUIRED_DOCS = (
    "README.md",
    "AGENTS.md",
    "docs/开发进度.md",
    "docs/软件说明书.md",
    "docs/api.md",
    "docs/adr/README.md",
)


def _read(root: Path, relative: str) -> str:
    return (root / relative).read_text(encoding="utf-8")


def _search(root: Path, relative: str, pattern: str) -> str | None:
    match = re.search(pattern, _read(root, relative))
    return match.group(1) if match else None


def version_sources(root: Path = ROOT) -> dict[str, str | None]:
    return {
        "config": _search(root, "server/config.py", r'APP_VERSION = "([^"]+)"'),
        "pyproject": _search(root, "pyproject.toml", r'(?m)^version = "([^"]+)"'),
        "package": _search(root, "package.json", r'"version": "([^"]+)"'),
        "console": _search(root, "console/index.html", r"QT Console v([0-9.]+)"),
        "readme": _search(root, "README.md", r"当前版本（v([0-9.]+)"),
        "progress": _search(root, "docs/开发进度.md", r"当前版本：\*\*v([0-9.]+)"),
        "manual": _search(root, "docs/软件说明书.md", r"当前版本：\*\*v([0-9.]+)"),
        "tasklist": _search(
            root, "外汇黄金量化交易系统_开发任务清单_v1.0.html", r"当前实现进度（v([0-9.]+)"
        ),
    }


def git_state() -> dict[str, Any]:
    try:
        status = subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        )
        branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        head = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return {"available": False, "branch": None, "head": None, "dirty": None}
    return {
        "available": True,
        "branch": branch,
        "head": head,
        "dirty": bool(status.strip()),
        "changes": len([line for line in status.splitlines() if line.strip()]),
    }


def tag_exists(version: str) -> bool:
    try:
        subprocess.check_output(
            ["git", "rev-parse", "--verify", f"refs/tags/v{version}"],
            cwd=ROOT,
            text=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.CalledProcessError):
        return False
    return True


def evaluate(
    versions: dict[str, str | None],
    docs_ok: bool,
    git: dict[str, Any],
    expect_tag: bool = False,
) -> dict[str, Any]:
    values = {key: value for key, value in versions.items() if value}
    unique = set(values.values())
    version = values.get("config") or ""
    checks = [
        {
            "id": "version_consistency",
            "label": "版本号一致",
            "ok": len(unique) == 1 and bool(version),
            "detail": f"{len(unique)} unique / {len(values)} sources",
        },
        {
            "id": "required_docs",
            "label": "必需文档存在",
            "ok": docs_ok,
            "detail": f"{len(REQUIRED_DOCS)} files",
        },
        {
            "id": "git_clean",
            "label": "工作区干净",
            "ok": bool(git.get("available")) and not git.get("dirty", True),
            "detail": f"{git.get('branch')} @ {git.get('head')} changes={git.get('changes')}",
        },
        {
            "id": "tag_state",
            "label": "Tag 状态符合预期",
            "ok": tag_exists(version) if expect_tag else True,
            "detail": f"v{version} {'exists' if tag_exists(version) else 'not yet created'}",
        },
    ]
    return {
        "ok": all(item["ok"] for item in checks),
        "version": version,
        "versions": versions,
        "checks": checks,
    }


def release_check(expect_tag: bool = False) -> dict[str, Any]:
    docs_ok = all((ROOT / relative).exists() for relative in REQUIRED_DOCS)
    return evaluate(version_sources(), docs_ok, git_state(), expect_tag)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Release consistency check")
    parser.add_argument("--expect-tag", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    result = release_check(args.expect_tag)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for check in result["checks"]:
            print(f"[{'OK' if check['ok'] else 'FAIL'}] {check['label']}: {check['detail']}")
        print("VERSION:", result["version"])
        print("RESULT:", "PASS" if result["ok"] else "FAIL")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
