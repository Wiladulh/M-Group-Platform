"""Read-only views for admin top-up and transaction pages (spec 14.8 and 14.9).

Rows are returned as display-ready dicts so templates stay free of formatting logic.
Database timestamps are naive UTC; WIB is used only for user-facing ranges and labels.
"""

from datetime import UTC, date, datetime, time, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import Card, Device, Member, TopUpRequest, Transaction

WIB = timezone(timedelta(hours=7))

TOPUP_SOURCE_LABELS = {"WEBUI": "WebUI", "CASHIER": "Cashier"}
TOPUP_STATUS_LABELS = {"COMPLETED": "Selesai", "REVERSED": "Dibatalkan"}
TXN_TYPE_LABELS = {
    "PAYMENT": "Pembayaran",
    "TOPUP": "Top-up",
    "REFUND": "Refund",
    "ADJUSTMENT": "Koreksi",
}
TXN_STATUS_LABELS = {
    "COMPLETED": "Selesai",
    "PENDING_DISPENSE": "Menunggu dispense",
    "DISPENSE_FAILED": "Gagal dispense",
    "REVERSED": "Dibatalkan",
    "REJECTED": "Ditolak",
}
TXN_SOURCE_LABELS = {"ONLINE": "Online", "OFFLINE_SYNC": "Sinkron offline", "ADMIN": "Admin"}
PERIODS = {
    "today": "Hari ini",
    "yesterday": "Kemarin",
    "7d": "7 hari",
    "30d": "30 hari",
    "custom": "Kustom",
}


def rp(value: int | None) -> str:
    """Format an integer Rupiah amount as 'Rp 15.000'."""
    return "Rp " + f"{int(value or 0):,}".replace(",", ".")


def fmt_wib(value: datetime | None) -> str:
    """Format a stored UTC datetime in WIB for display."""
    if value is None:
        return "-"
    aware = value if value.tzinfo else value.replace(tzinfo=UTC)
    return aware.astimezone(WIB).strftime("%d %b %Y %H:%M")


def parse_date(value: str | None) -> date | None:
    """Parse an ISO date from a query string, returning None when it is blank or invalid."""
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def naive_utc_range(
    period: str, date_from: date | None, date_to: date | None, today: date | None = None
):
    """Return the [start, end) range in naive UTC covering whole WIB days for a preset or custom period."""
    today = today or datetime.now(WIB).date()
    if period == "today":
        start, end = today, today
    elif period == "yesterday":
        start = end = today - timedelta(days=1)
    elif period == "7d":
        start, end = today - timedelta(days=6), today
    elif period == "custom" and date_from and date_to and date_from <= date_to:
        start, end = date_from, date_to
    else:
        start, end = today - timedelta(days=29), today
    start_utc = datetime.combine(start, time.min, tzinfo=WIB).astimezone(UTC).replace(tzinfo=None)
    end_utc = (
        datetime.combine(end + timedelta(days=1), time.min, tzinfo=WIB)
        .astimezone(UTC)
        .replace(tzinfo=None)
    )
    return start_utc, end_utc


def _member_search(q: str | None):
    if not q or not q.strip():
        return None
    like = f"%{q.strip()}%"
    return or_(
        Member.full_name.ilike(like), Member.member_code.ilike(like), Member.phone.ilike(like)
    )


def list_topups(
    session: Session,
    *,
    period: str = "30d",
    date_from: date | None = None,
    date_to: date | None = None,
    q: str | None = None,
    source: str | None = None,
    status: str | None = None,
    limit: int | None = 200,
) -> dict:
    """Top-up list rows plus summary: count and total of COMPLETED rows in the filter."""
    start, end = naive_utc_range(period, date_from, date_to)
    conditions = [TopUpRequest.created_at >= start, TopUpRequest.created_at < end]
    member_match = _member_search(q)
    if member_match is not None:
        conditions.append(member_match)
    if source in TOPUP_SOURCE_LABELS:
        conditions.append(TopUpRequest.source == source)
    if status in TOPUP_STATUS_LABELS:
        conditions.append(TopUpRequest.status == status)

    rows = session.execute(
        select(TopUpRequest, Member, Device)
        .join(Member, Member.id == TopUpRequest.member_id)
        .outerjoin(Device, Device.id == TopUpRequest.device_id)
        .where(*conditions)
        .order_by(TopUpRequest.id.desc())
        .limit(limit)
    ).all()
    count, total = session.execute(
        select(
            func.count(TopUpRequest.id),
            func.coalesce(func.sum(TopUpRequest.amount), 0),
        )
        .join(Member, Member.id == TopUpRequest.member_id)
        .where(*conditions, TopUpRequest.status == "COMPLETED")
    ).one()

    items = []
    for topup, member, device in rows:
        if topup.source == "CASHIER":
            source_label = f"Cashier {device.name}" if device else "Cashier"
            by = f"Operator {topup.processed_by_id}"
        else:
            source_label = "WebUI"
            by = "Admin"
        items.append(
            {
                "ref": f"TU-{topup.id:06d}",
                "id": topup.id,
                "when": fmt_wib(topup.created_at),
                "member_code": member.member_code,
                "member_name": member.full_name,
                "amount": rp(topup.amount),
                "amount_raw": topup.amount,
                "by": by,
                "source": source_label,
                "status": TOPUP_STATUS_LABELS.get(topup.status, topup.status),
                "status_code": topup.status,
            }
        )
    return {
        "items": items,
        "count": int(count or 0),
        "total": rp(total),
        "truncated": limit is not None and len(rows) >= limit,
    }


def list_transactions(
    session: Session,
    *,
    period: str = "30d",
    date_from: date | None = None,
    date_to: date | None = None,
    q: str | None = None,
    ref: str | None = None,
    type_: str | None = None,
    source: str | None = None,
    status: str | None = None,
    limit: int | None = 200,
) -> dict:
    """Ledger list rows plus summary of COMPLETED rows: count, total debit, total credit."""
    start, end = naive_utc_range(period, date_from, date_to)
    conditions = [Transaction.occurred_at >= start, Transaction.occurred_at < end]
    member_match = _member_search(q)
    if member_match is not None:
        conditions.append(member_match)
    if ref and ref.strip():
        value = ref.strip()
        if value.upper().startswith("T-") and value[2:].isdigit():
            conditions.append(Transaction.id == int(value[2:]))
        else:
            conditions.append(Transaction.txn_uuid == value)
    if type_ in TXN_TYPE_LABELS:
        conditions.append(Transaction.type == type_)
    if source in TXN_SOURCE_LABELS:
        conditions.append(Transaction.source == source)
    if status in TXN_STATUS_LABELS:
        conditions.append(Transaction.status == status)

    rows = session.execute(
        select(Transaction, Member, Device)
        .join(Member, Member.id == Transaction.member_id)
        .outerjoin(Device, Device.id == Transaction.device_id)
        .where(*conditions)
        .order_by(Transaction.id.desc())
        .limit(limit)
    ).all()
    totals = session.execute(
        select(
            func.count(Transaction.id),
            func.coalesce(
                func.sum(func.iif(Transaction.direction == "DEBIT", Transaction.amount, 0)),
                0,
            ),
            func.coalesce(
                func.sum(func.iif(Transaction.direction == "CREDIT", Transaction.amount, 0)),
                0,
            ),
        )
        .join(Member, Member.id == Transaction.member_id)
        .where(*conditions, Transaction.status == "COMPLETED")
    ).one()

    items = []
    for txn, member, device in rows:
        sign = "−" if txn.direction == "DEBIT" else "+"
        if txn.source == "ADMIN":
            device_label = "WebUI"
        else:
            device_label = f"{device.name} ({device.device_id})" if device else "-"
        items.append(
            {
                "ref": f"T-{txn.id:06d}",
                "id": txn.id,
                "when": fmt_wib(txn.occurred_at),
                "member_code": member.member_code,
                "member_name": member.full_name,
                "type": TXN_TYPE_LABELS.get(txn.type, txn.type),
                "device": device_label,
                "amount": f"{sign}{rp(txn.amount)}",
                "amount_raw": txn.amount,
                "direction": txn.direction,
                "member_uid": member.member_code,
                "status": TXN_STATUS_LABELS.get(txn.status, txn.status),
                "source": TXN_SOURCE_LABELS.get(txn.source, txn.source),
            }
        )
    count, debit, credit = totals
    return {
        "items": items,
        "count": int(count or 0),
        "debit": rp(debit),
        "credit": rp(credit),
        "truncated": limit is not None and len(rows) >= limit,
    }


def parse_topup_ref(value: str) -> int | None:
    """Accept 'TU-000123' or '123' and return the numeric id."""
    text = value.strip().upper()
    if text.startswith("TU-"):
        text = text[3:]
    return int(text) if text.isdigit() else None


def parse_txn_ref(value: str) -> int | None:
    """Accept 'T-000123' or '123' and return the numeric id."""
    text = value.strip().upper()
    if text.startswith("T-"):
        text = text[2:]
    return int(text) if text.isdigit() else None


def topup_detail(session: Session, topup: TopUpRequest) -> dict:
    """Display fields for one top-up, including its ledger row and reversal reference."""
    member = session.get(Member, topup.member_id)
    device = session.get(Device, topup.device_id) if topup.device_id else None
    txn = session.get(Transaction, topup.txn_id)
    reversal = session.get(Transaction, topup.reversal_txn_id) if topup.reversal_txn_id else None
    return {
        "ref": f"TU-{topup.id:06d}",
        "request_uuid": topup.request_uuid,
        "when": fmt_wib(topup.created_at),
        "member": member,
        "amount": rp(topup.amount),
        "amount_raw": topup.amount,
        "status": TOPUP_STATUS_LABELS.get(topup.status, topup.status),
        "status_code": topup.status,
        "source": TOPUP_SOURCE_LABELS.get(topup.source, topup.source),
        "device": f"{device.name} ({device.device_id})" if device else "-",
        "by": f"Operator {topup.processed_by_id}"
        if topup.processed_by_type == "OPERATOR"
        else "Admin",
        "note": topup.note or "-",
        "balance_before": rp(txn.balance_before) if txn else "-",
        "balance_after": rp(txn.balance_after) if txn else "-",
        "txn_uuid": txn.txn_uuid if txn else "-",
        "reverse_reason": topup.reverse_reason,
        "reversal_ref": f"T-{reversal.id:06d}" if reversal else None,
        "reversal_id": reversal.id if reversal else None,
    }


def transaction_detail(session: Session, txn: Transaction) -> dict:
    """Display fields for one ledger row, grouped as in spec 14.9."""
    member = session.get(Member, txn.member_id)
    card = session.get(Card, txn.card_id) if txn.card_id else None
    device = session.get(Device, txn.device_id) if txn.device_id else None
    ref = session.get(Transaction, txn.ref_txn_id) if txn.ref_txn_id else None
    sign = "−" if txn.direction == "DEBIT" else "+"
    return {
        "ref": f"T-{txn.id:06d}",
        "txn_uuid": txn.txn_uuid,
        "occurred": fmt_wib(txn.occurred_at),
        "received": fmt_wib(txn.created_at),
        "type": TXN_TYPE_LABELS.get(txn.type, txn.type),
        "status": TXN_STATUS_LABELS.get(txn.status, txn.status),
        "source": TXN_SOURCE_LABELS.get(txn.source, txn.source),
        "reject_reason": txn.reject_reason,
        "member": member,
        "card_masked": f"••••{card.uid[-4:]}" if card else None,
        "device_id": device.device_id if device else None,
        "device_name": device.name if device else None,
        "device_type": device.type if device else None,
        "operator": txn.performed_by_id if txn.performed_by_type == "OPERATOR" else None,
        "balance_before": rp(txn.balance_before),
        "amount": f"{sign}{rp(txn.amount)}",
        "balance_after": rp(txn.balance_after),
        "reference": f"T-{ref.id:06d}" if ref else None,
        "reference_id": ref.id if ref else None,
        "note": txn.note,
    }
