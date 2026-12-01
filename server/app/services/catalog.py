"""Catalog version bump: every product or slot change increments catalog_meta and queues catalog.changed."""

from sqlalchemy.orm import Session

from app.models import CatalogMeta
from app.services.events import CatalogChangedEvent


def bump_catalog_version(session: Session) -> int:
    """Increment the singleton version and queue a WebSocket push for after commit."""
    meta = session.get(CatalogMeta, 1)
    if meta is None:
        meta = CatalogMeta(id=1, version=0)
        session.add(meta)
    meta.version += 1
    session.flush()
    session.info.setdefault("mgt_pending_events", []).append(
        CatalogChangedEvent(version=meta.version)
    )
    return meta.version
