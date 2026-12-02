"""Dashboard statistics (spec §14.6): cards, charts, device status, alerts, recent activity.

All day buckets use WIB (UTC+7). `now` is naive UTC, matching how timestamps are stored.
"""

from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Card, Device, Member, ShortfallRecord, Transaction, VendingSlot
from app.services.settings import get_setting

ALLOWED_DAYS: tuple[int, ...] = (7, 30)
WIB = timedelta(hours=7)
ONLINE_WINDOW = timedelta(seconds=30)
ACTIVITY_LIMIT = 15

TXN_TYPE_LABELS = {
    "PAYMENT": "Payment",
    "TOPUP": "Top-up",
    "REFUND": "Refund",
    "ADJUSTMENT": "Adjustment",
}
AUDIT_LABELS = {
    "MEMBER_CREATED": "Member registration",
    "MEMBER_UPDATED": "Member data change",
    "MEMBER_STATUS_CHANGED": "Member status",
    "CARD_STATUS_CHANGED": "Card status",
    "BALANCE_ADJUSTED": "Adjustment",
}


def normalize_days(value: int | None) -> int:
    """Return a supported window length; anything else falls back to 7 days."""
    return value if value in ALLOWED_DAYS else ALLOWED_DAYS[0]


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(UTC).replace(tzinfo=None)
    return value


def wib_day(value: datetime) -> date:
    return (_naive_utc(value) + WIB).date()


def wib_today(now: datetime) -> date:
    return wib_day(now)


def wib_day_start_utc(day: date) -> datetime:
    """Naive UTC instant at which the given WIB calendar day starts."""
    return datetime.combine(day, time.min) - WIB


def is_online(device: Device, now: datetime) -> bool:
    if not device.ws_connected or device.last_seen_at is None:
        return False
    return _naive_utc(device.last_seen_at) >= now - ONLINE_WINDOW


def most_used_vending(
    session: Session, now: datetime, days: int | None, limit: int = 10
) -> list[dict]:
    """Vending machines ranked by successful purchases (PAYMENT, COMPLETED) in the window."""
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


def card_summary(session: Session, now: datetime) -> dict[str, Any]:
    """Six summary cards (spec §14.6) with their note values."""
    today_start = wib_day_start_utc(wib_today(now))
    tomorrow_start = today_start + timedelta(days=1)
    devices = session.scalars(select(Device)).all()
    cashiers = [d for d in devices if d.type == "cashier" and d.status == "ACTIVE"]
    vendings = [d for d in devices if d.type == "vending" and d.status == "ACTIVE"]
    members_total = session.scalar(select(func.count(Member.id))) or 0
    members_active = (
        session.scalar(select(func.count(Member.id)).where(Member.status == "ACTIVE")) or 0
    )
    balance = session.scalar(select(func.coalesce(func.sum(Member.balance), 0))) or 0
    tx_today = session.execute(
        select(func.count(Transaction.id), func.coalesce(func.sum(Transaction.amount), 0)).where(
            Transaction.type == "PAYMENT",
            Transaction.status == "COMPLETED",
            Transaction.occurred_at >= today_start,
            Transaction.occurred_at < tomorrow_start,
        )
    ).one()
    topup_today = session.execute(
        select(func.count(Transaction.id), func.coalesce(func.sum(Transaction.amount), 0)).where(
            Transaction.type == "TOPUP",
            Transaction.status == "COMPLETED",
            Transaction.occurred_at >= today_start,
            Transaction.occurred_at < tomorrow_start,
        )
    ).one()
    return {
        "total_members": members_total,
        "members_active": members_active,
        "total_balance": int(balance),
        "total_cashier": len(cashiers),
        "cashier_online": sum(1 for d in cashiers if is_online(d, now)),
        "total_vending": len(vendings),
        "vending_online": sum(1 for d in vendings if is_online(d, now)),
        "tx_today_count": int(tx_today[0]),
        "tx_today_amount": int(tx_today[1]),
        "topup_today_amount": int(topup_today[1]),
        "topup_today_count": int(topup_today[0]),
    }


def chart_data(session: Session, now: datetime, days: int | None) -> dict[str, Any]:
    """Daily series and per-device counts for the four dashboard charts (spec §14.6)."""
    window = normalize_days(days)
    labels = [wib_today(now) - timedelta(days=offset) for offset in range(window - 1, -1, -1)]
    start = wib_day_start_utc(labels[0])
    end = wib_day_start_utc(labels[-1] + timedelta(days=1))
    rows = session.execute(
        select(Transaction.occurred_at, Transaction.type, Transaction.amount, Device.name)
        .outerjoin(Device, Device.id == Transaction.device_id)
        .where(
            Transaction.status == "COMPLETED",
            Transaction.type.in_(("PAYMENT", "TOPUP")),
            Transaction.occurred_at >= start,
            Transaction.occurred_at < end,
        )
    ).all()
    index = {day: position for position, day in enumerate(labels)}
    count = [0] * window
    payment_value = [0] * window
    topup_value = [0] * window
    per_device: dict[str, int] = {}
    for occurred_at, txn_type, amount, device_name in rows:
        position = index.get(wib_day(occurred_at))
        if position is None:
            continue
        if txn_type == "PAYMENT":
            count[position] += 1
            payment_value[position] += int(amount)
            label = device_name or "—"
            per_device[label] = per_device.get(label, 0) + 1
        else:
            topup_value[position] += int(amount)
    devices = [
        {"name": name, "count": value}
        for name, value in sorted(per_device.items(), key=lambda item: (-item[1], item[0]))
    ]
    return {
        "days": window,
        "labels": [day.isoformat() for day in labels],
        "transactions": count,
        "transaction_value": payment_value,
        "topup_value": topup_value,
        "devices": devices,
        "empty": not any(count) and not any(topup_value),
    }


def device_status(session: Session, now: datetime) -> list[dict[str, Any]]:
    """Device rows for the status panel: Online means WS connected and seen within 30 s."""
    devices = session.scalars(select(Device).order_by(Device.type, Device.name)).all()
    rows = []
    for device in devices:
        last = _naive_utc(device.last_seen_at) if device.last_seen_at else None
        rows.append(
            {
                "name": device.name,
                "device_id": device.device_id,
                "type": device.type,
                "revoked": device.status != "ACTIVE",
                "online": is_online(device, now),
                "last_seen": last,
                "offline_long": device.status == "ACTIVE"
                and (
                    last is None
                    or last
                    < now
                    - timedelta(seconds=int(get_setting(session, "device_offline_alert_s", 120)))
                ),
            }
        )
    return rows


def alerts(session: Session, now: datetime) -> list[dict[str, Any]]:
    """Alert rows; the caller hides any with count 0. Problem queue is not included yet."""
    open_shortfalls = (
        session.scalar(
            select(func.count(ShortfallRecord.id)).where(ShortfallRecord.status == "OPEN")
        )
        or 0
    )
    low_slots = session.scalar(select(func.count(VendingSlot.id)).where(VendingSlot.stock < 2)) or 0
    locked_cards = session.scalar(select(func.count(Card.id)).where(Card.status == "LOCKED")) or 0
    offline_devices = sum(1 for row in device_status(session, now) if row["offline_long"])
    candidates = [
        ("Shortfall terbuka", open_shortfalls, "/admin/reports"),
        ("Slot stok di bawah 2", low_slots, "/admin/vendings"),
        ("Perangkat offline lama", offline_devices, "/admin/cashiers"),
        ("Kartu terkunci", locked_cards, "/admin/members"),
    ]
    return [
        {"label": label, "count": count, "href": href}
        for label, count, href in candidates
        if count > 0
    ]


def recent_activity(session: Session, limit: int = ACTIVITY_LIMIT) -> list[dict[str, Any]]:
    """Combined newest-first rows from transactions and audit logs (spec §14.6)."""
    txn_rows = session.execute(
        select(Transaction, Member.member_code, Member.full_name, Device.name)
        .join(Member, Member.id == Transaction.member_id)
        .outerjoin(Device, Device.id == Transaction.device_id)
        .order_by(Transaction.occurred_at.desc(), Transaction.id.desc())
        .limit(limit)
    ).all()
    items: list[dict[str, Any]] = []
    for txn, member_code, full_name, device_name in txn_rows:
        items.append(
            {
                "at": _naive_utc(txn.occurred_at),
                "type": TXN_TYPE_LABELS.get(txn.type, txn.type),
                "member": f"{member_code} · {full_name}",
                "device": device_name or "—",
                "amount": int(txn.amount),
                "status": txn.status,
                "href": f"/admin/transactions/{txn.txn_uuid}",
            }
        )
    audit_rows = session.scalars(
        select(AuditLog).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)
    ).all()
    for row in audit_rows:
        items.append(
            {
                "at": _naive_utc(row.created_at),
                "type": AUDIT_LABELS.get(row.action, row.action),
                "member": f"{row.entity} #{row.entity_id}" if row.entity_id else "—",
                "device": "—",
                "amount": None,
                "status": "—",
                "href": "/admin/settings/audit",
            }
        )
    items.sort(key=lambda item: item["at"], reverse=True)
    return items[:limit]
