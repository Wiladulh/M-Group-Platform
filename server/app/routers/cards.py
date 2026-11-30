"""Admin Manage Card pages: remote binding sessions and card status (spec Section 7 and 14.7 B)."""

from datetime import UTC, datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.dependencies.admin import require_admin
from app.errors import DomainError
from app.models import Card, CardBindSession, Device, Member
from app.routers.web import _token, _valid, templates
from app.services.binding import ACTIVE_STATES, BindingService
from app.services.cards import active_card_for, mask_uid, set_card_status
from app.ws.commands import send_bind_cancel, send_bind_start
from app.ws.connection_manager import manager

router = APIRouter(tags=["admin-cards"])


def _member_or_404(db: Session, member_id: int) -> Member:
    member = db.get(Member, member_id)
    if member is None:
        raise HTTPException(status_code=404, detail="Member tidak ditemukan")
    return member


def _redirect(path: str, flash: str) -> RedirectResponse:
    return RedirectResponse(f"{path}?flash={quote(flash)}", status_code=303)


def _seconds_left(expires_at: datetime) -> int:
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=UTC)
    return max(1, int((expires_at - datetime.now(UTC)).total_seconds()))


@router.get("/admin/members/{member_id}/card")
async def member_card_page(
    request: Request,
    member_id: int,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Show the active card, history, online Cashiers, and bind actions for one member."""
    member = _member_or_404(db, member_id)
    active = active_card_for(db, member)
    cards = db.scalars(
        select(Card).where(Card.member_id == member.id).order_by(Card.id.desc())
    ).all()
    pending = db.scalar(
        select(CardBindSession)
        .where(CardBindSession.member_id == member.id, CardBindSession.state.in_(ACTIVE_STATES))
        .order_by(CardBindSession.id.desc())
    )
    cashiers = db.scalars(
        select(Device)
        .where(Device.type == "cashier", Device.status == "ACTIVE")
        .order_by(Device.name)
    ).all()
    online = [device for device in cashiers if await manager.is_connected(device.id)]
    return templates.TemplateResponse(
        request,
        "admin/members/card.html",
        {
            "user": user,
            "active": "members",
            "csrf_token": _token("admin-csrf:"),
            "member": member,
            "active_card": active,
            "cards": cards,
            "pending": pending,
            "cashiers": online,
            "flash": request.query_params.get("flash"),
            "mask_uid": mask_uid,
        },
    )


@router.post("/admin/members/{member_id}/card")
async def start_bind_session(
    member_id: int,
    mode: str = Form(...),
    device_id: int | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Create a binding session on a chosen online Cashier and push bind.start to it."""
    member = _member_or_404(db, member_id)
    base = f"/admin/members/{member_id}/card"
    if not csrf_token or not _valid(csrf_token, "admin-csrf:"):
        raise HTTPException(status_code=403, detail="Token CSRF tidak valid")
    if device_id is None:
        return _redirect(base, "Pilih Cashier terlebih dahulu")
    device = db.get(Device, device_id)
    if device is None or device.type != "cashier" or device.status != "ACTIVE":
        return _redirect(base, "Cashier tidak valid")
    if not await manager.is_connected(device.id):
        return _redirect(base, "Cashier sedang offline")
    has_card = active_card_for(db, member) is not None
    if mode == "NEW_CARD" and has_card:
        return _redirect(base, "Member sudah punya kartu aktif. Gunakan Ganti kartu.")
    if mode in ("REPLACE_CARD", "PIN_ONLY") and not has_card:
        return _redirect(base, "Member belum punya kartu aktif. Pasang kartu baru terlebih dahulu.")
    try:
        row = BindingService(db).create_session(member.id, device.id, mode, user.id)
        db.commit()
    except DomainError as exc:
        db.rollback()
        return _redirect(base, exc.message)
    timeout_s = _seconds_left(row.expires_at)
    await send_bind_start(device.id, row.session_uuid, member.full_name, row.mode, timeout_s)
    return RedirectResponse(f"/admin/bind-sessions/{row.session_uuid}", status_code=303)


@router.get("/admin/bind-sessions/{session_uuid}")
def bind_session_page(
    request: Request,
    session_uuid: str,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Show progress of one binding session; refreshes every 2 seconds while active."""
    row = db.scalar(select(CardBindSession).where(CardBindSession.session_uuid == session_uuid))
    if row is None:
        raise HTTPException(status_code=404, detail="Sesi tidak ditemukan")
    member = db.get(Member, row.member_id)
    device = db.get(Device, row.device_id)
    return templates.TemplateResponse(
        request,
        "admin/members/bind_session.html",
        {
            "user": user,
            "active": "members",
            "csrf_token": _token("admin-csrf:"),
            "row": row,
            "member": member,
            "device": device,
            "is_active": row.state in ACTIVE_STATES,
            "uid_masked": mask_uid(row.uid_scanned) if row.uid_scanned else None,
        },
    )


@router.post("/admin/bind-sessions/{session_uuid}/cancel")
async def cancel_bind_session(
    session_uuid: str,
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Cancel a waiting binding session and tell the Cashier to stop."""
    if not csrf_token or not _valid(csrf_token, "admin-csrf:"):
        raise HTTPException(status_code=403, detail="Token CSRF tidak valid")
    row = db.scalar(select(CardBindSession).where(CardBindSession.session_uuid == session_uuid))
    if row is None:
        raise HTTPException(status_code=404, detail="Sesi tidak ditemukan")
    try:
        BindingService(db).cancel_session(session_uuid, actor_type="ADMIN")
        db.commit()
    except DomainError:
        db.rollback()
        return RedirectResponse(f"/admin/bind-sessions/{session_uuid}", status_code=303)
    await send_bind_cancel(row.device_id, session_uuid, "admin_cancel")
    return RedirectResponse(f"/admin/bind-sessions/{session_uuid}", status_code=303)


@router.post("/admin/cards/{card_id}/status")
def change_card_status(
    card_id: int,
    status: str = Form(...),
    reason: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Deactivate (with reason), activate, or unlock a card."""
    if not csrf_token or not _valid(csrf_token, "admin-csrf:"):
        raise HTTPException(status_code=403, detail="Token CSRF tidak valid")
    card = db.get(Card, card_id)
    if card is None:
        raise HTTPException(status_code=404, detail="Kartu tidak ditemukan")
    base = f"/admin/members/{card.member_id}/card"
    try:
        set_card_status(db, card, status, reason=reason, actor="admin")
        db.commit()
    except DomainError as exc:
        db.rollback()
        return _redirect(base, exc.message)
    return _redirect(base, "Status kartu diperbarui")
