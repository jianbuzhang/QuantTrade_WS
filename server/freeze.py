"""Simulation deployment freeze manifest (T10.1)."""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .config import CONFIG_DIR, ROOT

CONFIG_FILES = (
    "instruments.yaml",
    "risk.yaml",
    "costs.yaml",
    "auth.yaml",
    "orders.yaml",
    "alerts.yaml",
    "runbooks.yaml",
)


def _sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return "missing"


def config_hashes() -> dict[str, str]:
    return {name: _sha256(CONFIG_DIR / name) for name in CONFIG_FILES}


def git_commit() -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        return result.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def build_manifest(
    *,
    version: str,
    strategies: list[dict[str, Any]],
    checks: list[dict[str, Any]],
    data_version: str = "sim-market-v1",
) -> dict[str, Any]:
    return {
        "kind": "simulation-freeze",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "version": version,
        "git_commit": git_commit(),
        "env": "SIM",
        "data_version": data_version,
        "configs": config_hashes(),
        "strategies": [
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "params_version": item.get("params_version"),
                "status": item.get("status"),
            }
            for item in strategies
        ],
        "checks": checks,
        "ready": all(item.get("ok") for item in checks),
    }


def write_manifest(manifest: dict[str, Any], directory: str | Path | None = None) -> Path:
    base = Path(directory) if directory else ROOT / "data" / "freeze"
    base.mkdir(parents=True, exist_ok=True)
    stamp = str(manifest["generated_at"]).replace(":", "").replace("-", "")[:15]
    path = base / f"freeze-{stamp}.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    latest = base / "freeze-latest.json"
    latest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
