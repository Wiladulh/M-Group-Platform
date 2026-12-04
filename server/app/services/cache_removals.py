"""Tombstones for member-cache delta responses (audit finding 3).

A member's entry_version is stamped on every device that holds an allowance row for
that member (see bump_member_cache_version). A member that left the top-100 cache,
was suspended, or changed cards therefore has entry_version > since. Every card of
such a member that is not sent as an upsert must be deleted on the device.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Card, Member, OfflineAllowance
from app.services.cache_version import get_member_cache_entry_version


def cache_removals(
    session: Session,
    device_id: int,
    since: int,
    upserted_uids: set[str],
) -> list[dict]:
    """Return {uid, entry_version} for cards the device must delete after `since`."""
    members = session.scalars(
        select(Member)
        .join(OfflineAllowance, OfflineAllowance.member_id == Member.id)
        .where(OfflineAllowance.device_id == device_id)
        .order_by(Member.member_code)
    ).all()
    removed: list[dict] = []
    for member in members:
        entry_version = get_member_cache_entry_version(session, member.id, device_id)
        if entry_version <= since:
            continue
        cards = session.scalars(
            select(Card).where(Card.member_id == member.id).order_by(Card.uid)
        ).all()
        for card in cards:
            if card.uid in upserted_uids:
                continue
            removed.append({"uid": card.uid, "entry_version": entry_version})
    return removed
