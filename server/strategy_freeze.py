"""Strategy freeze v1.0: code hashes, params, data/backtest versions (T5.10)."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import backtest_store
from . import data as data_platform
from . import freeze as deployment_freeze
from .config import APP_VERSION
from .strategy import STRATEGIES

FREEZE_ROOT = Path(os.environ.get("QT_STRATEGY_FREEZE_DIR") or Path("data") / "freeze")
CODE_FILES = ("server/strategy.py", "server/strategy_analysis.py", "server/portfolio.py")


def _hash(path: str) -> str:
    file = Path(path)
    if not file.exists():
        return "missing"
    return hashlib.sha256(file.read_bytes()).hexdigest()


def strategy_freeze_manifest() -> dict[str, Any]:
    strategy_payload = []
    for key, cls in STRATEGIES.items():
        instance = cls()
        strategy_payload.append(
            {
                "id": key,
                "name": instance.name,
                "params": instance.snapshot()["params"],
                "params_schema": instance.snapshot()["params_schema"],
            }
        )
    runs = backtest_store.list_runs().get("runs", [])
    checks = [
        {
            "id": "strategies",
            "label": "策略可实例化",
            "ok": len(strategy_payload) >= 3,
            "detail": f"{len(strategy_payload)} strategies",
        },
        {
            "id": "code_hashes",
            "label": "策略代码哈希",
            "ok": all(_hash(path) != "missing" for path in CODE_FILES),
            "detail": f"{len(CODE_FILES)} files",
        },
        {
            "id": "data_manifest",
            "label": "数据 manifest 可用",
            "ok": data_platform.manifest().get("version", 0) > 0,
            "detail": f"v{data_platform.manifest().get('version', 0)}",
        },
        {
            "id": "backtest_runs",
            "label": "存在回测结果",
            "ok": len(runs) > 0,
            "detail": f"{len(runs)} runs",
        },
    ]
    return {
        "kind": "strategy-freeze",
        "version": "v1.0",
        "app_version": APP_VERSION,
        "git_commit": deployment_freeze.git_commit(),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "data_manifest_version": data_platform.manifest().get("version", 0),
        "strategies": strategy_payload,
        "code_hashes": {path: _hash(path) for path in CODE_FILES},
        "backtest_runs": runs[:20],
        "checks": checks,
        "ready": all(item["ok"] for item in checks),
    }


def freeze_strategies(actor: str) -> dict[str, Any]:
    manifest = strategy_freeze_manifest()
    if not manifest["ready"]:
        missing = [item["label"] for item in manifest["checks"] if not item["ok"]]
        raise ValueError("策略冻结检查未通过：" + "、".join(missing))
    root = FREEZE_ROOT
    root.mkdir(parents=True, exist_ok=True)
    path = root / "strategy-v1.0.json"
    manifest["frozen_by"] = actor
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"manifest": manifest, "path": str(path).replace("\\", "/")}
