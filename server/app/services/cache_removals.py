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


def _tombstones(
    session: Session,
    device_id: int,
    members: list[Member],
    since: int | None,
    upserted_uids: set[str],
) -> list[dict]:
    removed: list[dict] = []
    for member in members:
        entry_version = get_member_cache_entry_version(session, member.id, device_id)
        if since is not None and entry_version <= since:
            continue
        cards = session.scalars(
            select(Card).where(Card.member_id == member.id).order_by(Card.uid)
        ).all()
        for card in cards:
            if card.uid in upserted_uids:
                continue
            removed.append({"uid": card.uid, "entry_version": entry_version})
    return removed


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
    return _tombstones(session, device_id, list(members), since, upserted_uids)


def batch_removals(
    session: Session,
    device_id: int,
    member_ids: set[int],
    upserted_uids: set[str],
) -> list[dict]:
    """Tombstones for the members one sync batch touched (audit finding 3).

    A batch has no `since`, so every card of an affected member that is not upserted is listed.
    A card the device never held is a no-op to delete, so this stays safe.
    """
    if not member_ids:
        return []
    members = session.scalars(
        select(Member)
        .join(OfflineAllowance, OfflineAllowance.member_id == Member.id)
        .where(OfflineAllowance.device_id == device_id, Member.id.in_(member_ids))
        .order_by(Member.member_code)
    ).all()
    return _tombstones(session, device_id, list(members), None, upserted_uids)
