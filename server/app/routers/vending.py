"""Vending catalog, payment, and dispense-result endpoints (spec §12)."""

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.db import get_session
from app.schemas.vending import (
    DispenseResultRequest,
    DispenseResultResponse,
    VendingPaymentRequest,
    VendingPaymentResponse,
)
from app.security.device_auth import DeviceAuthInfo, require_device
from app.services.vending import VendingService, build_catalog

router = APIRouter(prefix="/api/v1/vending", tags=["vending"])


@router.get("/catalog")
def get_catalog(
    response: Response,
    since: int | None = Query(default=None, ge=0),
    device_auth: DeviceAuthInfo = Depends(require_device),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
):
    """Return the slot catalog, or 304 when the caller already has `since`."""
    version, body = build_catalog(session, device_auth)
    if since is not None and since == version:
        return Response(status_code=304)
    response.headers["Cache-Control"] = "no-cache"
    return body


@router.post("/payments", response_model=VendingPaymentResponse)
def create_vending_payment(
    payload: VendingPaymentRequest,
    device_auth: DeviceAuthInfo = Depends(require_device),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> VendingPaymentResponse:
    """Debit the member for exactly one slot and leave the transaction PENDING_DISPENSE."""
    return VendingService(session).process_payment(session, device_auth, payload)


@router.post(
    "/payments/{txn_uuid}/dispense-result",
    response_model=DispenseResultResponse,
)
def post_dispense_result(
    txn_uuid: str,
    payload: DispenseResultRequest,
    device_auth: DeviceAuthInfo = Depends(require_device),  # noqa: B008
    session: Session = Depends(get_session),  # noqa: B008
) -> DispenseResultResponse:
    """Complete the purchase on `ok`, or record DISPENSE_FAILED with an automatic refund on `failed`."""
    return VendingService(session).dispense_result(session, device_auth, txn_uuid, payload.result)
