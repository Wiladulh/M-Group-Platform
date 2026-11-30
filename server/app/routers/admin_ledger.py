"""Admin WebUI: top-up (spec 14.8) and transactions (spec 14.9) pages."""

import uuid
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.dependencies.admin import require_admin
from app.errors import DomainError
from app.models import Card, Member, TopUpRequest, Transaction
from app.routers.web import _token, _valid, templates
from app.services.admin_topup import AdminTopupService
from app.services.admin_views import (
    PERIODS,
    TOPUP_SOURCE_LABELS,
    TOPUP_STATUS_LABELS,
    TXN_SOURCE_LABELS,
    TXN_STATUS_LABELS,
    TXN_TYPE_LABELS,
    list_topups,
    list_transactions,
    parse_date,
    parse_topup_ref,
    parse_txn_ref,
    rp,
    topup_detail,
    transaction_detail,
)

router = APIRouter(tags=["admin-ledger"])


def _ctx(request: Request, user, **extra) -> dict:
    return {
        "user": user,
        "active": extra.pop("active", "topups"),
        "csrf_token": _token("admin-csrf:"),
        "flash": request.query_params.get("flash"),
        **extra,
    }


def _filters(request: Request) -> dict:
    qp = request.query_params
    period = qp.get("period", "30d")
    return {
        "period": period if period in PERIODS else "30d",
        "date_from": parse_date(qp.get("from")),
        "date_to": parse_date(qp.get("to")),
        "q": qp.get("q", "").strip(),
    }


@router.get("/admin/topups")
def topup_list(request: Request, user=Depends(require_admin), db: Session = Depends(get_session)):  # noqa: B008
    """List top-ups with period, member, source, and status filters."""
    f = _filters(request)
    source = request.query_params.get("source", "")
    status = request.query_params.get("status", "")
    data = list_topups(db, **f, source=source, status=status)
    return templates.TemplateResponse(
        request,
        "admin/topups/list.html",
        _ctx(
            request,
            user,
            data=data,
            periods=PERIODS,
            filters={**f, "source": source, "status": status},
            sources=TOPUP_SOURCE_LABELS,
            statuses=TOPUP_STATUS_LABELS,
        ),
    )


@router.get("/admin/topups/new")
def topup_form(request: Request, user=Depends(require_admin), db: Session = Depends(get_session)):  # noqa: B008
    """Top-up form: search a member, then enter an amount with a live balance preview."""
    q = request.query_params.get("q", "").strip()
    member_id = request.query_params.get("member", "")
    results = []
    if q:
        like = f"%{q}%"
        results = db.scalars(
            select(Member)
            .where(
                (Member.full_name.ilike(like))
                | (Member.member_code.ilike(like))
                | (Member.phone.ilike(like))
            )
            .where(Member.status == "ACTIVE")
            .order_by(Member.full_name)
            .limit(10)
        ).all()
    selected = db.get(Member, int(member_id)) if member_id.isdigit() else None
    card = None
    if selected is not None:
        card = db.scalar(
            select(Card).where(Card.member_id == selected.id, Card.status.in_(("ACTIVE", "LOCKED")))
        )
    return templates.TemplateResponse(
        request,
        "admin/topups/new.html",
        _ctx(
            request,
            user,
            q=q,
            results=results,
            selected=selected,
            card_masked=f"••••{card.uid[-4:]}" if card else None,
            card_status=card.status if card else None,
            request_uuid=str(uuid.uuid4()),
            quick_amounts=(5000, 10000, 20000, 50000, 100000),
            balance_raw=selected.balance if selected else 0,
            rp=rp,
        ),
    )


@router.post("/admin/topups/new")
def topup_submit(
    request: Request,
    member_id: str | None = Form(None),
    amount: str | None = Form(None),
    note: str | None = Form(None),
    request_uuid: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Record a WebUI top-up; the request UUID makes resubmission idempotent."""
    if not csrf_token or not _valid(csrf_token, "admin-csrf:"):
        raise HTTPException(status_code=403, detail="Token CSRF tidak valid")
    back = "/admin/topups/new"
    if not member_id or not member_id.isdigit():
        return RedirectResponse(
            f"{back}?flash={quote('Pilih member terlebih dahulu')}", status_code=303
        )
    if not request_uuid or len(request_uuid) > 36:
        return RedirectResponse(
            f"{back}?flash={quote('Permintaan tidak valid, muat ulang halaman')}", status_code=303
        )
    try:
        value = int((amount or "").replace(".", "").strip())
    except ValueError:
        return RedirectResponse(
            f"{back}?member={member_id}&flash={quote('Nominal harus berupa angka')}",
            status_code=303,
        )
    ip = request.client.host if request.client else None
    try:
        row = AdminTopupService(db).create_topup(
            int(member_id),
            value,
            request_uuid=request_uuid,
            note=(note or "").strip() or None,
            performed_by_admin_id=user.id,
            ip=ip,
        )
    except DomainError as exc:
        db.rollback()
        return RedirectResponse(
            f"{back}?member={member_id}&flash={quote(exc.message)}", status_code=303
        )
    member = db.get(Member, row.member_id)
    message = f"Top-up {rp(row.amount)} berhasil. Saldo sekarang {rp(member.balance)}"
    return RedirectResponse(
        f"/admin/topups/TU-{row.id:06d}?flash={quote(message)}", status_code=303
    )


@router.get("/admin/topups/{topup_ref}")
def topup_detail_page(
    request: Request,
    topup_ref: str,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Show one top-up with balances, source, and reversal reference."""
    topup_id = parse_topup_ref(topup_ref)
    row = db.get(TopUpRequest, topup_id) if topup_id else None
    if row is None:
        raise HTTPException(status_code=404, detail="Top-up tidak ditemukan")
    return templates.TemplateResponse(
        request,
        "admin/topups/detail.html",
        _ctx(request, user, data=topup_detail(db, row)),
    )


@router.post("/admin/topups/{topup_ref}/reverse")
def topup_reverse(
    request: Request,
    topup_ref: str,
    reason: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Reverse a completed top-up with a mandatory reason, if the balance still covers it."""
    if not csrf_token or not _valid(csrf_token, "admin-csrf:"):
        raise HTTPException(status_code=403, detail="Token CSRF tidak valid")
    topup_id = parse_topup_ref(topup_ref)
    if topup_id is None or db.get(TopUpRequest, topup_id) is None:
        raise HTTPException(status_code=404, detail="Top-up tidak ditemukan")
    base = f"/admin/topups/TU-{topup_id:06d}"
    ip = request.client.host if request.client else None
    admin_id = user.id  # read before rollback: rollback expires ORM objects
    db.rollback()  # the lookup above opened a read transaction; the service opens its own
    try:
        AdminTopupService(db).reverse_topup(
            topup_id, reason=reason or "", performed_by_admin_id=admin_id, ip=ip
        )
    except DomainError as exc:
        db.rollback()
        return RedirectResponse(f"{base}?flash={quote(exc.message)}", status_code=303)
    return RedirectResponse(f"{base}?flash={quote('Top-up dibatalkan')}", status_code=303)


@router.get("/admin/transactions")
def transaction_list(
    request: Request,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Read-only ledger list with the filters from spec 14.9."""
    f = _filters(request)
    qp = request.query_params
    data = list_transactions(
        db,
        **f,
        ref=qp.get("ref", ""),
        type_=qp.get("type", ""),
        source=qp.get("source", ""),
        status=qp.get("status", ""),
    )
    return templates.TemplateResponse(
        request,
        "admin/transactions/list.html",
        _ctx(
            request,
            user,
            active="transactions",
            data=data,
            periods=PERIODS,
            filters={
                **f,
                "ref": qp.get("ref", ""),
                "type": qp.get("type", ""),
                "source": qp.get("source", ""),
                "status": qp.get("status", ""),
            },
            types=TXN_TYPE_LABELS,
            sources=TXN_SOURCE_LABELS,
            statuses=TXN_STATUS_LABELS,
        ),
    )


@router.get("/admin/transactions/{txn_ref}")
def transaction_detail_page(
    request: Request,
    txn_ref: str,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Read-only detail for one ledger row."""
    txn_id = parse_txn_ref(txn_ref)
    txn = db.get(Transaction, txn_id) if txn_id else None
    if txn is None:
        raise HTTPException(status_code=404, detail="Transaksi tidak ditemukan")
    return templates.TemplateResponse(
        request,
        "admin/transactions/detail.html",
        _ctx(request, user, active="transactions", data=transaction_detail(db, txn)),
    )
