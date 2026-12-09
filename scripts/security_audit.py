"""Static security audit for the repository (T13.3).

The audit is intentionally conservative and offline:
- hardcoded credentials / private keys;
- tracked secret or runtime files;
- ignore rules for data, databases and env files;
- production secret env requirements;
- demo-only flags and auth guard presence.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCAN_DIRS = ("server", "configs", "console", "scripts")
TEXT_SUFFIXES = {".py", ".js", ".html", ".css", ".yaml", ".yml", ".md", ".json"}

PATTERNS = (
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("private_key", re.compile(r"BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY")),
    ("literal_jwt_secret", re.compile(r"QT_JWT_SECRET\s*[=:]\s*[\"'][^\"']{8,}[\"']")),
    ("literal_audit_key", re.compile(r"QT_AUDIT_KEY\s*[=:]\s*[\"'][^\"']{8,}[\"']")),
    ("bearer_literal", re.compile(r"Bearer\s+[A-Za-z0-9\-\._~+/]{24,}")),
)
PLACEHOLDERS = ("${", "os.environ", "env(", "<token>", "your-", "change-me", "demo")


def scan_text(text: str, name: str = "") -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for check_id, pattern in PATTERNS:
        for match in pattern.finditer(text):
            snippet = match.group(0).strip()
            if any(marker in snippet for marker in PLACEHOLDERS):
                continue
            findings.append(
                {
                    "id": check_id,
                    "file": name,
                    "line": text[: match.start()].count("\n") + 1,
                    "snippet": snippet[:40],
                }
            )
    return findings


def _scan_files() -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for folder in SCAN_DIRS:
        root = ROOT / folder
        if not root.exists():
            continue
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            findings.extend(scan_text(text, str(path.relative_to(ROOT))))
    return findings


def _git_tracked() -> set[str]:
    try:
        out = subprocess.check_output(
            ["git", "ls-files"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.CalledProcessError):
        return set()
    return {line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()}


def audit_repo(root: Path = ROOT) -> dict[str, Any]:
    findings = _scan_files()
    tracked = _git_tracked()
    tracked_secret = sorted(
        item
        for item in tracked
        if item.endswith((".env", ".sqlite3", ".db"))
        or item.startswith("data/")
        or item.startswith("secrets/")
    )
    gitignore = (root / ".gitignore").read_text(encoding="utf-8")
    auth_yaml = (root / "configs" / "auth.yaml").read_text(encoding="utf-8")
    main_py = (root / "server" / "main.py").read_text(encoding="utf-8")
    config_validation = (root / "server" / "config_validation.py").read_text(encoding="utf-8")
    demo_mode = "demo_mode: true" in auth_yaml
    checks = [
        {
            "id": "hardcoded_secrets",
            "label": "无硬编码密钥",
            "ok": not findings,
            "detail": f"{len(findings)} findings",
        },
        {
            "id": "tracked_runtime_files",
            "label": "未跟踪运行时/密钥文件",
            "ok": not tracked_secret,
            "detail": ", ".join(tracked_secret[:5]) or "none",
        },
        {
            "id": "gitignore",
            "label": "忽略数据/密钥/数据库",
            "ok": all(token in gitignore for token in (".env", "data/", "*.sqlite3")),
            "detail": ".env / data/ / *.sqlite3",
        },
        {
            "id": "production_secrets",
            "label": "生产密钥走环境变量",
            "ok": "QT_JWT_SECRET" in config_validation and "QT_AUDIT_KEY" in config_validation,
            "detail": "QT_JWT_SECRET + QT_AUDIT_KEY",
        },
        {
            "id": "demo_flags",
            "label": "演示开关显式标注",
            "ok": demo_mode and "demo_only: true" in auth_yaml,
            "detail": "demo_mode=true, demo_only=true",
        },
        {
            "id": "auth_guards",
            "label": "写接口鉴权守卫存在",
            "ok": "def require_unlocked" in main_py
            and "def require_risk" in main_py
            and "def require_approver" in main_py,
            "detail": "require_unlocked / require_risk / require_approver",
        },
    ]
    return {
        "ok": all(item["ok"] for item in checks),
        "checks": checks,
        "findings": findings,
        "tracked_secret_files": tracked_secret,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline security audit")
    parser.add_argument("--json", action="store_true", help="print raw JSON")
    args = parser.parse_args(argv)
    result = audit_repo()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for item in result["checks"]:
            mark = "OK" if item["ok"] else "FAIL"
            print(f"[{mark}] {item['label']}: {item['detail']}")
        for finding in result["findings"]:
            print(f"  - {finding['file']}:{finding['line']} {finding['id']}")
        print("RESULT:", "PASS" if result["ok"] else "FAIL")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
