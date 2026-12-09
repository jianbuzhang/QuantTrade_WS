"""Coverage gate for core backend modules (T13.2).

Usage:
    python scripts/coverage_gate.py --threshold 80
    python scripts/coverage_gate.py --report data/coverage.json
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REPORT = ROOT / "data" / "coverage.json"
CORE_MODULES = (
    "server/risk.py",
    "server/auth.py",
    "server/security.py",
    "server/state.py",
    "server/store.py",
    "server/simulation_acceptance.py",
)


def evaluate(report: dict[str, Any], threshold: float = 80.0) -> dict[str, Any]:
    totals = report.get("totals", {})
    total_pct = round(float(totals.get("percent_covered", 0.0)), 2)
    files = {str(name).replace("\\", "/"): value for name, value in report.get("files", {}).items()}
    core: dict[str, Any] = {}
    below: list[str] = []
    for name in CORE_MODULES:
        summary = files.get(name, {}).get("summary", {})
        pct = round(float(summary.get("percent_covered", 0.0)), 2) if summary else 0.0
        core[name] = pct
        if pct < threshold:
            below.append(name)
    return {
        "ok": total_pct >= threshold and not below,
        "threshold": threshold,
        "total_pct": total_pct,
        "core": core,
        "below_threshold": below,
    }


def run_pytest(report_path: Path = DEFAULT_REPORT) -> int:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "--cov=server",
        f"--cov-report=json:{report_path}",
    ]
    print("running:", " ".join(command))
    return subprocess.call(command, cwd=ROOT)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backend coverage gate")
    parser.add_argument("--threshold", type=float, default=80.0)
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args(argv)
    report_path = (args.report or DEFAULT_REPORT).resolve()
    if args.report is None:
        code = run_pytest(report_path)
        if code != 0:
            print("pytest failed; coverage gate cannot pass")
            return code
    if not report_path.exists():
        print(f"coverage report not found: {report_path}")
        return 2
    result = evaluate(json.loads(report_path.read_text(encoding="utf-8")), args.threshold)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
