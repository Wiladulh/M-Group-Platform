"""Dashboard statistics (spec §14.6): most-used vending over a 7 or 30 day window."""

from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Device, Transaction

ALLOWED_DAYS: tuple[int, ...] = (7, 30)


def normalize_days(value: int | None) -> int:
    """Return a supported window length; anything else falls back to 7 days."""
    return value if value in ALLOWED_DAYS else ALLOWED_DAYS[0]


def most_used_vending(
    session: Session, now: datetime, days: int | None, limit: int = 10
) -> list[dict]:
    """Vending machines ranked by successful purchases (PAYMENT, COMPLETED) in the window.

    `now` is naive UTC, matching how `Transaction.occurred_at` is stored by the admin dashboard.
    """
    since = now - timedelta(days=normalize_days(days))
    count_col = func.count(Transaction.id)
    amount_col = func.coalesce(func.sum(Transaction.amount), 0)
    rows = session.execute(
        select(Device.device_id, Device.name, Device.location, count_col, amount_col)
        .join(Transaction, Transaction.device_id == Device.id)
        .where(
            Device.type == "vending",
            Transaction.type == "PAYMENT",
            Transaction.status == "COMPLETED",
            Transaction.occurred_at >= since,
        )
        .group_by(Device.id)
        .order_by(count_col.desc(), Device.name)
        .limit(limit)
    ).all()
    return [
        {
            "rank": index,
            "device_id": row[0],
            "name": row[1],
            "location": row[2] or "—",
            "transactions": int(row[3]),
            "amount": int(row[4]),
        }
        for index, row in enumerate(rows, start=1)
    ]
