"""FastAPI BFF for the trading console (simulation only)."""
from __future__ import annotations

import time
import uuid
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import ACCOUNT, APP_NAME, APP_VERSION, CONSOLE_DIR, COSTS, INSTRUMENTS, LIMITS, ROOT
from .market import MarketSimulator
from .models import (
    ClosePositionRequest,
    KillSwitchRequest,
    OrderCreateRequest,
    OrderPreviewRequest,
    StrategyActionRequest,
)
from .state import STATE, OrderRejected

app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description="外汇与黄金量化交易系统 · 可视化交易控制台 BFF（SIM 模拟）",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

market = MarketSimulator()


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or f"REQ-{uuid.uuid4().hex[:8].upper()}"
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    response.headers["X-App-Version"] = APP_VERSION
    return response


@app.exception_handler(OrderRejected)
async def order_rejected_handler(request: Request, exc: OrderRejected):
    return JSONResponse(
        status_code=422,
        content={
            "detail": {
                "message": exc.message,
                "preview": exc.preview,
                "request_id": request.headers.get("x-request-id"),
            }
        },
    )


# ------------------------------------------------------------------ read APIs
@app.get("/api/v1/health", tags=["system"])
def health():
    return {
        "status": "ok",
        "app": APP_NAME,
        "version": APP_VERSION,
        "mode": ACCOUNT["mode"],
        "uptime_s": int(time.time() - STATE.started_at),
        "kill_switch": STATE.kill_active,
        "disclaimer": "SIM 模拟环境，不构成投资建议",
    }


@app.get("/api/v1/snapshot", tags=["console"])
def snapshot():
    """Full console snapshot: account, quotes, positions, strategies, risk, connectivity."""
    return STATE.snapshot()


@app.get("/api/v1/candles", tags=["market"])
def candles(
    symbol: str = Query(default="XAUUSD"),
    tf: str = Query(default="H1", pattern="^(M15|H1|H4|D1)$"),
    limit: int = Query(default=90, ge=30, le=240),
):
    try:
        return market.candles(symbol.upper(), tf, limit)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/v1/config", tags=["system"])
def config():
    return {
        "mode": ACCOUNT["mode"],
        "account": ACCOUNT,
        "limits": LIMITS,
        "instruments": INSTRUMENTS,
        "costs": COSTS,
    }


# ------------------------------------------------------------------ write APIs
@app.post("/api/v1/orders/preview", tags=["orders"])
def preview_order(payload: OrderPreviewRequest):
    return STATE.preview(payload)


@app.post("/api/v1/orders", status_code=201, tags=["orders"])
def create_order(payload: OrderCreateRequest):
    return STATE.place(payload)


@app.post("/api/v1/orders/{order_id}/cancel", tags=["orders"])
def cancel_order(order_id: str):
    try:
        return STATE.cancel_order(order_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/v1/positions/{position_id}/close", tags=["positions"])
def close_position(position_id: str, payload: ClosePositionRequest | None = None):
    reason = payload.reason if payload else "manual close"
    try:
        return STATE.close_position(position_id, reason)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/v1/positions/flatten-all", tags=["positions"])
def flatten_all(payload: ClosePositionRequest | None = None):
    reason = payload.reason if payload else "flatten all"
    return STATE.flatten_all(reason)


@app.post("/api/v1/strategies/{strategy_id}/action", tags=["strategies"])
def strategy_action(strategy_id: str, payload: StrategyActionRequest):
    try:
        return STATE.strategy_action(strategy_id.upper(), payload.action)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/risk/kill-switch", tags=["risk"])
def kill_switch(payload: KillSwitchRequest):
    try:
        return STATE.kill_switch(payload.confirm, payload.reason)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/alerts/{alert_id}/ack", tags=["console"])
def acknowledge_alert(alert_id: str):
    try:
        return STATE.acknowledge_alert(alert_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/v1/demo/reset", tags=["system"])
def reset_demo():
    return STATE.reset_demo()


# ------------------------------------------------------------------ documents
@app.get("/design", include_in_schema=False)
def design_document():
    path = ROOT / "外汇黄金量化交易系统设计方案_v1.0.html"
    if not path.exists():
        raise HTTPException(status_code=404, detail="design document not found")
    return FileResponse(path, media_type="text/html")


@app.get("/tasks", include_in_schema=False)
def task_list():
    path = ROOT / "外汇黄金量化交易系统_开发任务清单_v1.0.html"
    if not path.exists():
        raise HTTPException(status_code=404, detail="task list not found")
    return FileResponse(path, media_type="text/html")


# ------------------------------------------------------------------ static UI
# Mounted last so /api/*, /docs, /design and /tasks keep priority.
app.mount("/", StaticFiles(directory=str(CONSOLE_DIR), html=True), name="console")


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="info")
