"""Start an isolated BFF instance for Playwright e2e tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = os.environ.get("QT_E2E_PORT", "8130")
DB_PATH = ROOT / "data" / "e2e.sqlite3"


def main() -> int:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    DB_PATH.unlink(missing_ok=True)
    env = os.environ.copy()
    env["QT_DB_PATH"] = str(DB_PATH)
    env["QT_JWT_SECRET"] = "e2e-only-secret"
    env["QT_AUDIT_KEY"] = "e2e-only-audit-key"
    print(f"e2e server: port={PORT} db={DB_PATH}", flush=True)
    return subprocess.call(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "server.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(PORT),
            "--log-level",
            "warning",
        ],
        cwd=str(ROOT),
        env=env,
    )


if __name__ == "__main__":
    raise SystemExit(main())
