"""Pydantic request models for the console API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Side = Literal["buy", "sell"]
OrderType = Literal["market", "limit", "stop", "stop_limit"]


class OrderPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    symbol: str = Field(min_length=3, max_length=12)
    side: Side
    qty: float = Field(gt=0, le=20)
    type: OrderType = "market"
    price: float | None = Field(default=None, gt=0)
    trigger_price: float | None = Field(default=None, gt=0)
    limit_price: float | None = Field(default=None, gt=0)
    reference_price: float | None = Field(default=None, gt=0)
    sl: float | None = Field(default=None, gt=0)
    tp: float | None = Field(default=None, gt=0)
    deviation: float = Field(default=0.30, ge=0, le=5)


class OrderCreateRequest(OrderPreviewRequest):
    client_order_id: str | None = Field(default=None, max_length=80)
    reason: str | None = Field(default=None, max_length=200)


class StrategyActionRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    action: Literal["start", "pause", "stop", "flatten"]


class KillSwitchRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    confirm: str
    reason: str = Field(default="", max_length=300)


class ClosePositionRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    reason: str = Field(default="manual close", max_length=200)
    qty: float | None = Field(default=None, gt=0, le=20)


class PositionSizeRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    symbol: str = Field(min_length=3, max_length=12)
    entry: float = Field(gt=0)
    stop: float = Field(gt=0)
    risk_pct: float | None = Field(default=None, gt=0, le=5)
    equity: float | None = Field(default=None, gt=0)
    atr: float | None = Field(default=None, gt=0)


class OrderModifyRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    price: float | None = Field(default=None, gt=0)
    sl: float | None = Field(default=None, gt=0)
    tp: float | None = Field(default=None, gt=0)
    qty: float | None = Field(default=None, gt=0, le=20)
    reason: str = Field(default="modify order", max_length=200)


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    username: str = Field(min_length=2, max_length=40)
    password: str = Field(min_length=4, max_length=120)


class UnlockRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    code: str = Field(min_length=4, max_length=12)


class TotpRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    pre_token: str = Field(min_length=20, max_length=2000)
    code: str = Field(min_length=4, max_length=12)


class ApprovalCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    action: Literal["KILL_SWITCH"] = "KILL_SWITCH"
    confirm: str
    reason: str = Field(default="", max_length=300)


class ApprovalDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    confirm: str
    code: str = Field(min_length=4, max_length=12)
    reason: str = Field(default="", max_length=300)


class ApprovalRejectRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    reason: str = Field(default="", max_length=300)


class AlertReviewRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    disposition: str = Field(default="true_positive", max_length=40)
    actions: list[str] = Field(default_factory=list, max_length=20)
    notes: str = Field(default="", max_length=1000)
    resolved_at: str | None = Field(default=None, max_length=40)


class CostCalibrationApplyRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    confirm: str
    symbol: str = Field(default="XAUUSD", max_length=20)
    date: str | None = Field(default=None, max_length=20)
    reason: str = Field(default="", max_length=300)


class AcceptanceSignRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    confirm: str
    report_id: str = Field(min_length=5, max_length=60, pattern=r"^ACC-[A-Za-z0-9-]+$")
    decision: str = Field(default="APPROVED", max_length=20)
    comment: str = Field(default="", max_length=1000)


class MetaLabelRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    strategy: str = Field(default="s1_trend_breakout", max_length=60)
    horizon: int = Field(default=10, ge=1, le=200)
    folds: int = Field(default=5, ge=2, le=10)
    threshold: float = Field(default=0.55, gt=0, lt=1)
    embargo: int = Field(default=2, ge=0, le=50)


class ParameterScanRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    strategy: str = Field(default="s1_trend_breakout", max_length=60)
    grid: dict[str, list[float | int]] = Field(default_factory=dict)
    top_n: int = Field(default=10, ge=1, le=50)


class RiskRegisterCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    week: str = Field(min_length=7, max_length=8)
    title: str = Field(min_length=1, max_length=200)
    owner: str = Field(min_length=1, max_length=80)
    likelihood: int = Field(default=3, ge=1, le=5)
    impact: int = Field(default=3, ge=1, le=5)
    category: str = Field(default="operations", max_length=60)
    mitigation: str = Field(default="", max_length=2000)
    review_date: str | None = Field(default=None, max_length=20)
    status: str = Field(default="open", max_length=20)


class RiskRegisterStatusRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    status: str = Field(min_length=4, max_length=20)
    reason: str = Field(default="", max_length=1000)


class FlattenAllRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    confirm: str
    reason: str = Field(default="flatten all", max_length=300)
