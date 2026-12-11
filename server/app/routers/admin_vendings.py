"""Admin Vending machines, slots, and products (spec §14.11)."""

from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_session
from app.dependencies.admin import require_admin
from app.models import CatalogMeta, Device, DeviceEvent, Product, Transaction, VendingSlot
from app.routers.web import _token, _valid, templates
from app.services import devices_admin as dev
from app.services import products_admin as prod
from app.services import vending_admin as vend
from app.services.credential_file import credential_filename, credential_for_response
from app.services.devices_admin import DeviceAdminError
from app.services.image_convert import MAX_UPLOAD_BYTES
from app.services.products_admin import ProductAdminError
from app.services.vending_admin import VendingAdminError

router = APIRouter(prefix="/admin/vendings", tags=["admin-vendings"])
CSRF_CONTEXT = "admin-csrf:"
TABS = ("summary", "slots", "sync", "history", "config")


def _check_csrf(token: str | None) -> None:
    if not token or not _valid(token, CSRF_CONTEXT):
        raise HTTPException(status_code=403, detail="Token CSRF tidak valid")


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _q(text: str) -> str:
    return quote(text)


def _vending_or_404(db: Session, device_pk: int) -> Device:
    device = db.get(Device, device_pk)
    if device is None or device.type != "vending":
        raise HTTPException(status_code=404)
    return device


def _product_or_404(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status_code=404)
    return product


def _back_to_machine(
    device_pk: int, *, flash: str | None = None, error: str | None = None, tab: str = "slots"
):
    params = {k: v for k, v in {"flash": flash, "error": error, "tab": tab}.items() if v}
    return RedirectResponse(f"/admin/vendings/{device_pk}?{urlencode(params)}", status_code=303)


def _offline_enabled(device: Device) -> bool:
    import json

    try:
        return bool(json.loads(device.config_json or "{}").get("offline_enabled", True))
    except json.JSONDecodeError:
        return True


def _catalog_version(db: Session) -> int:
    meta = db.get(CatalogMeta, 1)
    return meta.version if meta else 0


@router.get("")
@router.get("/")
def machines_list(
    request: Request,
    flash: str | None = None,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    devices = db.scalars(
        select(Device).where(Device.type == "vending").order_by(Device.device_id)
    ).all()
    rows = [
        {
            "id": d.id,
            "device_id": d.device_id,
            "name": d.name,
            "status": d.status,
            "online": bool(d.ws_connected) and d.status == "ACTIVE",
            "fw": d.fw_version,
            "last_seen": d.last_seen_at,
        }
        for d in devices
    ]
    return templates.TemplateResponse(
        request,
        "admin/vendings/list.html",
        {
            "user": user,
            "active": "vending",
            "rows": rows,
            "flash": flash,
            "csrf_token": _token(CSRF_CONTEXT),
        },
    )


def _new_form(request, user, *, errors: dict, form: dict):
    return templates.TemplateResponse(
        request,
        "admin/vendings/new.html",
        {
            "user": user,
            "active": "vending",
            "errors": errors,
            "form": form,
            "csrf_token": _token(CSRF_CONTEXT),
        },
        status_code=422 if errors else 200,
    )


@router.get("/new")
def machine_new_form(request: Request, user=Depends(require_admin)):  # noqa: B008
    return _new_form(
        request,
        user,
        errors={},
        form={"name": "", "location": "", "slot_count": 5, "offline_enabled": True},
    )


@router.post("")
def machine_create(
    request: Request,
    name: str | None = Form(None),
    location: str | None = Form(None),
    slot_count: str | None = Form("5"),
    offline_enabled: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    form = {
        "name": name or "",
        "location": location or "",
        "slot_count": slot_count or "5",
        "offline_enabled": offline_enabled == "on",
    }
    try:
        issued = vend.create_vending(
            db,
            actor=user.username,
            ip=_ip(request),
            name=name,
            location=location,
            slot_count=slot_count,
            offline_enabled=form["offline_enabled"],
        )
        db.commit()
    except (VendingAdminError, DeviceAdminError) as exc:
        db.rollback()
        return _new_form(request, user, errors={"form": str(exc)}, form=form)
    return templates.TemplateResponse(
        request,
        "admin/cashiers/key.html",
        {
            "user": user,
            "active": "vending",
            "device_id": issued.device.device_id,
            "device_pk": issued.device.id,
            "device_key": issued.device_key,
            "credential": credential_for_response(
                request, "vending", issued.device.device_id, issued.device_key
            ),
            "credential_filename": credential_filename(issued.device.device_id),
            "heading": "Mesin vending terdaftar",
            "detail_url": f"/admin/vendings/{issued.device.id}",
        },
    )


@router.get("/products")
def products_page(
    request: Request,
    flash: str | None = None,
    error: str | None = None,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    products = db.scalars(select(Product).order_by(Product.sku)).all()
    installed: dict[int, list[str]] = {}
    for slot, device in db.execute(
        select(VendingSlot, Device)
        .join(Device, Device.id == VendingSlot.device_id)
        .where(VendingSlot.product_id.is_not(None))
    ).all():
        installed.setdefault(slot.product_id, []).append(f"{device.device_id} slot {slot.slot_no}")
    rows = [
        {
            "id": p.id,
            "code": p.sku,
            "name": p.name,
            "price": p.price,
            "description": p.description or "",
            "image_path": p.image_path,
            "is_active": p.is_active,
            "installed": installed.get(p.id, []),
        }
        for p in products
    ]
    return templates.TemplateResponse(
        request,
        "admin/vendings/products.html",
        {
            "user": user,
            "active": "vending",
            "rows": rows,
            "flash": flash,
            "error": error,
            "csrf_token": _token(CSRF_CONTEXT),
        },
    )


def _products_redirect(flash: str | None = None, error: str | None = None) -> RedirectResponse:
    params = {k: v for k, v in {"flash": flash, "error": error}.items() if v}
    return RedirectResponse(f"/admin/vendings/products?{urlencode(params)}", status_code=303)


@router.post("/products")
def product_create(
    request: Request,
    name: str | None = Form(None),
    price: str | None = Form(None),
    description: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    try:
        product = prod.create_product(
            db,
            actor=user.username,
            ip=_ip(request),
            name=name,
            price=price,
            description=description,
        )
        db.commit()
    except ProductAdminError as exc:
        db.rollback()
        return _products_redirect(error=str(exc))
    return _products_redirect(flash=f"Produk {product.sku} ditambahkan")


@router.get("/products/{product_id:int}/thumb")
def product_thumb(
    product_id: int,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Admin-only thumbnail; the device media route needs a device token and is not usable from the browser."""
    product = _product_or_404(db, product_id)
    if not product.image_path:
        raise HTTPException(status_code=404)
    path = (_media_dir() / product.image_path).resolve()
    root = (_media_dir() / "products").resolve()
    if path.parent != root or not path.is_file():
        raise HTTPException(status_code=404)
    return FileResponse(
        path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"}
    )


@router.post("/products/{product_id:int}/edit")
def product_edit(
    product_id: int,
    request: Request,
    name: str | None = Form(None),
    price: str | None = Form(None),
    description: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    product = _product_or_404(db, product_id)
    try:
        prod.update_product(
            db,
            product,
            actor=user.username,
            ip=_ip(request),
            name=name,
            price=price,
            description=description,
        )
        db.commit()
    except ProductAdminError as exc:
        db.rollback()
        return _products_redirect(error=str(exc))
    return _products_redirect(flash="Produk diperbarui")


@router.post("/products/{product_id:int}/status")
def product_status(
    product_id: int,
    request: Request,
    active: str = Form(...),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    product = _product_or_404(db, product_id)
    prod.set_active(db, product, active == "1", actor=user.username, ip=_ip(request))
    db.commit()
    return _products_redirect(flash="Status produk diperbarui")


@router.post("/products/{product_id:int}/image")
async def product_image_upload(
    product_id: int,
    request: Request,
    file: UploadFile = File(...),  # noqa: B008
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    product = _product_or_404(db, product_id)
    raw = await file.read(MAX_UPLOAD_BYTES + 1)
    try:
        prod.replace_image(
            db, product, raw, media_dir=_media_dir(), actor=user.username, ip=_ip(request)
        )
        db.commit()
    except ProductAdminError as exc:
        db.rollback()
        return _products_redirect(error=str(exc))
    return _products_redirect(flash="Gambar produk diperbarui")


@router.post("/products/{product_id:int}/image/delete")
def product_image_delete(
    product_id: int,
    request: Request,
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    product = _product_or_404(db, product_id)
    prod.remove_image(db, product, media_dir=_media_dir(), actor=user.username, ip=_ip(request))
    db.commit()
    return _products_redirect(flash="Gambar produk dihapus")


def _media_dir():
    from pathlib import Path

    return Path(get_settings().media_dir)


@router.get("/{device_pk:int}")
def machine_detail(
    device_pk: int,
    request: Request,
    tab: str = "summary",
    flash: str | None = None,
    error: str | None = None,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    if tab not in TABS:
        tab = "summary"
    device = _vending_or_404(db, device_pk)
    slots_by_no = {
        s.slot_no: s
        for s in db.scalars(select(VendingSlot).where(VendingSlot.device_id == device.id)).all()
    }
    products = {p.id: p for p in db.scalars(select(Product)).all()}
    slots = []
    for slot_no in range(1, (device.slot_count or 0) + 1):
        slot = slots_by_no.get(slot_no)
        product = products.get(slot.product_id) if slot and slot.product_id else None
        slots.append(
            {
                "slot_no": slot_no,
                "product_id": product.id if product else None,
                "product_name": product.name if product else None,
                "product_active": bool(product and product.is_active),
                "price": product.price if product else None,
                "stock": slot.stock if slot else 0,
                "capacity": slot.capacity if slot else 0,
                "servo_type": slot.servo_type if slot else "positional",
                "home_deg": slot.home_deg if slot else 0,
                "dispense_deg": slot.dispense_deg if slot else 90,
                "hold_ms": slot.hold_ms if slot else 700,
                "run_ms": slot.run_ms if slot else 0,
                "low": bool(product) and (slot.stock if slot else 0) < 2,
            }
        )
    active_products = sorted((p for p in products.values() if p.is_active), key=lambda p: p.sku)
    hb = vend.heartbeat_info(device)
    history_txns = db.scalars(
        select(Transaction)
        .where(Transaction.device_id == device.id)
        .order_by(Transaction.occurred_at.desc())
        .limit(50)
    ).all()
    events = db.scalars(
        select(DeviceEvent)
        .where(DeviceEvent.device_id == device.id)
        .order_by(DeviceEvent.at.desc())
        .limit(50)
    ).all()
    return templates.TemplateResponse(
        request,
        "admin/vendings/detail.html",
        {
            "user": user,
            "active": "vending",
            "device": device,
            "tab": tab,
            "online": bool(device.ws_connected) and device.status == "ACTIVE",
            "slots": slots,
            "products": active_products,
            "catalog_version": _catalog_version(db),
            "hb": hb,
            "history_txns": history_txns,
            "events": events,
            "form": {
                "name": device.name,
                "location": device.location or "",
                "slot_count": device.slot_count,
                "offline_enabled": _offline_enabled(device),
            },
            "flash": flash,
            "error": error,
            "csrf_token": _token(CSRF_CONTEXT),
        },
    )


@router.post("/{device_pk:int}/edit")
def machine_edit(
    device_pk: int,
    request: Request,
    name: str | None = Form(None),
    location: str | None = Form(None),
    slot_count: str | None = Form(None),
    offline_enabled: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    device = _vending_or_404(db, device_pk)
    try:
        vend.update_vending(
            db,
            device,
            actor=user.username,
            ip=_ip(request),
            name=name,
            location=location,
            slot_count=slot_count,
            offline_enabled=offline_enabled == "on",
        )
        db.commit()
    except (VendingAdminError, DeviceAdminError) as exc:
        db.rollback()
        return _back_to_machine(device_pk, error=str(exc), tab="config")
    return _back_to_machine(device_pk, flash="Konfigurasi disimpan", tab="config")


@router.post("/{device_pk:int}/rotate-key")
def machine_rotate_key(
    device_pk: int,
    request: Request,
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    device = _vending_or_404(db, device_pk)
    try:
        key = dev.rotate_key(db, device, actor=user.username, ip=_ip(request))
        db.commit()
    except DeviceAdminError as exc:
        db.rollback()
        return _back_to_machine(device_pk, error=str(exc), tab="config")
    return templates.TemplateResponse(
        request,
        "admin/cashiers/key.html",
        {
            "user": user,
            "active": "vending",
            "device_id": device.device_id,
            "device_pk": device.id,
            "device_key": key,
            "credential": credential_for_response(request, "vending", device.device_id, key),
            "credential_filename": credential_filename(device.device_id),
            "heading": "Device Key baru",
            "detail_url": f"/admin/vendings/{device.id}",
        },
    )


@router.post("/{device_pk:int}/revoke")
def machine_revoke(
    device_pk: int,
    request: Request,
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    device = _vending_or_404(db, device_pk)
    dev.revoke(db, device, actor=user.username, ip=_ip(request))
    db.commit()
    return _back_to_machine(device_pk, flash="Mesin dicabut", tab="config")


@router.post("/{device_pk:int}/sync")
def machine_sync(
    device_pk: int,
    request: Request,
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    device = _vending_or_404(db, device_pk)
    version = vend.request_sync(db, device, actor=user.username, ip=_ip(request))
    db.commit()
    return _back_to_machine(
        device_pk, flash=f"Sinkronisasi diminta (katalog v{version})", tab="sync"
    )


@router.post("/{device_pk:int}/slots/{slot_no:int}")
def slot_update(
    device_pk: int,
    slot_no: int,
    request: Request,
    product_id: str | None = Form(None),
    capacity: str | None = Form("10"),
    servo_type: str | None = Form("positional"),
    home_deg: str | None = Form("0"),
    dispense_deg: str | None = Form("90"),
    hold_ms: str | None = Form("700"),
    run_ms: str | None = Form("0"),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    device = _vending_or_404(db, device_pk)
    try:
        pid = int(product_id) if product_id else None
    except ValueError:
        return _back_to_machine(device_pk, error="Produk tidak valid")
    try:
        vend.update_slot(
            db,
            device,
            slot_no,
            actor=user.username,
            ip=_ip(request),
            product_id=pid,
            capacity=capacity,
            servo_type=servo_type,
            home_deg=home_deg,
            dispense_deg=dispense_deg,
            hold_ms=hold_ms,
            run_ms=run_ms,
        )
        db.commit()
    except VendingAdminError as exc:
        db.rollback()
        return _back_to_machine(device_pk, error=str(exc))
    return _back_to_machine(device_pk, flash=f"Slot {slot_no} disimpan")


@router.post("/{device_pk:int}/slots/{slot_no:int}/restock")
def slot_restock(
    device_pk: int,
    slot_no: int,
    request: Request,
    add: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    device = _vending_or_404(db, device_pk)
    try:
        vend.restock(db, device, slot_no, add, actor=user.username, ip=_ip(request))
        db.commit()
    except VendingAdminError as exc:
        db.rollback()
        return _back_to_machine(device_pk, error=str(exc))
    return _back_to_machine(device_pk, flash=f"Slot {slot_no} diisi ulang")


@router.post("/{device_pk:int}/slots/{slot_no:int}/stock")
def slot_set_stock(
    device_pk: int,
    slot_no: int,
    request: Request,
    stock: str | None = Form(None),
    csrf_token: str | None = Form(None),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    _check_csrf(csrf_token)
    device = _vending_or_404(db, device_pk)
    try:
        vend.set_stock(db, device, slot_no, stock, actor=user.username, ip=_ip(request))
        db.commit()
    except VendingAdminError as exc:
        db.rollback()
        return _back_to_machine(device_pk, error=str(exc))
    return _back_to_machine(device_pk, flash=f"Stok slot {slot_no} dikoreksi")
