"""FastAPI BFF for the trading console (simulation only)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import uvicorn
from fastapi import (
    Depends,
    FastAPI,
    Header,
    HTTPException,
    Query,
    Request,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import alert_review as alert_review_platform
from . import backtest_store
from . import cointegration as cointegration_platform
from . import cost_calibration as cost_calibration_platform
from . import data as data_platform
from . import execution_compare as execution_compare_platform
from . import features as feature_platform
from . import governance as governance_platform
from . import import_data as import_data_platform
from . import meta_label as meta_label_platform
from . import monte_carlo as monte_carlo_platform
from . import parameter_scan as parameter_scan_platform
from . import portfolio as portfolio_platform
from . import research as research_platform
from . import risk_register as risk_register_platform
from . import scorecard as scorecard_platform
from . import simulation as simulation_platform
from . import simulation_acceptance as simulation_acceptance_platform
from . import strategy_analysis as strategy_analysis_platform
from . import strategy_freeze as strategy_freeze_platform
from . import validation as validation_platform
from .archive import archive_day, archive_file, get_archive, list_archives, verify_archive
from .auditctx import ACTOR, CLIENT_IP, REQUEST_ID, REQUEST_PATH
from .auth import AUTH_SERVICE, AuthError, RateLimited, Session
from .config import (
    ACCOUNT,
    APP_NAME,
    APP_VERSION,
    CONFIG_STATUS,
    CONSOLE_DIR,
    COSTS,
    INSTRUMENTS,
    LIMITS,
    ROOT,
)
from .logs import log_event, log_file, logs_schema, query_logs
from .market import MarketSimulator
from .metrics import HTTP_LATENCY, HTTP_REQUESTS, metrics_payload
from .models import (
    AcceptanceSignRequest,
    AlertReviewRequest,
    ApprovalCreateRequest,
    ApprovalDecisionRequest,
    ApprovalRejectRequest,
    ClosePositionRequest,
    CostCalibrationApplyRequest,
    FlattenAllRequest,
    KillSwitchRequest,
    LoginRequest,
    MetaLabelRequest,
    OrderCreateRequest,
    OrderModifyRequest,
    OrderPreviewRequest,
    ParameterScanRequest,
    PositionSizeRequest,
    RiskRegisterCreateRequest,
    RiskRegisterStatusRequest,
    StrategyActionRequest,
    TotpRequest,
    UnlockRequest,
)
from .realtime import RealtimeHub, encode_frame, sse_message
from .state import STATE, IdempotencyConflict, OrderRejected

market = MarketSimulator()
HUB = RealtimeHub(STATE)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await HUB.start()

    async def account_sync_loop() -> None:
        while True:
            try:
                STATE.sync_account()
            except Exception as exc:  # pragma: no cover - defensive background guard
                log_event("error", "account_sync", f"后台账户同步失败：{exc}")
            await asyncio.sleep(STATE.account_sync_interval_s)

    async def alert_escalation_loop() -> None:
        while True:
            try:
                STATE.evaluate_alert_escalations()
                STATE.maybe_send_daily_report()
            except Exception as exc:  # pragma: no cover - defensive background guard
                log_event("error", "alert_escalation", f"后台告警/日报任务失败：{exc}")
            await asyncio.sleep(15)

    async def simulation_checkpoint_loop() -> None:
        if os.environ.get("QT_SIM_AUTORUN", "0") != "1":
            return
        interval = max(10.0, float(os.environ.get("QT_SIM_TICK_SECONDS", "60")))
        while True:
            try:
                result = simulation_platform.auto_tick(_simulation_payload(), "auto")
                if result.get("recorded"):
                    STATE.audit_external(
                        "SIMULATION_CHECKPOINT_AUTO",
                        "system",
                        f"{result['day']} ok={(result.get('checkpoint') or {}).get('ok')}",
                    )
                    log_event("info", "simulation_checkpoint", "自动巡检检查点已写入")
            except Exception as exc:  # pragma: no cover - defensive background guard
                log_event("error", "simulation_checkpoint", f"自动巡检失败：{exc}")
            await asyncio.sleep(interval)

    sync_task = asyncio.create_task(account_sync_loop())
    escalation_task = asyncio.create_task(alert_escalation_loop())
    checkpoint_task = asyncio.create_task(simulation_checkpoint_loop())
    try:
        yield
    finally:
        for task in (sync_task, escalation_task, checkpoint_task):
            task.cancel()
        for task in (sync_task, escalation_task, checkpoint_task):
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await HUB.stop()


app = FastAPI(
    title=APP_NAME,
    version=APP_VERSION,
    description="外汇与黄金量化交易系统 · 可视化交易控制台 BFF（SIM 模拟）",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or f"REQ-{uuid.uuid4().hex[:8].upper()}"
    client_ip = request.client.host if request.client else "unknown"
    tokens = [
        (REQUEST_ID, REQUEST_ID.set(request_id)),
        (CLIENT_IP, CLIENT_IP.set(client_ip)),
        (REQUEST_PATH, REQUEST_PATH.set(request.url.path)),
        (ACTOR, ACTOR.set(None)),
    ]
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        session = AUTH_SERVICE.get(authorization[7:].strip())
        if session:
            ACTOR.set(session.username)
    started = time.perf_counter()
    response = None
    try:
        response = await call_next(request)
    finally:
        route = request.scope.get("route")
        route_path = getattr(route, "path", None) or "unmatched"
        status_code = response.status_code if response is not None else 500
        latency_ms = (time.perf_counter() - started) * 1000
        if request.url.path != "/metrics":
            level = "info" if status_code < 400 else "warn" if status_code < 500 else "error"
            log_event(
                level,
                "http_request",
                f"{request.method} {route_path} {status_code}",
                method=request.method,
                path=route_path,
                status=status_code,
                latency_ms=round(latency_ms, 2),
                actor=ACTOR.get(),
                ip=CLIENT_IP.get(),
                request_id=request_id,
            )
        HTTP_REQUESTS.labels(request.method, route_path, str(status_code)).inc()
        HTTP_LATENCY.labels(request.method, route_path).observe(latency_ms / 1000)
        for variable, token in reversed(tokens):
            variable.reset(token)
    assert response is not None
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


@app.exception_handler(IdempotencyConflict)
async def idempotency_conflict_handler(request: Request, exc: IdempotencyConflict):
    return JSONResponse(
        status_code=409,
        content={
            "detail": {
                "message": str(exc),
                "client_order_id": exc.client_order_id,
                "existing_order_id": exc.existing_order_id,
                "request_id": request.headers.get("x-request-id"),
            }
        },
    )


# ------------------------------------------------------------------ auth
def get_session(authorization: str | None = Header(default=None)) -> Session:
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    session = AUTH_SERVICE.get(token)
    if not session:
        raise HTTPException(status_code=401, detail="未登录或会话已失效")
    return session


def require_unlocked(session: Session = Depends(get_session)) -> Session:
    if not session.trading_unlocked:
        raise HTTPException(status_code=403, detail="交易模式未解锁")
    return session


def require_trader(session: Session = Depends(require_unlocked)) -> Session:
    if session.role not in ("trader", "risk"):
        raise HTTPException(status_code=403, detail="当前角色无交易权限")
    return session


def require_risk(session: Session = Depends(require_unlocked)) -> Session:
    if session.role != "risk":
        raise HTTPException(status_code=403, detail="需要风控角色")
    return session


def require_approver(session: Session = Depends(get_session)) -> Session:
    """Approver role, or an unlocked risk user, may perform second-person review."""
    if session.role == "approver":
        return session
    if session.role == "risk" and session.trading_unlocked:
        return session
    raise HTTPException(status_code=403, detail="需要 approver 角色或已解锁的 risk 角色")


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _rate_limited(exc: RateLimited) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=str(exc),
        headers={"Retry-After": str(exc.retry_after)},
    )


@app.post("/api/v1/auth/login", tags=["auth"])
def login(payload: LoginRequest, request: Request):
    """Step 1: password -> short-lived TOTP challenge (no access token yet)."""
    ip = _client_ip(request)
    try:
        result = AUTH_SERVICE.begin_login(payload.username, payload.password, ip)
    except RateLimited as exc:
        STATE.audit_external("AUTH_RATE_LIMIT", payload.username, "password stage")
        raise _rate_limited(exc) from exc
    except AuthError as exc:
        STATE.audit_external("AUTH_LOGIN_FAILED", payload.username, str(exc))
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    STATE.audit_external("AUTH_LOGIN_CHALLENGE", payload.username, "password ok, TOTP required")
    return result


@app.post("/api/v1/auth/totp", tags=["auth"])
def verify_totp_login(payload: TotpRequest, request: Request):
    """Step 2: TOTP -> access JWT + server-side session."""
    ip = _client_ip(request)
    try:
        result = AUTH_SERVICE.complete_totp(payload.pre_token, payload.code, ip)
    except RateLimited as exc:
        raise _rate_limited(exc) from exc
    except AuthError as exc:
        STATE.audit_external("AUTH_TOTP_FAILED", "unknown", str(exc))
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    STATE.audit_external("AUTH_LOGIN", result["username"], "TOTP verified")
    return result


@app.get("/api/v1/auth/totp-preview", tags=["auth"])
def totp_preview(username: str = Query(...)):
    """Demo-only helper: returns the current TOTP code for local UI testing."""
    try:
        return AUTH_SERVICE.preview_totp(username)
    except AuthError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.get("/api/v1/auth/me", tags=["auth"])
def me(session: Session = Depends(get_session)):
    return session.public()


@app.post("/api/v1/auth/unlock", tags=["auth"])
def unlock_trading(
    payload: UnlockRequest,
    request: Request,
    session: Session = Depends(get_session),
):
    ip = _client_ip(request)
    try:
        session = AUTH_SERVICE.unlock(session, payload.code, ip)
    except RateLimited as exc:
        raise _rate_limited(exc) from exc
    except AuthError as exc:
        STATE.audit_external("AUTH_UNLOCK_FAILED", session.username, str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE.audit_external("AUTH_UNLOCK", session.username, "trading unlocked")
    return session.public()


@app.post("/api/v1/auth/logout", tags=["auth"])
def logout(session: Session = Depends(get_session)):
    STATE.audit_external("AUTH_LOGOUT", session.username, "session revoked")
    AUTH_SERVICE.logout(session)
    return {"ok": True}


# ------------------------------------------------------------------ read APIs
@app.get("/metrics", include_in_schema=False)
def metrics():
    payload, content_type = metrics_payload(HUB, STATE)
    return Response(content=payload, media_type=content_type)


@app.get("/api/v1/health", tags=["system"])
def health():
    return {
        "status": "ok",
        "app": APP_NAME,
        "version": APP_VERSION,
        "mode": ACCOUNT["mode"],
        "uptime_s": int(time.time() - STATE.started_at),
        "kill_switch": STATE.kill_active,
        "reconcile_ok": STATE.reconcile_ok,
        "account_sync_ok": STATE.sync_ok,
        "disclaimer": "SIM 模拟环境，不构成投资建议",
    }


@app.get("/api/v1/risk/parameters", tags=["risk"])
def risk_parameters():
    return STATE.risk_parameters()


@app.get("/api/v1/risk/rules", tags=["risk"])
def risk_rules():
    return {"rules": STATE.risk_parameters()["rules"]}


@app.post("/api/v1/risk/position-size", tags=["risk"])
def risk_position_size(payload: PositionSizeRequest):
    try:
        return STATE.position_size(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/v1/risk/breakers", tags=["risk"])
def risk_breakers():
    return STATE.risk_breaker_view()


@app.post("/api/v1/risk/breakers/reset", tags=["risk"])
def risk_breakers_reset(
    reason: str | None = Query(default=None),
    session: Session = Depends(require_risk),
):
    return STATE.reset_breakers(session.username, reason or "")


@app.get("/api/v1/risk/register", tags=["risk"])
def risk_register():
    """Weekly risk register and overdue review summary."""
    return risk_register_platform.summary()


@app.post("/api/v1/risk/register", tags=["risk"], status_code=201)
def risk_register_create(
    payload: RiskRegisterCreateRequest,
    session: Session = Depends(require_risk),
):
    try:
        entry = risk_register_platform.create_entry(
            payload.week,
            payload.title,
            payload.owner,
            session.username,
            payload.likelihood,
            payload.impact,
            payload.category,
            payload.mitigation,
            payload.review_date,
            payload.status,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE.audit_external(
        "RISK_REGISTER_CREATE",
        session.username,
        f"{entry['id']} {entry['week']} {entry['level']} {entry['title']}",
    )
    return entry


@app.post("/api/v1/risk/register/{entry_id}/status", tags=["risk"])
def risk_register_status(
    entry_id: str,
    payload: RiskRegisterStatusRequest,
    session: Session = Depends(require_risk),
):
    try:
        entry = risk_register_platform.update_status(
            entry_id, payload.status, payload.reason, session.username
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE.audit_external(
        "RISK_REGISTER_STATUS",
        session.username,
        f"{entry_id} {entry['status']} {payload.reason}",
    )
    return entry


@app.get("/api/v1/risk/decisions", tags=["risk"])
def risk_decisions(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    ok: bool | None = Query(default=None),
):
    return STATE.risk_decisions(limit, offset, ok)


@app.get("/api/v1/risk/decisions/{decision_id}", tags=["risk"])
def risk_decision_detail(decision_id: str):
    item = STATE.risk_decision_detail(decision_id)
    if not item:
        raise HTTPException(status_code=404, detail="风控决策不存在")
    return item


@app.post("/api/v1/risk/decisions/{decision_id}/replay", tags=["risk"])
def replay_risk_decision(decision_id: str, _: Session = Depends(require_risk)):
    try:
        return STATE.replay_risk_decision(decision_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/v1/risk/drills", tags=["risk"])
def risk_drills():
    return STATE.risk_drill_overview()


@app.post("/api/v1/risk/drills/{scenario}", tags=["risk"], status_code=201)
def run_risk_drill(
    scenario: str,
    notes: str | None = Query(default=None),
    session: Session = Depends(require_risk),
):
    try:
        return STATE.run_risk_drill(scenario, session.username, notes or "")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/v1/account/sync", tags=["account"])
def account_sync():
    """Refresh and return broker/local account + margin drift."""
    return STATE.sync_account()


@app.post("/api/v1/account/sync", tags=["account"])
def account_sync_now(session: Session = Depends(require_trader)):
    result = STATE.sync_account(force=True)
    STATE.audit_external(
        "ACCOUNT_SYNC_MANUAL",
        session.username,
        f"手动同步账户，最大偏差 {result['drift_pct']:.2f}%",
    )
    return result


@app.get("/api/v1/logs", tags=["logs"])
def logs(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    level: str | None = Query(default=None),
    event: str | None = Query(default=None),
    q: str | None = Query(default=None),
    date: str | None = Query(default=None),
):
    """Structured JSONL logs with level/event/full-text filters."""
    return query_logs(limit, offset, level, event, q, date)


@app.get("/api/v1/logs/schema", tags=["logs"])
def logs_schema_endpoint():
    """Field dictionary, redaction rules and Loki labels."""
    return logs_schema()


@app.get("/api/v1/logs/download", tags=["logs"])
def logs_download(date: str | None = Query(default=None)):
    day = date or datetime.now(UTC).date().isoformat()
    path = log_file(day)
    if not path:
        raise HTTPException(status_code=404, detail="日志文件不存在")
    return FileResponse(path, media_type="application/x-ndjson", filename=path.name)


@app.get("/api/v1/snapshot", tags=["console"])
def snapshot():
    """Full console snapshot: account, quotes, positions, strategies, risk, connectivity."""
    data = STATE.snapshot()
    data["meta"]["seq"] = HUB.seq
    return data


@app.get("/api/v1/audit", tags=["console"])
def audit_events(
    limit: int = Query(default=25, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    action: str | None = Query(default=None),
    q: str | None = Query(default=None),
):
    """Append-only audit history with filters and pagination (read-only)."""
    return STATE.audit_query(limit, offset, action, q)


@app.post("/api/v1/audit/archive", tags=["audit"], status_code=201)
def audit_archive(
    date: str | None = Query(default=None),
    session: Session = Depends(require_risk),
):
    day = date or (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    if not STATE.store:
        raise HTTPException(status_code=400, detail="内存模式不支持归档")
    try:
        manifest = archive_day(STATE.store, day, session.username)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE.audit_external("AUDIT_ARCHIVED", session.username, f"{day} 归档 {manifest['count']} 条")
    return {"manifest": manifest}


@app.get("/api/v1/audit/archives", tags=["audit"])
def audit_archives():
    return {"items": list_archives()}


@app.get("/api/v1/audit/archives/{day}/verify", tags=["audit"])
def audit_archive_verify(day: str):
    if not STATE.store:
        raise HTTPException(status_code=400, detail="内存模式不支持归档校验")
    if not get_archive(day):
        raise HTTPException(status_code=404, detail="归档不存在")
    return verify_archive(STATE.store, day)


@app.get("/api/v1/audit/archives/{day}/download", tags=["audit"])
def audit_archive_download(day: str):
    path = archive_file(day)
    if not path:
        raise HTTPException(status_code=404, detail="归档不存在")
    return FileResponse(path, media_type="application/x-ndjson", filename=path.name)


@app.get("/api/v1/audit/verify", tags=["audit"])
def audit_verify():
    """Recompute the HMAC chain and report the first broken link (read-only)."""
    return STATE.audit_verify()


@app.get("/api/v1/audit/export", tags=["audit"])
def audit_export(
    action: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=5000, ge=1, le=10000),
):
    """Download matching audit rows as CSV, including before/after and hashes."""
    csv_text = STATE.audit_export(action, q, limit)
    return Response(
        content="\ufeff" + csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="qt-audit.csv"'},
    )


@app.get("/api/v1/audit/replay", tags=["audit"])
def audit_replay(
    entity: str | None = Query(default=None),
    action: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
):
    """Chronological before/after timeline for an entity or action prefix."""
    return STATE.audit_replay(entity, action, limit)


@app.get("/api/v1/audit/{audit_id}", tags=["audit"])
def audit_detail(audit_id: str):
    item = STATE.audit_detail(audit_id)
    if not item:
        raise HTTPException(status_code=404, detail="审计事件不存在")
    return item


# ------------------------------------------------------------------ execution quality
@app.get("/api/v1/execution/summary", tags=["execution"])
def execution_summary(date: str | None = Query(default=None)):
    return STATE.execution_summary(date)


@app.post("/api/v1/execution/recompute", tags=["execution"])
def execution_recompute(date: str | None = Query(default=None), _: Session = Depends(require_risk)):
    return STATE.execution_summary(date, force=True)


# ------------------------------------------------------------------ OMS audit replay
@app.get("/api/v1/oms/audit/summary", tags=["oms"])
def oms_audit_summary(limit: int = Query(default=200, ge=1, le=500)):
    """Replay coverage across recent orders (events / audits / fills / positions)."""
    return STATE.oms_audit_summary(limit)


@app.get("/api/v1/oms/orders/{order_id}/replay", tags=["oms"])
def oms_order_replay(order_id: str):
    """Full decision timeline for one order: state transitions, fills, audits."""
    try:
        return STATE.order_replay(order_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="订单不存在") from exc


# ------------------------------------------------------------------ reconciliation
@app.get("/api/v1/reconcile", tags=["ledger"])
def reconcile_status():
    """Last startup/manual reconciliation result (snapshot vs ledger vs audit chain)."""
    return STATE.last_reconcile or STATE.reconcile_all("startup")


@app.post("/api/v1/reconcile/run", tags=["ledger"])
def reconcile_run(_: Session = Depends(require_risk)):
    return STATE.run_reconcile("manual")


# ------------------------------------------------------------------ ledger
@app.get("/api/v1/ledger/schema", tags=["ledger"])
def ledger_schema():
    return STATE.ledger_schema()


@app.get("/api/v1/ledger/daily", tags=["ledger"])
def ledger_daily(
    date: str | None = Query(default=None),
    _: Session = Depends(get_session),
):
    day = date or (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    try:
        return STATE.ledger_daily(day)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/v1/reports/daily", tags=["reports"])
def daily_report(date: str | None = Query(default=None)):
    """Daily PnL / trades / positions / costs + reconciliation checks."""
    return STATE.daily_report(date)


@app.post("/api/v1/reports/daily/send", tags=["reports"])
def send_daily_report(
    date: str | None = Query(default=None),
    session: Session = Depends(require_risk),
):
    return STATE.send_daily_report(date, session.username)


@app.get("/api/v1/ledger/summary", tags=["ledger"])
def ledger_summary():
    """Normalized trade ledger counts (orders / fills / positions)."""
    return STATE.ledger_summary()


@app.get("/api/v1/ledger/verify", tags=["ledger"])
def ledger_verify():
    """Reconcile normalized tables against the in-memory trading snapshot."""
    return STATE.ledger_verify()


@app.get("/api/v1/ledger/orders", tags=["ledger"])
def ledger_orders(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    status: str | None = Query(default=None),
    symbol: str | None = Query(default=None),
):
    return STATE.ledger_orders(limit, offset, status, symbol)


@app.get("/api/v1/ledger/fills", tags=["ledger"])
def ledger_fills(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    symbol: str | None = Query(default=None),
    kind: str | None = Query(default=None),
):
    return STATE.ledger_fills(limit, offset, symbol, kind)


@app.get("/api/v1/ledger/positions", tags=["ledger"])
def ledger_positions(
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    status: str | None = Query(default=None),
    symbol: str | None = Query(default=None),
):
    return STATE.ledger_positions(limit, offset, status, symbol)


@app.get("/api/v1/stream", tags=["realtime"])
async def stream(
    request: Request,
    since: int | None = Query(default=None, ge=0),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
):
    """Server-Sent Events fallback: snapshot + delta frames with sequence replay."""
    resume = since
    if last_event_id:
        try:
            resume = int(last_event_id)
        except ValueError:
            resume = since
    initial, queue = HUB.subscribe(resume)

    async def generator():
        yield "retry: 1000\n\n"
        for frame in initial:
            yield sse_message(frame)
        try:
            while True:
                try:
                    frame = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield sse_message(frame)
        finally:
            HUB.unsubscribe(queue)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/v1/realtime", tags=["realtime"])
def realtime_info():
    """Observability for the realtime hub (sequence, clients, backpressure)."""
    return HUB.info()


@app.websocket("/ws")
async def realtime_socket(
    websocket: WebSocket,
    since: int | None = Query(default=None, ge=0),
):
    """Bidirectional realtime channel: server pushes frames, client may ping/resync.

    The channel is read-only for trading data; order mutations must still go
    through the authenticated REST endpoints and the shared risk/OMS pipeline.
    """
    await websocket.accept()
    initial, queue = HUB.subscribe(since)
    send_lock = asyncio.Lock()

    async def send(payload: dict) -> None:
        async with send_lock:
            await websocket.send_text(encode_frame(payload))

    try:
        for frame in initial:
            await send(frame)
        await send(
            {
                "type": "hello",
                "seq": HUB.seq,
                "revision": HUB.revision,
                "interval_ms": int(HUB.interval * 1000),
                "ts": time.time(),
            }
        )
    except (WebSocketDisconnect, RuntimeError):
        HUB.unsubscribe(queue)
        return

    async def reader() -> None:
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    message = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                action = message.get("action")
                if action == "ping":
                    await send(
                        {
                            "type": "pong",
                            "seq": HUB.seq,
                            "revision": HUB.revision,
                            "ts": time.time(),
                            "echo": message.get("ts"),
                        }
                    )
                elif action == "snapshot":
                    await send(HUB.snapshot_frame())
                elif action == "resync":
                    target = message.get("since")
                    try:
                        target = int(target) if target is not None else None
                    except (TypeError, ValueError):
                        target = None
                    frames = HUB.frames_since(target) or [HUB.snapshot_frame()]
                    for frame in frames:
                        await send(frame)
        except (WebSocketDisconnect, RuntimeError):
            return

    reader_task = asyncio.create_task(reader())
    try:
        while True:
            frame = await queue.get()
            await send(frame)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        reader_task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await reader_task
        HUB.unsubscribe(queue)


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


@app.get("/api/v1/governance/board", tags=["system"])
def governance_board():
    """Iteration board: task status, risk register, ADR and release state."""
    return governance_platform.board()


@app.get("/api/v1/config", tags=["system"])
def config():
    return {
        "mode": ACCOUNT["mode"],
        "account": ACCOUNT,
        "limits": LIMITS,
        "instruments": INSTRUMENTS,
        "costs": COSTS,
        "validation": CONFIG_STATUS,
    }


# ------------------------------------------------------------------ write APIs
@app.get("/api/v1/idempotency", tags=["orders"])
def idempotency_summary():
    """Recent idempotency keys, replay hits and order mapping."""
    return STATE.idempotency_summary()


@app.post("/api/v1/idempotency/purge", tags=["orders"])
def idempotency_purge(
    days: int = Query(default=7, ge=1, le=90),
    _: Session = Depends(require_risk),
):
    return STATE.purge_idempotency(days)


@app.post("/api/v1/orders/preview", tags=["orders"])
def preview_order(payload: OrderPreviewRequest):
    return STATE.preview(payload)


@app.post("/api/v1/orders", status_code=201, tags=["orders"])
def create_order(payload: OrderCreateRequest, _: Session = Depends(require_trader)):
    return STATE.place(payload)


@app.post("/api/v1/orders/{order_id}/cancel", tags=["orders"])
def cancel_order(order_id: str, _: Session = Depends(require_trader)):
    try:
        return STATE.cancel_order(order_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/v1/orders/{order_id}/modify", tags=["orders"])
def modify_order(
    order_id: str,
    payload: OrderModifyRequest,
    _: Session = Depends(require_trader),
):
    try:
        return STATE.modify_order(order_id, payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/v1/positions/{position_id}/close", tags=["positions"])
def close_position(
    position_id: str,
    payload: ClosePositionRequest | None = None,
    _: Session = Depends(require_trader),
):
    reason = payload.reason if payload else "manual close"
    qty = payload.qty if payload else None
    try:
        return STATE.close_position(position_id, reason, qty)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/v1/positions/flatten-all", tags=["positions"], status_code=202)
def flatten_all(
    payload: FlattenAllRequest | None = None,
    session: Session = Depends(require_trader),
):
    """Request flatten-all review. A second user must approve before execution."""
    reason = payload.reason if payload else "flatten all"
    confirm = (payload.confirm if payload else "").strip().upper()
    if confirm != "FLATTEN":
        raise HTTPException(status_code=400, detail="确认文本必须为 FLATTEN")
    try:
        approval = STATE.request_approval("FLATTEN_ALL", reason, session.username)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"approval": approval, "message": "已创建一键全平复核申请，等待第二人批准"}


@app.post("/api/v1/strategies/{strategy_id}/action", tags=["strategies"])
def strategy_action(
    strategy_id: str, payload: StrategyActionRequest, _: Session = Depends(require_trader)
):
    try:
        return STATE.strategy_action(strategy_id.upper(), payload.action)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/risk/kill-switch", tags=["risk"], status_code=202)
def kill_switch(payload: KillSwitchRequest, session: Session = Depends(require_risk)):
    """Request Kill Switch review. A second user must approve before execution."""
    if payload.confirm.strip().upper() != "KILL":
        raise HTTPException(status_code=400, detail="确认文本必须为 KILL")
    try:
        approval = STATE.request_approval("KILL_SWITCH", payload.reason, session.username)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"approval": approval, "message": "已创建复核申请，等待第二人批准"}


@app.post("/api/v1/approvals", tags=["approvals"], status_code=202)
def create_approval(payload: ApprovalCreateRequest, session: Session = Depends(require_risk)):
    if payload.confirm.strip().upper() != "KILL":
        raise HTTPException(status_code=400, detail="确认文本必须为 KILL")
    try:
        approval = STATE.request_approval(payload.action, payload.reason, session.username)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"approval": approval, "message": "已创建复核申请，等待第二人批准"}


@app.get("/api/v1/approvals", tags=["approvals"])
def list_approvals(
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _: Session = Depends(get_session),
):
    return {"items": STATE.list_approvals(status, limit)}


@app.post("/api/v1/approvals/{approval_id}/approve", tags=["approvals"])
def approve_approval(
    approval_id: str,
    payload: ApprovalDecisionRequest,
    request: Request,
    session: Session = Depends(require_approver),
):
    if payload.confirm.strip().upper() != "APPROVE":
        raise HTTPException(status_code=400, detail="确认文本必须为 APPROVE")
    try:
        AUTH_SERVICE.verify_step_up(session, payload.code, _client_ip(request))
    except RateLimited as exc:
        raise _rate_limited(exc) from exc
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    try:
        approval = STATE.approve_approval(approval_id, session.username, payload.reason)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"approval": approval, "message": "复核通过并已执行"}


@app.post("/api/v1/approvals/{approval_id}/reject", tags=["approvals"])
def reject_approval(
    approval_id: str,
    payload: ApprovalRejectRequest,
    session: Session = Depends(require_approver),
):
    try:
        approval = STATE.reject_approval(approval_id, session.username, payload.reason)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"approval": approval, "message": "已驳回复核申请"}


@app.get("/api/v1/data/overview", tags=["data"])
def data_overview():
    return data_platform.data_overview()


@app.get("/api/v1/data/manifest", tags=["data"])
def data_manifest():
    return data_platform.manifest()


@app.get("/api/v1/data/bars", tags=["data"])
def data_bars(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="M1"),
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=5000),
    columns: str | None = Query(default=None),
):
    try:
        selected = [item.strip() for item in columns.split(",")] if columns else None
        return data_platform.load_bars(symbol, timeframe, start, end, limit, selected)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/data/generate", tags=["data"], status_code=201)
def data_generate(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="M1"),
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    session: Session = Depends(require_risk),
):
    try:
        entry = data_platform.generate_and_store(symbol, timeframe, start, end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE.audit_external(
        "DATA_GENERATED",
        session.username,
        f"{symbol} {timeframe} {entry['rows']} rows",
    )
    return {"dataset": entry, "manifest_version": data_platform.manifest()["version"]}


@app.get("/api/v1/data/quality", tags=["data"])
def data_quality(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="M1"),
):
    try:
        return data_platform.quality_audit(symbol, timeframe)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/v1/data/cross-source", tags=["data"])
def data_cross_source(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="M1"),
):
    try:
        return data_platform.cross_source_audit(symbol, timeframe)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/v1/data/ci", tags=["data"])
def data_ci():
    return data_platform.run_data_ci(write_report=False)


@app.post("/api/v1/data/ci/run", tags=["data"], status_code=201)
def data_ci_run(session: Session = Depends(require_risk)):
    report = data_platform.run_data_ci(write_report=True)
    STATE.audit_external(
        "DATA_CI_RUN",
        session.username,
        f"data ci ok={report['ok']} datasets={len(report['datasets'])}",
    )
    return report


@app.get("/api/v1/data/calendar", tags=["data"])
def data_calendar(
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
):
    try:
        return data_platform.market_calendar(start, end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/v1/data/import/files", tags=["data"])
def data_import_files():
    return {"root": "data/import", "items": import_data_platform.list_files()}


@app.post("/api/v1/data/import/validate", tags=["data"])
def data_import_validate(
    path: str = Query(...),
    symbol: str = Query(default="EURUSD"),
    timeframe: str = Query(default="M15"),
):
    try:
        frame, quality = import_data_platform.read_csv(path)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "ok": quality.get("ok", False),
        "accepted": True,
        "symbol": symbol.upper(),
        "timeframe": timeframe,
        "rows": len(frame),
        "quality": quality,
    }


@app.post("/api/v1/data/import/csv", tags=["data"], status_code=201)
def data_import_csv(
    path: str = Query(...),
    symbol: str = Query(default="EURUSD"),
    timeframe: str = Query(default="M15"),
    session: Session = Depends(require_risk),
):
    try:
        result = import_data_platform.import_csv(path, symbol, timeframe)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE.audit_external(
        "DATA_CSV_IMPORT",
        session.username,
        f"{symbol.upper()} {timeframe} rows={result['rows']} quality_ok={result['ok']}",
    )
    return result


@app.get("/api/v1/data/costs", tags=["data"])
def data_costs():
    return data_platform.load_costs()


@app.get("/api/v1/features/spec", tags=["features"])
def features_spec():
    return feature_platform.feature_spec()


@app.get("/api/v1/features/overview", tags=["features"])
def features_overview():
    return feature_platform.feature_overview()


@app.get("/api/v1/features/snapshot", tags=["features"])
def features_snapshot(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="M1"),
    limit: int = Query(default=200, ge=1, le=5000),
):
    try:
        return feature_platform.load_feature_snapshot(symbol, timeframe, limit)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/v1/features/build", tags=["features"], status_code=201)
def features_build(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="M1"),
    start: str | None = Query(default=None),
    end: str | None = Query(default=None),
    session: Session = Depends(require_risk),
):
    try:
        entry = feature_platform.write_feature_snapshot(symbol, timeframe, start, end)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE.audit_external(
        "FEATURE_SNAPSHOT",
        session.username,
        f"{symbol} {timeframe} rows={entry['rows']} hash={entry['params_hash'][:8]}",
    )
    return {
        "dataset": entry,
        "manifest_version": feature_platform.feature_overview()["manifest_version"],
    }


@app.get("/api/v1/research/summary", tags=["features"])
def research_summary(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="M1"),
    limit: int = Query(default=500, ge=10, le=5000),
):
    try:
        return research_platform.research_summary(symbol, timeframe, limit)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/v1/research/export", tags=["features"], status_code=201)
def research_export(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="M1"),
    limit: int = Query(default=500, ge=10, le=5000),
    session: Session = Depends(require_risk),
):
    try:
        result = research_platform.export_signals(symbol, timeframe, limit=limit)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    STATE.audit_external(
        "RESEARCH_EXPORT",
        session.username,
        f"{symbol} {timeframe} rows={result['rows']}",
    )
    return result


@app.get("/api/v1/research/s1-analysis", tags=["features"])
def research_s1_analysis(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="H1"),
):
    try:
        frame = data_platform.load_frame(symbol, timeframe)
        return strategy_analysis_platform.s1_regime_analysis(frame)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/v1/research/parameter-groups", tags=["features"])
def research_parameter_groups(
    symbols: str = Query(default="XAUUSD,EURUSD,GBPUSD,AUDUSD"),
    timeframe: str = Query(default="H1"),
):
    frames = {}
    for symbol in [item.strip().upper() for item in symbols.split(",") if item.strip()]:
        try:
            frames[symbol] = data_platform.load_frame(symbol, timeframe)
        except FileNotFoundError:
            continue
    if not frames:
        raise HTTPException(status_code=404, detail="没有可用数据")
    return strategy_analysis_platform.multi_symbol_parameter_groups(frames)


@app.get("/api/v1/research/portfolio", tags=["features"])
def research_portfolio(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="H1"),
):
    try:
        frame = data_platform.load_frame(symbol, timeframe)
        return portfolio_platform.portfolio_report(frame)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/v1/strategies/freeze", tags=["features"])
def strategies_freeze_status():
    return strategy_freeze_platform.strategy_freeze_manifest()


@app.post("/api/v1/strategies/freeze", tags=["features"], status_code=201)
def strategies_freeze(session: Session = Depends(require_risk)):
    try:
        result = strategy_freeze_platform.freeze_strategies(session.username)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    STATE.audit_external(
        "STRATEGY_FROZEN",
        session.username,
        f"策略冻结 {result['manifest']['version']} strategies={len(result['manifest']['strategies'])}",
    )
    return result


def _simulation_payload() -> dict[str, object]:
    connectivity = STATE._connectivity()
    audit = STATE.audit_verify()
    return {
        "heartbeat_ms": connectivity.get("heartbeat_ms", 999),
        "tick_age_s": connectivity.get("tick_age_s", 99),
        "reconcile_ok": STATE.reconcile_ok,
        "sync_ok": STATE.sync_ok,
        "audit_ok": audit.get("ok", False),
        "audit_head": audit.get("head_seq", 0),
        "unacknowledged": sum(1 for alert in STATE.alerts if not alert.get("acknowledged")),
        "kill_switch": STATE.kill_active,
    }


@app.get("/api/v1/simulation/status", tags=["validation"])
def simulation_status():
    return simulation_platform.status(_simulation_payload())


@app.post("/api/v1/simulation/start", tags=["validation"], status_code=201)
def simulation_start(
    days: int = Query(default=28, ge=1, le=120),
    session: Session = Depends(require_risk),
):
    result = simulation_platform.start_run(days, session.username)
    STATE.audit_external("SIMULATION_START", session.username, result["run_id"])
    return result


@app.post("/api/v1/simulation/checkpoint", tags=["validation"], status_code=201)
def simulation_checkpoint(
    notes: str | None = Query(default=None),
    session: Session = Depends(require_risk),
):
    try:
        result = simulation_platform.record_checkpoint(
            _simulation_payload(), session.username, notes or ""
        )
    except KeyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    STATE.audit_external("SIMULATION_CHECKPOINT", session.username, f"ok={result['ok']}")
    return result


def _acceptance_report() -> dict[str, object]:
    simulation = simulation_platform.status(_simulation_payload())
    actual = STATE.execution_summary()
    theory = execution_compare_platform.default_theoretical()
    execution = execution_compare_platform.compare_execution(
        theory["slippage_pips"],
        float(actual.get("avg_slippage_pips", 0)),
        theory["fill_rate_pct"],
        float(actual.get("fill_rate_pct", 0)),
        theory["latency_ms"],
        float(actual.get("p50_latency_ms", 0)),
    )
    return simulation_acceptance_platform.build_report(
        simulation,
        execution,
        _cost_calibration_report("XAUUSD", None),
        alert_review_platform.summary(STATE.alerts),
        strategy_freeze_platform.strategy_freeze_manifest(),
    )


@app.get("/api/v1/simulation/acceptance", tags=["validation"])
def simulation_acceptance():
    report = _acceptance_report()
    simulation_acceptance_platform.save_report(report)
    report["signatures"] = simulation_acceptance_platform.recent_signatures()
    return report


@app.post("/api/v1/simulation/acceptance/sign", tags=["validation"], status_code=201)
def simulation_acceptance_sign(
    payload: AcceptanceSignRequest,
    session: Session = Depends(require_approver),
):
    report = simulation_acceptance_platform.load_report(payload.report_id)
    if not report:
        raise HTTPException(status_code=404, detail="验收报告不存在，请重新生成")
    try:
        result = simulation_acceptance_platform.sign_report(
            report,
            session.username,
            session.role,
            payload.decision,
            payload.comment,
            payload.confirm,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE.audit_external(
        "SIMULATION_ACCEPTANCE_SIGN",
        session.username,
        f"{result['report']['report_id']} {result['signature']['decision']} "
        f"role={session.role}",
    )
    return result


@app.get("/api/v1/simulation/auto", tags=["validation"])
def simulation_auto_status():
    return simulation_platform.auto_status()


@app.post("/api/v1/simulation/auto/checkpoint", tags=["validation"], status_code=201)
def simulation_auto_checkpoint(session: Session = Depends(require_risk)):
    result = simulation_platform.auto_tick(_simulation_payload(), session.username)
    if result.get("recorded"):
        STATE.audit_external(
            "SIMULATION_CHECKPOINT_AUTO",
            session.username,
            f"{result['day']} ok={(result.get('checkpoint') or {}).get('ok')}",
        )
    return result


@app.get("/api/v1/simulation/checkpoints", tags=["validation"])
def simulation_checkpoints(limit: int = Query(default=30, ge=1, le=200)):
    return {
        "count": simulation_platform.checkpoint_count(),
        "daily": simulation_platform.daily_progress(),
        "items": simulation_platform.checkpoint_history(limit),
    }


@app.get("/api/v1/validation/execution-compare", tags=["validation"])
def validation_execution_compare(
    run_id: str | None = Query(default=None),
    date: str | None = Query(default=None),
):
    if run_id and not backtest_store.load_run(run_id):
        raise HTTPException(status_code=404, detail="回测结果不存在")
    actual = STATE.execution_summary(date)
    theory = execution_compare_platform.default_theoretical()
    return execution_compare_platform.compare_execution(
        theory["slippage_pips"],
        float(actual.get("avg_slippage_pips", 0)),
        theory["fill_rate_pct"],
        float(actual.get("fill_rate_pct", 0)),
        theory["latency_ms"],
        float(actual.get("p50_latency_ms", 0)),
    )


def _cost_calibration_report(symbol: str, date: str | None) -> dict[str, object]:
    symbol = symbol.upper()
    if symbol not in INSTRUMENTS:
        raise HTTPException(status_code=400, detail=f"未知品种：{symbol}")
    return cost_calibration_platform.build_report(
        symbol,
        STATE.quotes.get(symbol),
        STATE.spread_history.get(symbol, []),
        STATE.execution_summary(date),
    )


@app.get("/api/v1/validation/cost-calibration", tags=["validation"])
def validation_cost_calibration(
    symbol: str = Query(default="XAUUSD"),
    date: str | None = Query(default=None),
):
    return _cost_calibration_report(symbol, date)


@app.post("/api/v1/validation/cost-calibration/apply", tags=["validation"], status_code=201)
def validation_cost_calibration_apply(
    payload: CostCalibrationApplyRequest,
    session: Session = Depends(require_risk),
):
    if payload.confirm != "CALIBRATE":
        raise HTTPException(status_code=400, detail="confirm 必须为 CALIBRATE")
    report = _cost_calibration_report(payload.symbol, payload.date)
    try:
        proposal = cost_calibration_platform.apply_report(report, session.username)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    STATE.audit_external(
        "COST_CALIBRATION",
        session.username,
        f"{payload.symbol} max_dev={report['max_deviation_pct']}% path={proposal['path']}",
    )
    return {
        "proposal": proposal,
        "report": report,
        "reason": payload.reason,
    }


@app.post("/api/v1/backtest/run", tags=["backtest"], status_code=201)
def backtest_run(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="M15"),
    strategy: str = Query(default="ema_cross"),
    fast: int = Query(default=20, ge=2, le=200),
    slow: int = Query(default=50, ge=3, le=500),
    qty: float = Query(default=0.1, gt=0, le=20),
    params: str | None = Query(default=None, description="策略参数 JSON"),
    initial_equity: float = Query(default=100_000.0, gt=0),
    limit: int = Query(default=2000, ge=50, le=20000),
    session: Session = Depends(require_risk),
):
    strategy_params: dict[str, object] = {"fast": fast, "slow": slow, "qty": qty}
    if params:
        try:
            extra = json.loads(params)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="params 必须为 JSON 对象") from exc
        if not isinstance(extra, dict):
            raise HTTPException(status_code=400, detail="params 必须为 JSON 对象")
        strategy_params.update(extra)
    try:
        result = backtest_store.run_backtest(
            symbol,
            timeframe,
            strategy,
            strategy_params,
            initial_equity,
            limit,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE.audit_external(
        "BACKTEST_RUN",
        session.username,
        f"{symbol} {timeframe} {strategy} run={result['run_id']}",
    )
    return result


@app.post("/api/v1/backtest/scan", tags=["backtest"], status_code=201)
def backtest_scan(
    payload: ParameterScanRequest,
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="M15"),
    initial_equity: float = Query(default=100_000.0, gt=0),
    limit: int = Query(default=20000, ge=50, le=50000),
    session: Session = Depends(require_risk),
):
    try:
        frame = data_platform.load_frame(symbol, timeframe).tail(limit)
        result = parameter_scan_platform.scan_parameters(
            frame,
            payload.strategy,
            payload.grid or None,
            initial_equity,
            payload.top_n,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE.audit_external(
        "PARAMETER_SCAN",
        session.username,
        f"{symbol} {timeframe} {payload.strategy} combos={result['combinations']} "
        f"elapsed={result['elapsed_seconds']}s",
    )
    return result


@app.get("/api/v1/research/cointegration", tags=["features"])
def research_cointegration(
    symbol_a: str = Query(default="EURUSD"),
    symbol_b: str = Query(default="GBPUSD"),
    timeframe: str = Query(default="M15"),
    window: int = Query(default=60, ge=20, le=500),
):
    try:
        primary = data_platform.load_frame(symbol_a, timeframe)
        hedge = data_platform.load_frame(symbol_b, timeframe)
        return cointegration_platform.cointegration_report(primary, hedge, window)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/v1/research/meta-label", tags=["features"], status_code=201)
def research_meta_label(
    payload: MetaLabelRequest,
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="M15"),
    limit: int = Query(default=5000, ge=200, le=50000),
    session: Session = Depends(require_risk),
):
    try:
        frame = data_platform.load_frame(symbol, timeframe).tail(limit)
        result = meta_label_platform.run_meta_label(
            frame,
            payload.strategy,
            payload.horizon,
            payload.folds,
            payload.threshold,
            payload.embargo,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE.audit_external(
        "META_LABEL_RUN",
        session.username,
        f"{symbol} {timeframe} {payload.strategy} samples={result['samples']} "
        f"ok={result['ok']} backend={result['backend']}",
    )
    return result


@app.post("/api/v1/backtest/pair", tags=["backtest"], status_code=201)
def backtest_pair(
    symbol_a: str = Query(default="EURUSD"),
    symbol_b: str = Query(default="GBPUSD"),
    timeframe: str = Query(default="M15"),
    window: int = Query(default=60, ge=20, le=500),
    entry_z: float = Query(default=2.0, gt=0, le=5),
    exit_z: float = Query(default=0.5, ge=0, le=3),
    stop_z: float = Query(default=3.5, gt=0, le=8),
    qty: float = Query(default=0.1, gt=0, le=20),
    limit: int = Query(default=20000, ge=50, le=50000),
    session: Session = Depends(require_risk),
):
    try:
        primary = data_platform.load_frame(symbol_a, timeframe).tail(limit)
        hedge = data_platform.load_frame(symbol_b, timeframe).tail(limit)
        result = cointegration_platform.pair_backtest(
            primary, hedge, window, entry_z, exit_z, stop_z, qty
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    detail = f"{symbol_a}/{symbol_b} {timeframe} ok={result['ok']} trades={result['trades']}"
    if result.get("metrics"):
        detail += f" return={result['metrics']['total_return_pct']}"
    STATE.audit_external("PAIR_BACKTEST", session.username, detail)
    return result


@app.get("/api/v1/backtest/runs", tags=["backtest"])
def backtest_runs():
    return backtest_store.list_runs()


@app.get("/api/v1/backtest/runs/{run_id}", tags=["backtest"])
def backtest_run_detail(run_id: str):
    item = backtest_store.load_run(run_id)
    if not item:
        raise HTTPException(status_code=404, detail="回测结果不存在")
    return item


@app.get("/api/v1/validation/monte-carlo/{run_id}", tags=["validation"])
def validation_monte_carlo(
    run_id: str,
    simulations: int = Query(default=1000, ge=100, le=10000),
    seed: int = Query(default=42),
):
    item = backtest_store.load_run(run_id)
    if not item:
        raise HTTPException(status_code=404, detail="回测结果不存在")
    return monte_carlo_platform.monte_carlo_report(
        item.get("equity_curve", []),
        item.get("trades", []),
        float(item.get("metrics", {}).get("initial_equity", 100_000)),
        simulations,
        seed,
    )


@app.get("/api/v1/validation/scorecard/{run_id}", tags=["validation"])
def validation_scorecard(
    run_id: str,
    simulations: int = Query(default=500, ge=100, le=5000),
    seed: int = Query(default=42),
):
    try:
        return scorecard_platform.scorecard_from_run(run_id, simulations, seed)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/v1/validation/frozen", tags=["validation"])
def validation_frozen():
    return validation_platform.frozen_manifest()


@app.post("/api/v1/validation/split", tags=["validation"])
def validation_split(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="H1"),
    oos_months: int = Query(default=6, ge=1, le=24),
    is_months: int = Query(default=24, ge=6, le=60),
):
    try:
        frame = data_platform.load_frame(symbol, timeframe)
        result = validation_platform.split_is_oos(frame, is_months, oos_months)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    result.pop("train", None)
    result.pop("test", None)
    return result


@app.post("/api/v1/validation/freeze", tags=["validation"], status_code=201)
def validation_freeze(
    name: str = Query(min_length=1, max_length=80),
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="H1"),
    session: Session = Depends(require_risk),
):
    try:
        frame = data_platform.load_frame(symbol, timeframe)
        entry = validation_platform.freeze_frame(
            frame, name, int(data_platform.manifest().get("version", 0))
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    STATE.audit_external("DATASET_FROZEN", session.username, f"{name} rows={entry['rows']}")
    return entry


@app.post("/api/v1/validation/oos-access", tags=["validation"], status_code=201)
def validation_oos_access(
    name: str = Query(min_length=1),
    reason: str = Query(default="formal evaluation"),
    session: Session = Depends(require_risk),
):
    try:
        entry = validation_platform.log_oos_access(name, session.username, reason)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    STATE.audit_external("OOS_ACCESS", session.username, f"{name} · {reason}")
    return entry


@app.get("/api/v1/validation/oos-access", tags=["validation"])
def validation_oos_log():
    return {"items": validation_platform.oos_access_log()}


@app.get("/api/v1/validation/cv", tags=["validation"])
def validation_cv(
    n_samples: int = Query(default=500, ge=20, le=100000),
    n_splits: int = Query(default=5, ge=2, le=20),
    purge: int = Query(default=2, ge=0, le=100),
    embargo: int = Query(default=2, ge=0, le=100),
):
    return validation_platform.cv_leakage_compare(n_samples, n_splits, purge, embargo)


@app.get("/api/v1/validation/sensitivity", tags=["validation"])
def validation_sensitivity(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="H1"),
    fast: int = Query(default=20, ge=2, le=200),
    slow: int = Query(default=50, ge=3, le=500),
):
    try:
        frame = data_platform.load_frame(symbol, timeframe)
        return validation_platform.parameter_sensitivity(frame, fast, slow)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/v1/validation/cost-stress", tags=["validation"])
def validation_cost_stress(
    symbol: str = Query(default="XAUUSD"),
    timeframe: str = Query(default="H1"),
    fast: int = Query(default=20, ge=2, le=200),
    slow: int = Query(default=50, ge=3, le=500),
):
    try:
        from .strategy import EmaCrossStrategy

        frame = data_platform.load_frame(symbol, timeframe)
        return validation_platform.cost_stress_test(
            frame, EmaCrossStrategy(fast=fast, slow=slow, qty=0.1)
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/v1/data/costs/rebuild", tags=["data"], status_code=201)
def data_costs_rebuild(session: Session = Depends(require_risk)):
    entry = data_platform.write_cost_table()
    STATE.audit_external(
        "COSTS_INGESTED",
        session.username,
        f"costs rows={entry['rows']}",
    )
    return {"costs": entry}


@app.get("/api/v1/alerts/dispatch", tags=["console"])
def alert_dispatch():
    """Alert routes, channel status, delivery receipts and escalation policy."""
    return STATE.alert_dispatch_summary()


@app.post("/api/v1/alerts/test", tags=["console"], status_code=201)
def alert_test(
    level: str = Query(default="P1"),
    detail: str | None = Query(default=None),
    _: Session = Depends(require_risk),
):
    try:
        return STATE.create_test_alert(level, detail or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/v1/runbooks", tags=["console"])
def runbooks():
    """Runbook list, P0/P1 coverage and recent drills."""
    return STATE.runbook_overview()


@app.get("/api/v1/runbooks/coverage", tags=["console"])
def runbooks_coverage():
    return STATE.runbook_coverage()


@app.post("/api/v1/runbooks/{runbook_id}/drill", tags=["console"], status_code=201)
def runbook_drill(
    runbook_id: str,
    notes: str | None = Query(default=None),
    session: Session = Depends(require_risk),
):
    try:
        return STATE.runbook_drill(runbook_id, notes or "", session.username)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/v1/alerts/reviews", tags=["console"])
def alert_reviews():
    """Postmortem review coverage, MTTA and runbook SLA compliance."""
    return alert_review_platform.summary(STATE.alerts)


@app.post("/api/v1/alerts/{alert_id}/review", tags=["console"], status_code=201)
def alert_review(
    alert_id: str,
    payload: AlertReviewRequest,
    session: Session = Depends(require_risk),
):
    try:
        bundle = STATE.alert_runbook(alert_id)
        review = alert_review_platform.review_alert(
            bundle["alert"],
            bundle["runbook"],
            session.username,
            payload.disposition,
            payload.actions,
            payload.notes,
            payload.resolved_at,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    STATE.audit_external(
        "ALERT_REVIEW",
        session.username,
        f"{alert_id} {review['runbook_id']} within_sla={review['within_sla']}",
    )
    return {
        "review": review,
        "summary": alert_review_platform.summary(STATE.alerts),
    }


@app.get("/api/v1/alerts/{alert_id}/runbook", tags=["console"])
def alert_runbook(alert_id: str):
    try:
        return STATE.alert_runbook(alert_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/v1/deployment/freeze", tags=["deployment"])
def deployment_freeze_status():
    """Simulation freeze manifest preview: version, commit, config hashes, checks."""
    return STATE.deployment_freeze_status()


@app.post("/api/v1/deployment/freeze", tags=["deployment"], status_code=201)
def deployment_freeze(session: Session = Depends(require_risk)):
    try:
        return STATE.freeze_deployment(session.username)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/v1/recovery", tags=["console"])
def recovery_status():
    """Persisted snapshot, restore checks and 5-minute target."""
    return STATE.last_recovery or STATE.recovery_check("startup")


@app.post("/api/v1/recovery/check", tags=["console"])
def recovery_check(_: Session = Depends(require_risk)):
    return STATE.recovery_check("manual")


@app.get("/api/v1/drills", tags=["console"])
def disaster_drills():
    return STATE.disaster_overview()


@app.post("/api/v1/drills/{scenario}", tags=["console"], status_code=201)
def run_disaster_drill(
    scenario: str,
    notes: str | None = Query(default=None),
    session: Session = Depends(require_risk),
):
    try:
        return STATE.run_disaster_drill(scenario, session.username, notes or "")
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/v1/alerts/{alert_id}/ack", tags=["console"])
def acknowledge_alert(alert_id: str, _: Session = Depends(get_session)):
    try:
        return STATE.acknowledge_alert(alert_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/v1/demo/reset", tags=["system"])
def reset_demo(_: Session = Depends(require_risk)):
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
