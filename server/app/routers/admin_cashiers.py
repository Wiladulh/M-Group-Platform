"""Admin Cashier devices and operator management (spec §14.10)."""

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.dependencies.admin import require_admin
from app.errors import DomainError
from app.models import Device, DeviceEvent, Operator, OperatorDevice
from app.routers.web import _token, _valid, templates
from app.services import devices_admin as dev
from app.services import operators_admin as ops
from app.services import topup_reset as topup_reset_svc
from app.services.cashier_views import operator_activity, topup_history
from app.services.credential_file import credential_filename, credential_for_response
from app.services.devices_admin import DeviceAdminError
from app.ws.commands import send_topup_reset

router = APIRouter(prefix="/admin", tags=["admin-cashiers"])
CSRF_CONTEXT = "admin-csrf:"


def _check_csrf(token: str | None) -> None:
    if not token or not _valid(token, CSRF_CONTEXT):
        raise HTTPException(status_code=403, detail="Token CSRF tidak valid")


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _cashier_or_404(db: Session, device_pk: int) -> Device:
    device = db.get(Device, device_pk)
    if device is None or device.type != "cashier":
        raise HTTPException(status_code=404)
    return device


def _bound_names(db: Session, device_pk: int) -> list[str]:
    return list(
        db.scalars(
            select(Operator.nama)
            .join(OperatorDevice, OperatorDevice.operator_id == Operator.id)
            .where(OperatorDevice.device_id == device_pk, Operator.is_active.is_(True))
            .order_by(Operator.operator_no)
        )
    )


def _online(device: Device) -> bool:
    return bool(device.ws_connected) and device.status == "ACTIVE"


def _cashier_form_defaults() -> dict:
    return {"name": "", "location": "", "mode": "manual", "offline_enabled": True}


def _render_cashier_form(request, user, db, *, errors, form, mode_title="Tambah Cashier"):
    return templates.TemplateResponse(
        request,
        "admin/cashiers/new.html",
        {
            "user": user,
            "active": "cashiers",
            "csrf_token": _token(CSRF_CONTEXT),
            "errors": errors,
            "form": form,
            "title": mode_title,
        },
        status_code=422 if errors else 200,
    )


@router.get("/cashiers")
def cashiers_list(
    request: Request,
    flash: str | None = None,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    devices = db.scalars(
        select(Device).where(Device.type == "cashier").order_by(Device.device_id)
    ).all()
    rows = [
        {
            "id": d.id,
            "device_id": d.device_id,
            "name": d.name,
            "status": d.status,
            "online": _online(d),
            "operators": _bound_names(db, d.id),
            "last_seen": d.last_seen_at,
        }
        for d in devices
    ]
    return templates.TemplateResponse(
        request,
        "admin/cashiers/list.html",
        {
            "user": user,
            "active": "cashiers",
            "rows": rows,
            "flash": flash,
            "csrf_token": _token(CSRF_CONTEXT),
        },
    )


@router.get("/cashiers/new")
def cashier_new_form(request: Request, user=Depends(require_admin)):  # noqa: B008
    return _render_cashier_form(request, user, None, errors={}, form=_cashier_form_defaults())


@router.post("/cashiers")
def cashier_create(
    request: Request,
    name: str | None = Form(None),
    location: str | None = Form(None),
    mode: str | None = Form(None),
    offline_enabled: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    form = {
        "name": name or "",
        "location": location or "",
        "mode": mode or "manual",
        "offline_enabled": offline_enabled == "on",
    }
    try:
        issued = dev.create_cashier(
            db,
            actor=user.username,
            ip=_ip(request),
            name=name,
            location=location,
            mode=mode,
            offline_enabled=form["offline_enabled"],
        )
        db.commit()
    except DeviceAdminError as exc:
        db.rollback()
        return _render_cashier_form(request, user, db, errors={"form": str(exc)}, form=form)
    return templates.TemplateResponse(
        request,
        "admin/cashiers/key.html",
        {
            "user": user,
            "active": "cashiers",
            "device_id": issued.device.device_id,
            "device_pk": issued.device.id,
            "device_key": issued.device_key,
            "credential": credential_for_response(
                request, "cashier", issued.device.device_id, issued.device_key
            ),
            "credential_filename": credential_filename(issued.device.device_id),
            "heading": "Cashier terdaftar",
        },
    )


@router.get("/cashiers/operators")
def operators_page(
    request: Request,
    flash: str | None = None,
    error: str | None = None,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    now = datetime.now(UTC)
    operators = db.scalars(select(Operator).order_by(Operator.operator_no)).all()
    bindings: dict[int, list[int]] = {}
    for link in db.scalars(select(OperatorDevice)):
        bindings.setdefault(link.operator_id, []).append(link.device_id)
    rows = [
        {
            "id": op.id,
            "operator_no": op.operator_no,
            "nama": op.nama,
            "status": ops.operator_status(op, now),
            "cashier_ids": bindings.get(op.id, []),
        }
        for op in operators
    ]
    cashiers = db.scalars(
        select(Device).where(Device.type == "cashier").order_by(Device.device_id)
    ).all()
    return templates.TemplateResponse(
        request,
        "admin/cashiers/operators.html",
        {
            "user": user,
            "active": "cashiers",
            "rows": rows,
            "cashiers": cashiers,
            "flash": flash,
            "error": error,
            "csrf_token": _token(CSRF_CONTEXT),
        },
    )


def _operator_redirect(flash: str | None = None, error: str | None = None) -> RedirectResponse:
    from urllib.parse import urlencode

    query = urlencode({k: v for k, v in {"flash": flash, "error": error}.items() if v})
    return RedirectResponse(f"/admin/cashiers/operators?{query}", status_code=303)


def _device_ids(values: list[str]) -> list[int]:
    try:
        return [int(v) for v in values]
    except ValueError as exc:
        raise DeviceAdminError("Cashier yang dipilih tidak valid") from exc


@router.post("/operators")
def operator_create(
    request: Request,
    nama: str | None = Form(None),
    pin: str | None = Form(None),
    pin_confirm: str | None = Form(None),
    cashier_ids: list[str] = Form(default_factory=list),  # noqa: B008
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    try:
        operator = ops.create_operator(
            db,
            actor=user.username,
            ip=_ip(request),
            name=nama,
            pin=pin,
            pin_confirm=pin_confirm,
            device_ids=_device_ids(cashier_ids),
        )
        db.commit()
    except DeviceAdminError as exc:
        db.rollback()
        return _operator_redirect(error=str(exc))
    return _operator_redirect(flash=f"Operator {operator.operator_no} ditambahkan")


def _operator_or_404(db: Session, operator_id: int) -> Operator:
    operator = db.get(Operator, operator_id)
    if operator is None:
        raise HTTPException(status_code=404)
    return operator


@router.post("/operators/{operator_id}/edit")
def operator_edit(
    operator_id: int,
    request: Request,
    nama: str | None = Form(None),
    cashier_ids: list[str] = Form(default_factory=list),  # noqa: B008
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    operator = _operator_or_404(db, operator_id)
    try:
        ops.update_operator(
            db,
            operator,
            actor=user.username,
            ip=_ip(request),
            name=nama,
            device_ids=_device_ids(cashier_ids),
        )
        db.commit()
    except DeviceAdminError as exc:
        db.rollback()
        return _operator_redirect(error=str(exc))
    return _operator_redirect(flash="Operator diperbarui")


@router.post("/operators/{operator_id}/pin")
def operator_pin(
    operator_id: int,
    request: Request,
    pin: str | None = Form(None),
    pin_confirm: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    operator = _operator_or_404(db, operator_id)
    try:
        ops.reset_pin(
            db, operator, actor=user.username, ip=_ip(request), pin=pin, pin_confirm=pin_confirm
        )
        db.commit()
    except DeviceAdminError as exc:
        db.rollback()
        return _operator_redirect(error=str(exc))
    return _operator_redirect(flash="PIN operator diganti")


@router.post("/cashiers/{device_pk}/topup-reset")
async def cashier_topup_reset(
    device_pk: int,
    request: Request,
    txn_uuid: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Record a tombstone for a locked top-up UUID, then push it to the device.

    The device stays locked until it acks; the tombstone is resent on reconnect.
    """
    _check_csrf(csrf_token)
    device = _cashier_or_404(db, device_pk)
    try:
        row = topup_reset_svc.request_topup_reset(
            db, device, txn_uuid or "", actor=user.username, ip=_ip(request)
        )
        reset_txn = row.txn_uuid
    except DomainError as exc:
        db.rollback()
        return RedirectResponse(
            f"/admin/cashiers/{device_pk}?error={_q(exc.rendered_message)}", status_code=303
        )
    db.commit()
    delivered = await send_topup_reset(device_pk, reset_txn)
    message = (
        "Reset dikirim ke perangkat, menunggu konfirmasi"
        if delivered
        else "Perangkat offline, reset dikirim saat terhubung"
    )
    return RedirectResponse(
        f"/admin/cashiers/{device_pk}?flash={_q(message)}",
        status_code=303,
    )


@router.post("/operators/{operator_id}/unlock")
def operator_unlock(
    operator_id: int,
    request: Request,
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    ops.unlock(db, _operator_or_404(db, operator_id), actor=user.username, ip=_ip(request))
    db.commit()
    return _operator_redirect(flash="Operator dibuka kuncinya")


@router.post("/operators/{operator_id}/active")
def operator_active(
    operator_id: int,
    request: Request,
    active: str = Form(...),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    operator = _operator_or_404(db, operator_id)
    ops.set_active(db, operator, active == "1", actor=user.username, ip=_ip(request))
    db.commit()
    return _operator_redirect(flash="Status operator diperbarui")


@router.get("/cashiers/{device_pk:int}")
def cashier_detail(
    device_pk: int,
    request: Request,
    flash: str | None = None,
    error: str | None = None,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    device = _cashier_device_or_404(db, device_pk)
    events = db.scalars(
        select(DeviceEvent)
        .where(DeviceEvent.device_id == device.id)
        .order_by(DeviceEvent.at.desc())
        .limit(50)
    ).all()
    topups = topup_history(db, device.id)
    activity = operator_activity(db, device.id)
    pending_resets = topup_reset_svc.pending_for_device(db, device.id)
    return templates.TemplateResponse(
        request,
        "admin/cashiers/detail.html",
        {
            "user": user,
            "active": "cashiers",
            "device": device,
            "online": _online(device),
            "operators": _bound_names(db, device.id),
            "pending_resets": pending_resets,
            "events": events,
            "topups": topups,
            "activity": activity,
            "form": {
                "name": device.name,
                "location": device.location or "",
                "mode": device.reported_mode or "manual",
                "offline_enabled": _offline_enabled(device),
            },
            "flash": flash,
            "error": error,
            "csrf_token": _token(CSRF_CONTEXT),
        },
    )


def _cashier_device_or_404(db: Session, device_pk: int) -> Device:
    return _cashier_or_404(db, device_pk)


def _offline_enabled(device: Device) -> bool:
    import json

    try:
        return bool(json.loads(device.config_json or "{}").get("offline_enabled", True))
    except json.JSONDecodeError:
        return True


@router.post("/cashiers/{device_pk:int}/edit")
def cashier_edit(
    device_pk: int,
    request: Request,
    name: str | None = Form(None),
    location: str | None = Form(None),
    mode: str | None = Form(None),
    offline_enabled: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    device = _cashier_device_or_404(db, device_pk)
    try:
        dev.update_cashier(
            db,
            device,
            actor=user.username,
            ip=_ip(request),
            name=name,
            location=location,
            mode=mode,
            offline_enabled=offline_enabled == "on",
        )
        db.commit()
    except DeviceAdminError as exc:
        db.rollback()
        return RedirectResponse(
            f"/admin/cashiers/{device_pk}?error={_q(str(exc))}", status_code=303
        )
    return RedirectResponse(
        f"/admin/cashiers/{device_pk}?flash={_q('Konfigurasi disimpan')}", status_code=303
    )


def _q(text: str) -> str:
    from urllib.parse import quote

    return quote(text)


@router.post("/cashiers/{device_pk:int}/rotate-key")
def cashier_rotate_key(
    device_pk: int,
    request: Request,
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    device = _cashier_device_or_404(db, device_pk)
    try:
        key = dev.rotate_key(db, device, actor=user.username, ip=_ip(request))
        db.commit()
    except DeviceAdminError as exc:
        db.rollback()
        return RedirectResponse(
            f"/admin/cashiers/{device_pk}?error={_q(str(exc))}", status_code=303
        )
    return templates.TemplateResponse(
        request,
        "admin/cashiers/key.html",
        {
            "user": user,
            "active": "cashiers",
            "device_id": device.device_id,
            "device_pk": device.id,
            "device_key": key,
            "credential": credential_for_response(request, "cashier", device.device_id, key),
            "credential_filename": credential_filename(device.device_id),
            "heading": "Device Key baru",
        },
    )


@router.post("/cashiers/{device_pk:int}/revoke")
def cashier_revoke(
    device_pk: int,
    request: Request,
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    device = _cashier_device_or_404(db, device_pk)
    dev.revoke(db, device, actor=user.username, ip=_ip(request))
    db.commit()
    return RedirectResponse(
        f"/admin/cashiers/{device_pk}?flash={_q('Perangkat dicabut')}", status_code=303
    )
