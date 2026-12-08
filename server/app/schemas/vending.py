"""Vending catalog, payment, and dispense-result API schemas."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.payment import Pin, Uid


class VendingPaymentRequest(BaseModel):
    """One purchase of exactly one slot. The price is resolved on the server, never trusted from the device."""

    model_config = ConfigDict(extra="forbid")
    txn_uuid: str = Field(min_length=1, max_length=36)
    uid: Uid
    slot_no: int = Field(ge=1, le=16)
    ts: int
    pin: Pin


class VendingPaymentResponse(BaseModel):
    txn_uuid: str
    status: str
    slot_no: int
    product_id: int
    product_name: str
    amount: int
    member_code: str
    balance_after: int
    occurred_at_utc: str


class DispenseResultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    result: Literal["ok", "failed"]


class DispenseResultResponse(BaseModel):
    txn_uuid: str
    status: str
    slot_no: int
    stock_after: int | None = None
