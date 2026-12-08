"""End-to-end smoke test against a real uvicorn process.

Covers: health, realtime (WS + SSE), snapshot, auth, auth guard, preview,
order, audit chain/replay, idempotency, modify, partial close, flatten, reset.

Run: python scripts/smoke_test.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from websockets.sync.client import connect as ws_connect

ROOT = Path(__file__).resolve().parent.parent
PORT = 8124
BASE = f"http://127.0.0.1:{PORT}"
SMOKE_DB = ROOT / "data" / "smoke_test.sqlite3"
SMOKE_ARCHIVE = ROOT / "data" / "smoke_archives"


def call(
    path: str,
    method: str = "GET",
    payload: dict | None = None,
    token: str | None = None,
    timeout: float = 5.0,
):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def read_sse_frame(path: str, timeout: float = 5.0) -> dict:
    """Read the first data frame from an SSE endpoint and close the stream."""
    req = urllib.request.Request(BASE + path, headers={"Accept": "text/event-stream"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        assert resp.status == 200
        for raw in resp:
            line = raw.decode("utf-8").strip()
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
    raise RuntimeError("SSE stream closed before the first data frame")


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
    SMOKE_DB.parent.mkdir(parents=True, exist_ok=True)
    SMOKE_DB.unlink(missing_ok=True)
    if SMOKE_ARCHIVE.exists():
        for item in SMOKE_ARCHIVE.iterdir():
            item.unlink()
    SMOKE_ARCHIVE.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["QT_DB_PATH"] = str(SMOKE_DB)
    env["QT_ARCHIVE_DIR"] = str(SMOKE_ARCHIVE)
    proc = subprocess.Popen(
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
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=env,
    )
    try:
        wait_for_server(proc)
        print("01. health ............", call("/api/v1/health")[1]["status"])

        status, snap = call("/api/v1/snapshot")
        assert status == 200 and snap["meta"]["mode"] == "SIM"
        status, audit = call("/api/v1/audit?limit=5")
        assert status == 200 and audit["total"] >= 1
        status, verify = call("/api/v1/audit/verify")
        assert status == 200 and verify["ok"] is True and verify["checked"] == verify["total"]
        status, reconcile = call("/api/v1/reconcile")
        assert status == 200 and reconcile["ok"] is True and reconcile["audit_ok"] is True
        print(
            "02. snapshot/audit .....",
            len(snap["positions"]),
            "positions,",
            len(snap["strategies"]),
            "strategies,",
            audit["total"],
            "audit events, chain ok, reconcile ok",
        )

        status, realtime = call("/api/v1/realtime")
        assert (
            status == 200 and realtime["interval_ms"] <= 1000 and realtime["transport"] == "ws+sse"
        )
        sse_first = read_sse_frame("/api/v1/stream")
        assert sse_first["type"] == "snapshot" and sse_first["seq"] >= 0
        with ws_connect(f"ws://127.0.0.1:{PORT}/ws", open_timeout=5) as ws:
            ws_first = json.loads(ws.recv(timeout=5))
            assert ws_first["type"] == "snapshot" and "account" in ws_first["data"]
            ws.send(json.dumps({"action": "ping", "ts": 123456}))
            pong = None
            for _ in range(20):
                message = json.loads(ws.recv(timeout=5))
                if message["type"] == "pong":
                    pong = message
                    break
            assert pong is not None and pong["echo"] == 123456
        print(
            "03. realtime ..........",
            "WS snapshot + ping,",
            "SSE snapshot seq #" + str(sse_first["seq"]),
        )

        status, challenge = call(
            "/api/v1/auth/login", "POST", {"username": "trader", "password": "demo1234"}
        )
        assert status == 200 and challenge["stage"] == "totp"
        status, demo = call("/api/v1/auth/totp-preview?username=trader")
        assert status == 200 and len(demo["code"]) == 6
        status, login = call(
            "/api/v1/auth/totp", "POST", {"pre_token": challenge["pre_token"], "code": demo["code"]}
        )
        assert status == 200 and login["role"] == "trader"
        token = login["token"]
        status, demo2 = call("/api/v1/auth/totp-preview?username=trader")
        status, unlocked = call("/api/v1/auth/unlock", "POST", {"code": demo2["code"]}, token)
        assert status == 200 and unlocked["trading_unlocked"] is True
        print(
            "04. auth ..............",
            login["username"],
            login["role"],
            "TOTP + unlocked=",
            unlocked["trading_unlocked"],
        )

        try:
            call(
                "/api/v1/orders",
                "POST",
                {
                    "symbol": "XAUUSD",
                    "side": "buy",
                    "qty": 0.1,
                    "type": "market",
                    "sl": 2638,
                    "tp": 2660,
                },
            )
            raise AssertionError("unauthorized write unexpectedly succeeded")
        except urllib.error.HTTPError as exc:
            assert exc.code == 401, exc.code
            print("05. auth guard ........ unauthenticated write -> 401")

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
        print(
            "06. preview ...........",
            f"risk={preview['risk_pct']}%",
            f"margin=${preview['margin']}",
        )

        order_payload = dict(preview_payload, client_order_id="SMOKE-1", reason="smoke test")
        status, order = call("/api/v1/orders", "POST", order_payload, token)
        assert status == 201 and order["order"]["status"] == "FILLED"
        print("07. place order .......", order["order"]["id"], "duplicate=", order["duplicate"])

        status, detail = call("/api/v1/audit/" + order["audit_id"])
        assert status == 200
        assert detail["actor"] == "trader" and detail["ip"]
        assert detail["request_id"] and detail["hash"] and detail["prev_hash"]
        assert detail["after"]["order"]["id"] == order["order"]["id"]
        status, replay = call("/api/v1/audit/replay?entity=" + order["order"]["id"])
        assert status == 200 and any(e["id"] == order["audit_id"] for e in replay["items"])
        status, verify2 = call("/api/v1/audit/verify")
        assert verify2["ok"] is True and verify2["checked"] >= verify["checked"]
        print(
            "08. audit chain .......",
            detail["actor"] + "@" + detail["ip"],
            "seq=" + str(detail["seq"]),
            "replay=" + str(len(replay["items"])),
        )

        status, ledger = call("/api/v1/ledger/summary")
        assert status == 200 and ledger["orders"]["total"] >= 4 and ledger["fills"]["total"] >= 1
        status, ledger_check = call("/api/v1/ledger/verify")
        assert status == 200 and ledger_check["ok"] is True
        print(
            "09. trade ledger ......",
            "orders=" + str(ledger["orders"]["total"]),
            "fills=" + str(ledger["fills"]["total"]),
            "open=" + str(ledger["positions"]["open"]),
            "reconciled",
        )

        status, duplicate = call("/api/v1/orders", "POST", order_payload, token)
        assert status == 201 and duplicate["duplicate"] is True
        assert duplicate["idempotent_replay"] is True
        print(
            "10. idempotency .......",
            "same order =",
            duplicate["order"]["id"] == order["order"]["id"],
            "replayed",
        )

        # modify the seeded NEW limit order
        seeded = next(o for o in snap["orders"] if o["status"] == "NEW")
        new_price = round(seeded["price"] + 1, 2)
        status, modified = call(
            f"/api/v1/orders/{seeded['id']}/modify",
            "POST",
            {
                "price": new_price,
                "sl": round(new_price - 9, 2),
                "tp": round(new_price + 20, 2),
                "qty": 0.25,
                "reason": "smoke modify",
            },
            token,
        )
        assert (
            status == 200
            and modified["order"]["price"] == new_price
            and modified["order"]["qty"] == 0.25
        )
        print(
            "11. modify order .....",
            modified["order"]["id"],
            "price=",
            modified["order"]["price"],
            "qty=",
            modified["order"]["qty"],
        )

        pos = order["position"]["id"]
        status, partial = call(
            f"/api/v1/positions/{pos}/close",
            "POST",
            {"qty": 0.05, "reason": "smoke partial"},
            token,
        )
        assert (
            status == 200
            and partial["partial"] is True
            and abs(partial["remaining_qty"] - 0.05) < 1e-9
        )
        print(
            "12. partial close ....",
            "remaining=",
            partial["remaining_qty"],
            "realized=",
            partial["realized"],
        )

        status, flatten_req = call(
            "/api/v1/positions/flatten-all",
            "POST",
            {"confirm": "FLATTEN", "reason": "smoke flatten"},
            token,
        )
        assert status == 202 and flatten_req["approval"]["status"] == "PENDING"
        flatten_id = flatten_req["approval"]["id"]
        print("13. flatten request ..", flatten_id, "waiting second review")

        status, risk_challenge = call(
            "/api/v1/auth/login", "POST", {"username": "risk", "password": "demo1234"}
        )
        status, risk_demo = call("/api/v1/auth/totp-preview?username=risk")
        status, risk_login = call(
            "/api/v1/auth/totp",
            "POST",
            {"pre_token": risk_challenge["pre_token"], "code": risk_demo["code"]},
        )
        risk_token = risk_login["token"]
        status, risk_demo2 = call("/api/v1/auth/totp-preview?username=risk")
        call("/api/v1/auth/unlock", "POST", {"code": risk_demo2["code"]}, risk_token)

        # Dual approval: risk requests, approver reviews with a fresh TOTP.
        status, created = call(
            "/api/v1/approvals",
            "POST",
            {"action": "KILL_SWITCH", "confirm": "KILL", "reason": "smoke dual approval"},
            risk_token,
        )
        assert status == 202 and created["approval"]["status"] == "PENDING"
        approval_id = created["approval"]["id"]

        status, appr_challenge = call(
            "/api/v1/auth/login", "POST", {"username": "approver", "password": "demo1234"}
        )
        status, appr_demo = call("/api/v1/auth/totp-preview?username=approver")
        status, appr_login = call(
            "/api/v1/auth/totp",
            "POST",
            {"pre_token": appr_challenge["pre_token"], "code": appr_demo["code"]},
        )
        approver_token = appr_login["token"]

        status, appr_code = call("/api/v1/auth/totp-preview?username=approver")
        status, flatten_done = call(
            f"/api/v1/approvals/{flatten_id}/approve",
            "POST",
            {"confirm": "APPROVE", "code": appr_code["code"], "reason": "smoke flatten review"},
            approver_token,
        )
        assert status == 200 and flatten_done["approval"]["status"] == "EXECUTED"
        status, flat_snap = call("/api/v1/snapshot")
        assert flat_snap["positions"] == [] and flatten_done["approval"]["result"]["closed"] == 4
        print(
            "14. flatten approved .",
            flatten_id,
            "positions closed=",
            flatten_done["approval"]["result"]["closed"],
        )

        status, appr_code2 = call("/api/v1/auth/totp-preview?username=approver")
        status, approved = call(
            f"/api/v1/approvals/{approval_id}/approve",
            "POST",
            {"confirm": "APPROVE", "code": appr_code2["code"], "reason": "smoke review"},
            approver_token,
        )
        assert status == 200 and approved["approval"]["status"] == "EXECUTED"
        status, killed = call("/api/v1/snapshot")
        assert killed["risk"]["kill_switch"] is True
        assert killed["approvals"][0]["decided_by"] == "approver"
        print("15. kill approved .....", approval_id, "risk -> approver, kill_switch active")

        status, daily = call("/api/v1/ledger/schema")
        assert status == 200 and daily["schema_version"] >= 2
        today = time.strftime("%Y-%m-%d", time.gmtime())
        status, archived = call(f"/api/v1/audit/archive?date={today}", "POST", token=risk_token)
        assert status == 201 and archived["manifest"]["count"] >= 1
        status, archive_check = call(f"/api/v1/audit/archives/{today}/verify", token=risk_token)
        assert status == 200 and archive_check["ok"] is True
        print(
            "16. audit archive .....",
            today,
            "events=" + str(archived["manifest"]["count"]),
            "verified",
        )

        status, alert_test = call("/api/v1/alerts/test?level=P1", "POST", token=risk_token)
        assert status == 201 and alert_test["alert"]["delivery"]["ok"] is True
        status, dispatch = call("/api/v1/alerts/dispatch")
        assert status == 200 and dispatch["total"] >= 1
        assert dispatch["config"]["routes"]["P1"] == ["console", "webhook"]
        print(
            "17. alert delivery ....",
            alert_test["alert"]["id"],
            "delivered=" + str(alert_test["alert"]["delivery"]["delivered"]),
            "skipped=" + str(alert_test["alert"]["delivery"]["skipped"]),
        )

        status, rb_cov = call("/api/v1/runbooks/coverage")
        assert status == 200 and rb_cov["ok"] is True
        status, drill = call(
            "/api/v1/runbooks/RB-P1-GENERIC/drill?notes=smoke", "POST", token=risk_token
        )
        assert status == 201 and drill["drill"]["status"] == "passed"
        print(
            "18. runbook drill ....",
            drill["drill"]["runbook_id"],
            "steps=" + str(drill["drill"]["steps"]),
        )

        status, recovery = call("/api/v1/recovery")
        assert status == 200 and recovery["ok"] is True and recovery["within_target"] is True
        print(
            "19. recovery check ....",
            "restore=" + str(recovery["restore_seconds"]) + "s",
            "orders=" + str(recovery["counts"]["orders"]),
        )

        status, report = call("/api/v1/reports/daily")
        assert status == 200 and report["ok"] is True and report["checks"]
        status, report_sent = call("/api/v1/reports/daily/send", "POST", token=risk_token)
        assert status == 200 and report_sent["deliveries"]
        print(
            "20. daily report ......",
            report["date"],
            "checks=" + str(len(report["checks"])),
            "delivered=" + str(len(report_sent["deliveries"])),
        )

        status, disaster = call(
            "/api/v1/drills/process_restart?notes=smoke", "POST", token=risk_token
        )
        assert status == 201 and disaster["drill"]["status"] == "passed"
        print(
            "21. disaster drill ....",
            disaster["drill"]["scenario"],
            "checks=" + str(len(disaster["drill"]["checks"])),
        )

        status, risk_drill = call(
            "/api/v1/risk/drills/extreme_move?notes=smoke", "POST", token=risk_token
        )
        assert status == 201 and risk_drill["drill"]["status"] == "passed"
        print(
            "22. risk drill .......",
            risk_drill["drill"]["scenario"],
            "checks=" + str(len(risk_drill["drill"]["checks"])),
        )

        status, sized = call(
            "/api/v1/risk/position-size",
            "POST",
            {"symbol": "XAUUSD", "entry": 2650.0, "stop": 2645.0, "risk_pct": 0.5},
        )
        assert status == 200 and sized["suggested_lots"] > 0
        status, breakers = call("/api/v1/risk/breakers")
        assert status == 200 and "active" in breakers
        print(
            "23. risk engine ...... lots=" + str(sized["suggested_lots"]),
            "breakers=" + str(breakers["active"]),
        )

        status, data_gen = call(
            "/api/v1/data/generate?symbol=EURUSD&timeframe=M15&start=2026-12-07&end=2026-12-08",
            "POST",
            token=risk_token,
        )
        assert status == 201 and data_gen["dataset"]["rows"] > 0
        status, data_over = call("/api/v1/data/overview")
        assert status == 200 and data_over["datasets"] >= 1
        print(
            "24. data platform ..... datasets=" + str(data_over["datasets"]),
            "rows=" + str(data_over["rows"]),
        )

        status, data_ci = call("/api/v1/data/ci")
        assert status == 200 and data_ci["ok"] is True
        print(
            "25. data ci .......... checks=" + str(len(data_ci["checks"])),
            "datasets=" + str(len(data_ci["datasets"])),
        )

        status, feature_snap = call(
            "/api/v1/features/build?symbol=EURUSD&timeframe=M15", "POST", token=risk_token
        )
        assert status == 201 and feature_snap["dataset"]["rows"] > 0
        status, feature_over = call("/api/v1/features/overview")
        assert status == 200 and feature_over["datasets"] >= 1
        print(
            "26. feature snapshot .. rows=" + str(feature_snap["dataset"]["rows"]),
            "hash=" + feature_snap["dataset"]["params_hash"][:8],
        )

        status, backtest = call(
            "/api/v1/backtest/run?symbol=EURUSD&timeframe=M15&fast=5&slow=20&limit=100",
            "POST",
            token=risk_token,
        )
        assert status == 201 and backtest["metrics"]["trades"] >= 0
        print(
            "27. backtest run ......",
            backtest["run_id"],
            "return=" + str(backtest["metrics"]["total_return_pct"]) + "%",
        )

        status, cv = call("/api/v1/validation/cv?n_samples=200&n_splits=5&purge=2&embargo=2")
        assert status == 200 and cv["leakage_free"] is True
        status, sensitivity = call(
            "/api/v1/validation/sensitivity?symbol=EURUSD&timeframe=M15&fast=5&slow=20"
        )
        assert status == 200 and sensitivity["cells"]
        run_id = backtest["run_id"]
        status, monte = call(f"/api/v1/validation/monte-carlo/{run_id}?simulations=100")
        assert status == 200 and monte["trade_bootstrap"]["simulations"] == 100
        status, score = call(f"/api/v1/validation/scorecard/{run_id}?simulations=100")
        assert status == 200 and "go" in score
        status, stress = call(
            "/api/v1/validation/cost-stress?symbol=EURUSD&timeframe=M15&fast=5&slow=20"
        )
        assert status == 200 and "stressed" in stress
        print(
            "28. cost stress ......",
            "ok=" + str(stress["ok"]),
            "delta=" + str(stress["return_delta_pct"]) + "%",
        )
        print(
            "29. validation .......",
            "cv_folds=" + str(cv["n_splits"]),
            "grid=" + str(len(sensitivity["cells"])),
            "go=" + str(score["go"]),
        )

        status, reset = call("/api/v1/demo/reset", "POST", token=risk_token)
        assert status == 200 and len(reset["positions"]) == 3
        print("30. reset demo ........ 3 positions restored (risk role)")

        status, freeze = call("/api/v1/deployment/freeze", "POST", token=risk_token)
        assert status == 201 and freeze["manifest"]["ready"] is True
        print(
            "31. deployment freeze .",
            freeze["manifest"]["version"],
            "commit=" + freeze["manifest"]["git_commit"][:8],
        )

        print("\nSMOKE TEST PASSED")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        SMOKE_DB.unlink(missing_ok=True)
        if SMOKE_ARCHIVE.exists():
            for item in SMOKE_ARCHIVE.iterdir():
                item.unlink()


if __name__ == "__main__":
    raise SystemExit(main())
