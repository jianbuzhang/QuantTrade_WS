"""End-to-end smoke test against a real uvicorn process.

Run: python scripts/smoke_test.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8124
BASE = f"http://127.0.0.1:{PORT}"


def call(path: str, method: str = "GET", payload: dict | None = None, token: str | None = None, timeout: float = 5.0):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def wait_for_server(proc: subprocess.Popen, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"server exited with code {proc.returncode}")
        try:
            status, _ = call("/api/v1/health", timeout=1.0)
            if status == 200:
                return
        except Exception as exc:  # noqa: BLE001 - retry loop
            last_error = exc
        time.sleep(0.35)
    raise RuntimeError(f"server did not become ready: {last_error}")


def main() -> int:
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.main:app", "--host", "127.0.0.1", "--port", str(PORT), "--log-level", "warning"],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        wait_for_server(proc)
        print("1. health ............", call("/api/v1/health")[1]["status"])
        status, snap = call("/api/v1/snapshot")
        assert status == 200 and snap["meta"]["mode"] == "SIM"
        print("2. snapshot ..........", len(snap["positions"]), "positions,", len(snap["strategies"]), "strategies")
        status, login = call("/api/v1/auth/login", "POST", {"username": "trader", "password": "demo1234"})
        assert status == 200 and login["role"] == "trader"
        token = login["token"]
        status, unlocked = call("/api/v1/auth/unlock", "POST", {"code": "123456"}, token)
        assert status == 200 and unlocked["trading_unlocked"] is True
        print("3. auth ..............", login["username"], login["role"], "unlocked=", unlocked["trading_unlocked"])
        try:
            call("/api/v1/orders", "POST", {"symbol": "XAUUSD", "side": "buy", "qty": 0.1, "type": "market", "sl": 2638, "tp": 2660})
            raise AssertionError("unauthorized write unexpectedly succeeded")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401, exc.code
            print("4. auth guard ........ unauthenticated write -> 401")
        entry = snap["quotes"]["XAUUSD"]["ask"]
        preview_payload = {
            "symbol": "XAUUSD",
            "side": "buy",
            "qty": 0.1,
            "type": "market",
            "sl": round(entry - 5, 2),
            "tp": round(entry + 10, 2),
        }
        status, preview = call("/api/v1/orders/preview", "POST", preview_payload)
        assert status == 200 and preview["ok"] is True
        print("5. preview ...........", f"risk={preview['risk_pct']}%", f"margin=${preview['margin']}")
        order_payload = dict(preview_payload, client_order_id="SMOKE-1", reason="smoke test")
        status, order = call("/api/v1/orders", "POST", order_payload, token)
        assert status == 201 and order["order"]["status"] == "FILLED"
        print("6. place order .......", order["order"]["id"], "duplicate=", order["duplicate"])
        status, duplicate = call("/api/v1/orders", "POST", order_payload, token)
        assert status == 201 and duplicate["duplicate"] is True
        print("7. idempotency .......", "same order =", duplicate["order"]["id"] == order["order"]["id"])
        status, flatten = call("/api/v1/positions/flatten-all", "POST", {"reason": "smoke test"}, token)
        assert status == 200 and flatten["count"] == 4
        print("8. flatten all .......", flatten["count"], "positions closed")
        status, risk_login = call("/api/v1/auth/login", "POST", {"username": "risk", "password": "demo1234"})
        risk_token = risk_login["token"]
        call("/api/v1/auth/unlock", "POST", {"code": "123456"}, risk_token)
        status, reset = call("/api/v1/demo/reset", "POST", token=risk_token)
        assert status == 200 and len(reset["positions"]) == 3
        print("9. reset demo ........ 3 positions restored (risk role)")
        print("\nSMOKE TEST PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
