"""Stock reservations for vending payments awaiting dispense (audit finding 6).

A payment reserves one unit (vending_slots.reserved_stock) with a conditional UPDATE, so two
payments cannot both take the last unit. A successful dispense consumes the unit
(stock - 1, reserved - 1). A failed or stale dispense releases it (reserved - 1).
transactions.vending_reserved makes the release or consume happen exactly once, even when the
device or the pending-dispense monitor reports the same outcome again.
"""

import json

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import Transaction, VendingSlot


def reserve_unit(session: Session, slot_id: int) -> bool:
    """Reserve one unit if one is still available. Returns False when the slot is sold out."""
    result = session.execute(
        update(VendingSlot)
        .where(VendingSlot.id == slot_id, VendingSlot.stock - VendingSlot.reserved_stock > 0)
        .values(reserved_stock=VendingSlot.reserved_stock + 1)
    )
    return result.rowcount == 1


def _claim_reservation(session: Session, txn: Transaction) -> bool:
    """Clear the transaction's reservation flag. True only for the call that clears it."""
    result = session.execute(
        update(Transaction)
        .where(Transaction.id == txn.id, Transaction.vending_reserved.is_(True))
        .values(vending_reserved=False)
    )
    claimed = result.rowcount == 1
    if claimed:
        txn.vending_reserved = False
    return claimed


def slot_id_for_transaction(session: Session, txn: Transaction) -> int | None:
    """Return the vending slot a payment was made against, if the payment has one."""
    try:
        slot_no = json.loads(txn.items_json or "{}").get("slot_no")
    except (TypeError, ValueError):
        return None
    if slot_no is None:
        return None
    return session.scalar(
        select(VendingSlot.id).where(
            VendingSlot.device_id == txn.device_id, VendingSlot.slot_no == slot_no
        )
    )


def consume_unit(session: Session, txn: Transaction, slot_id: int) -> None:
    """Successful dispense: one unit leaves the machine. Stock never goes below zero."""
    reserved = _claim_reservation(session, txn)
    values: dict = {"stock": func.max(VendingSlot.stock - 1, 0)}
    if reserved:
        values["reserved_stock"] = VendingSlot.reserved_stock - 1
    session.execute(update(VendingSlot).where(VendingSlot.id == slot_id).values(**values))


def release_unit(session: Session, txn: Transaction) -> None:
    """Failed or stale dispense: give the reserved unit back. Runs at most once per payment."""
    if not txn.vending_reserved:
        return
    if not _claim_reservation(session, txn):
        return
    slot_id = slot_id_for_transaction(session, txn)
    if slot_id is not None:
        session.execute(
            update(VendingSlot)
            .where(VendingSlot.id == slot_id, VendingSlot.reserved_stock > 0)
            .values(reserved_stock=VendingSlot.reserved_stock - 1)
        )
