"""Pydantic request models for the console API."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Side = Literal["buy", "sell"]
OrderType = Literal["market", "limit"]


class OrderPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    symbol: str = Field(min_length=3, max_length=12)
    side: Side
    qty: float = Field(gt=0, le=20)
    type: OrderType = "market"
    price: Optional[float] = Field(default=None, gt=0)
    sl: Optional[float] = Field(default=None, gt=0)
    tp: Optional[float] = Field(default=None, gt=0)
    deviation: float = Field(default=0.30, ge=0, le=5)


class OrderCreateRequest(OrderPreviewRequest):
    client_order_id: Optional[str] = Field(default=None, max_length=80)
    reason: Optional[str] = Field(default=None, max_length=200)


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
    qty: Optional[float] = Field(default=None, gt=0, le=20)


class OrderModifyRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    price: Optional[float] = Field(default=None, gt=0)
    sl: Optional[float] = Field(default=None, gt=0)
    tp: Optional[float] = Field(default=None, gt=0)
    qty: Optional[float] = Field(default=None, gt=0, le=20)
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
