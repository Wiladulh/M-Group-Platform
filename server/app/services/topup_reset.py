"""Admin reset of a locked cashier top-up UUID (N-01 stage 2, server part 1).

The reset is only allowed when the UUID is not in the ledger. It writes a
tombstone (topup_resets) in the caller's transaction. Because the database
uses BEGIN IMMEDIATE, the check and the insert cannot interleave with a
top-up POST for the same UUID: a late POST is rejected by the tombstone.
"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import DomainError
from app.models import Device, TopUpRequest, TopupReset, Transaction
from app.services.audit import log_admin_action


def request_topup_reset(
    session: Session, device: Device, txn_uuid: str, *, actor: str, ip: str | None
) -> TopupReset:
    """Create or return the tombstone for txn_uuid. Caller commits."""
    uuid = (txn_uuid or "").strip()
    if not 1 <= len(uuid) <= 36:
        raise DomainError(
            code="VALIDATION_ERROR",
            status_code=400,
            details={"detail": "txn_uuid tidak valid"},
        )

    in_ledger = (
        session.scalar(select(Transaction.id).where(Transaction.txn_uuid == uuid)) is not None
        or session.scalar(select(TopUpRequest.id).where(TopUpRequest.request_uuid == uuid))
        is not None
    )
    if in_ledger:
        raise DomainError(
            code="VALIDATION_ERROR",
            status_code=409,
            details={"detail": "Transaksi sudah tercatat, tidak boleh direset"},
        )

    existing = session.scalar(select(TopupReset).where(TopupReset.txn_uuid == uuid))
    if existing is not None:
        if existing.device_id != device.id:
            raise DomainError(
                code="VALIDATION_ERROR",
                status_code=409,
                details={"detail": "UUID ini sudah direset untuk perangkat lain"},
            )
        return existing

    row = TopupReset(
        txn_uuid=uuid,
        device_id=device.id,
        status="PENDING_DELIVERY",
        created_by=actor,
    )
    session.add(row)
    session.flush()
    log_admin_action(
        session,
        actor,
        "TOPUP_RESET_REQUESTED",
        "device",
        device.device_id,
        after={"txn_uuid": uuid},
        ip=ip,
    )
    return row


# WebSocket message id prefix. The device echoes the envelope id in its ack,
# so the server can map an ack back to the tombstone it confirms.
TOPUP_RESET_ID_PREFIX = "topup-reset:"


def pending_for_device(session: Session, device_pk: int) -> list[TopupReset]:
    """Tombstones not yet acknowledged by the device, oldest first."""
    return list(
        session.scalars(
            select(TopupReset)
            .where(
                TopupReset.device_id == device_pk,
                TopupReset.status == "PENDING_DELIVERY",
            )
            .order_by(TopupReset.id.asc())
        ).all()
    )


def mark_acked(session: Session, device_pk: int, txn_uuid: str, now: datetime) -> bool:
    """Set ACKED for a pending tombstone of this device. Returns True if changed."""
    row = session.scalar(
        select(TopupReset).where(
            TopupReset.txn_uuid == txn_uuid,
            TopupReset.device_id == device_pk,
            TopupReset.status == "PENDING_DELIVERY",
        )
    )
    if row is None:
        return False
    row.status = "ACKED"
    row.acked_at = now
    return True
