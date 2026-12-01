"""Admin card status changes: deactivate, activate, and unlock (spec 14.7 B)."""

from sqlalchemy.orm import Session

from app.errors import DomainError
from app.models import Card, Member
from app.services.audit import log_admin_action
from app.services.cache_version import bump_member_cache_version
from app.services.events import CacheInvalidateEvent

DEACTIVATE_REASONS = ("lost", "damaged", "other")


def mask_uid(uid: str) -> str:
    """Show only the last four characters of a card UID."""
    return f"••••{uid[-4:]}"


def set_card_status(
    session: Session,
    card: Card,
    status: str,
    reason: str | None = None,
    actor: str = "admin",
) -> Card:
    """Deactivate, activate, or unlock a card; the member cache is bumped for the device."""
    if status == "INACTIVE":
        if card.status not in ("ACTIVE", "LOCKED"):
            raise DomainError(
                code="VALIDATION_ERROR",
                message="Hanya kartu aktif atau terkunci yang dapat dinonaktifkan",
            )
        if reason not in DEACTIVATE_REASONS:
            raise DomainError(
                code="VALIDATION_ERROR",
                message="Alasan wajib: hilang, rusak, atau lainnya",
            )
        card.deactivated_reason = reason
    elif status == "ACTIVE":
        if card.status not in ("INACTIVE", "LOCKED"):
            raise DomainError(
                code="VALIDATION_ERROR",
                message="Kartu ini tidak dapat diaktifkan",
            )
        card.deactivated_reason = None
        card.pin_fail_count = 0
    else:
        raise DomainError(code="VALIDATION_ERROR", message="Status kartu tidak valid")

    previous = card.status
    card.status = status
    session.flush()
    bump_member_cache_version(session, card.member_id)
    if status == "INACTIVE":
        session.info.setdefault("mgt_pending_events", []).append(
            CacheInvalidateEvent(uid_list=[card.uid], all=False)
        )
    log_admin_action(
        session,
        actor,
        "CARD_STATUS_CHANGED",
        "card",
        str(card.id),
        before={"status": previous, "uid": mask_uid(card.uid)},
        after={"status": status, "reason": reason},
    )
    return card


def active_card_for(session: Session, member: Member) -> Card | None:
    """Return the member's ACTIVE or LOCKED card, if any."""
    from sqlalchemy import select

    return session.scalar(
        select(Card).where(Card.member_id == member.id, Card.status.in_(("ACTIVE", "LOCKED")))
    )
