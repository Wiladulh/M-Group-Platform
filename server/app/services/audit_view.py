"""Read-only audit log query with filters, pagination, and masking of sensitive values (spec §14.13)."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog

PAGE_SIZE = 50
SENSITIVE_MARKERS = ("pin", "password", "key", "hash", "nik", "token", "secret")
MASK = "••••"


def mask(value):
    """Mask values whose key names look sensitive. Applies recursively to nested dicts."""
    if isinstance(value, dict):
        return {
            k: (
                MASK
                if any(marker in k.lower() for marker in SENSITIVE_MARKERS)
                and not isinstance(v, dict)
                else mask(v)
            )
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [mask(v) for v in value]
    return value


def _load(raw: str | None):
    if not raw:
        return None
    try:
        return mask(json.loads(raw))
    except json.JSONDecodeError:
        return "(tidak dapat dibaca)"


@dataclass(frozen=True)
class Filters:
    actor: str | None = None
    action: str | None = None
    entity: str | None = None
    date_from: str | None = None  # YYYY-MM-DD, WIB
    date_to: str | None = None


def _wib_day_start_utc(day: str) -> datetime:
    local = datetime.strptime(day, "%Y-%m-%d")
    return (local - timedelta(hours=7)).replace(tzinfo=UTC)


def query(session: Session, filters: Filters, page: int = 1) -> dict:
    conditions = []
    if filters.actor:
        conditions.append(AuditLog.actor_id.like(f"%{filters.actor}%"))
    if filters.action:
        conditions.append(AuditLog.action == filters.action)
    if filters.entity:
        conditions.append(AuditLog.entity == filters.entity)
    if filters.date_from:
        conditions.append(AuditLog.created_at >= _wib_day_start_utc(filters.date_from))
    if filters.date_to:
        conditions.append(
            AuditLog.created_at < _wib_day_start_utc(filters.date_to) + timedelta(days=1)
        )
    total = session.scalar(select(func.count(AuditLog.id)).where(*conditions)) or 0
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(page, 1), pages)
    rows = session.scalars(
        select(AuditLog)
        .where(*conditions)
        .order_by(AuditLog.id.desc())
        .offset((page - 1) * PAGE_SIZE)
        .limit(PAGE_SIZE)
    ).all()
    items = [
        {
            "id": row.id,
            "at": (row.created_at + timedelta(hours=7)).strftime("%Y-%m-%d %H:%M:%S")
            if row.created_at
            else "-",
            "actor": f"{row.actor_type}:{row.actor_id or '-'}",
            "action": row.action,
            "entity": row.entity,
            "entity_id": row.entity_id or "-",
            "ip": row.ip or "-",
            "before": _load(row.before_json),
            "after": _load(row.after_json),
        }
        for row in rows
    ]
    return {"items": items, "total": total, "page": page, "pages": pages}
