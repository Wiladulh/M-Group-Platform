"""Admin balance adjustment (spec 14.7 C): add or subtract with a mandatory reason."""

from uuid import uuid4

from sqlalchemy.orm import Session

from app.errors import DomainError
from app.models import Member, Transaction
from app.services.audit import log_admin_action
from app.services.cache_version import bump_member_cache_version
from app.services.ledger import InsufficientBalance, InvalidAmount, LedgerError, LedgerService

DIRECTIONS = ("add", "subtract")


def adjust_member_balance(
    session: Session,
    member: Member,
    direction: str,
    amount: int,
    reason: str,
    admin_id: int,
) -> Transaction:
    """Apply an ADMIN ADJUSTMENT to the ledger; subtraction never drops the balance below zero.

    Must run inside the caller's transaction. Allowances are refreshed by the ledger helpers
    and the member cache version is bumped so online units receive the change.
    """
    if direction not in DIRECTIONS:
        raise DomainError(code="VALIDATION_ERROR", message="Arah koreksi tidak valid")
    if len(reason.strip()) < 3:
        raise DomainError(code="VALIDATION_ERROR", message="Alasan koreksi wajib diisi")

    before = member.balance
    ledger = LedgerService(session)
    kwargs = {
        "member_id": member.id,
        "amount": amount,
        "txn_uuid": str(uuid4()),
        "card_id": None,
        "device_id": None,
        "type": "ADJUSTMENT",
        "source": "ADMIN",
        "note": reason.strip(),
        "performed_by_type": "ADMIN",
        "performed_by_id": str(admin_id),
    }
    try:
        if direction == "subtract":
            row = ledger._debit_internal(**kwargs)
        else:
            row = ledger._credit_internal(**kwargs)
    except InsufficientBalance as exc:
        raise DomainError(
            code="INSUFFICIENT_BALANCE",
            message="Saldo tidak cukup untuk pengurangan ini",
        ) from exc
    except InvalidAmount as exc:
        raise DomainError(code="VALIDATION_ERROR", message="Nominal harus lebih dari nol") from exc
    except LedgerError as exc:
        raise DomainError(code="VALIDATION_ERROR", message=str(exc)) from exc

    bump_member_cache_version(session, member.id)
    log_admin_action(
        session,
        str(admin_id),
        "BALANCE_ADJUSTED",
        "member",
        str(member.id),
        before={"balance": before},
        after={
            "balance": row.balance_after,
            "direction": direction,
            "amount": amount,
            "reason": reason.strip(),
        },
    )
    return row
