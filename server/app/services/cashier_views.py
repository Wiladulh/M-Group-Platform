"""Cashier detail views: top-up history and operator activity for one device (spec 14.7 A)."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Member, Operator, TopUpRequest
from app.services.admin_views import TOPUP_SOURCE_LABELS, TOPUP_STATUS_LABELS, fmt_wib, rp


def _operator_labels(session: Session) -> dict[str, str]:
    return {
        str(o.operator_no): f"{o.operator_no} · {o.nama}" for o in session.scalars(select(Operator))
    }


def topup_history(session: Session, device_id: int, limit: int = 50) -> list[dict]:
    """The most recent top-ups processed on this cashier, newest first."""
    operators = _operator_labels(session)
    rows = session.execute(
        select(TopUpRequest, Member.member_code, Member.full_name)
        .join(Member, Member.id == TopUpRequest.member_id)
        .where(TopUpRequest.device_id == device_id)
        .order_by(TopUpRequest.created_at.desc(), TopUpRequest.id.desc())
        .limit(limit)
    ).all()
    items = []
    for topup, code, name in rows:
        operator = (
            operators.get(topup.processed_by_id, f"Operator {topup.processed_by_id}")
            if topup.processed_by_type == "OPERATOR"
            else topup.processed_by_type
        )
        items.append(
            {
                "when": fmt_wib(topup.created_at),
                "member": f"{code} · {name}",
                "amount": rp(topup.amount),
                "source": TOPUP_SOURCE_LABELS.get(topup.source, topup.source),
                "status": TOPUP_STATUS_LABELS.get(topup.status, topup.status),
                "operator": operator,
            }
        )
    return items


def operator_activity(session: Session, device_id: int) -> list[dict]:
    """Completed top-ups per operator on this cashier: count, total, and last activity."""
    operators = _operator_labels(session)
    rows = session.execute(
        select(
            TopUpRequest.processed_by_id,
            func.count(TopUpRequest.id),
            func.coalesce(func.sum(TopUpRequest.amount), 0),
            func.max(TopUpRequest.created_at),
        )
        .where(
            TopUpRequest.device_id == device_id,
            TopUpRequest.processed_by_type == "OPERATOR",
            TopUpRequest.status == "COMPLETED",
        )
        .group_by(TopUpRequest.processed_by_id)
        .order_by(func.max(TopUpRequest.created_at).desc())
    ).all()
    return [
        {
            "operator": operators.get(key, f"Operator {key}"),
            "count": int(count),
            "total": rp(int(total)),
            "last": fmt_wib(last),
        }
        for key, count, total, last in rows
    ]
