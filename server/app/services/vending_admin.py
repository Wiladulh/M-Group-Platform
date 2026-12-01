"""Vending machines and slots: registration, slot count, product assignment, servo settings, stock (spec §14.11)."""

import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Device, Product, VendingSlot
from app.security.device_token import generate_device_token, hash_device_token
from app.services import devices_admin as dev
from app.services.audit import log_admin_action
from app.services.catalog import bump_catalog_version

SERVO_TYPES = ("positional", "continuous")
MAX_CAPACITY = 999


class VendingAdminError(ValueError):
    """User-facing validation error (Indonesian message)."""


@dataclass
class IssuedVending:
    device: Device
    device_key: str


def _slot_count(value: int | str | None) -> int:
    try:
        count = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise VendingAdminError("Jumlah slot harus berupa angka") from exc
    if not 1 <= count <= 16:
        raise VendingAdminError("Jumlah slot harus 1 sampai 16")
    return count


def _config(offline_enabled: bool) -> str:
    return json.dumps({"offline_enabled": offline_enabled}, separators=(",", ":"))


def create_vending(
    session: Session,
    *,
    actor: str,
    ip: str | None,
    name: str | None,
    location: str | None,
    slot_count: str | int | None,
    offline_enabled: bool = True,
) -> IssuedVending:
    try:
        cleaned_name = dev._clean_name(name)
        cleaned_location = dev._clean_location(location)
    except dev.DeviceAdminError as exc:
        raise VendingAdminError(str(exc)) from exc
    count = _slot_count(slot_count)
    device_key = generate_device_token()
    device = Device(
        device_id=dev.next_device_id(session, "vending"),
        name=cleaned_name,
        type="vending",
        location=cleaned_location,
        reported_mode="vending",
        token_hash=hash_device_token(device_key),
        status="ACTIVE",
        slot_count=count,
        config_json=_config(offline_enabled),
    )
    session.add(device)
    session.flush()
    dev.ensure_vending_slots(session, device, count)
    bump_catalog_version(session)
    log_admin_action(
        session,
        actor,
        "DEVICE_CREATED",
        "device",
        device.device_id,
        after={"type": "vending", "slots": count, "name": device.name},
        ip=ip,
    )
    return IssuedVending(device=device, device_key=device_key)


def update_vending(
    session: Session,
    device: Device,
    *,
    actor: str,
    ip: str | None,
    name: str | None,
    location: str | None,
    slot_count: str | int | None,
    offline_enabled: bool,
) -> None:
    try:
        cleaned_name = dev._clean_name(name)
        cleaned_location = dev._clean_location(location)
    except dev.DeviceAdminError as exc:
        raise VendingAdminError(str(exc)) from exc
    count = _slot_count(slot_count)
    before = {"name": device.name, "location": device.location, "slots": device.slot_count}
    if count < device.slot_count:
        occupied = session.scalars(
            select(VendingSlot.slot_no).where(
                VendingSlot.device_id == device.id,
                VendingSlot.slot_no > count,
                (VendingSlot.product_id.is_not(None)) | (VendingSlot.stock > 0),
            )
        ).all()
        if occupied:
            raise VendingAdminError(
                f"Slot {', '.join(str(n) for n in sorted(occupied))} masih berisi produk atau stok"
            )
        for slot in session.scalars(
            select(VendingSlot).where(
                VendingSlot.device_id == device.id, VendingSlot.slot_no > count
            )
        ).all():
            session.delete(slot)
    device.name = cleaned_name
    device.location = cleaned_location
    device.slot_count = count
    device.config_json = _config(offline_enabled)
    session.flush()
    dev.ensure_vending_slots(session, device, count)
    changed_slots = before["slots"] != count
    if changed_slots:
        bump_catalog_version(session)
    log_admin_action(
        session,
        actor,
        "DEVICE_UPDATED",
        "device",
        device.device_id,
        before=before,
        after={"name": device.name, "location": device.location, "slots": count},
        ip=ip,
    )


def _slot(session: Session, device: Device, slot_no: int) -> VendingSlot:
    if not 1 <= slot_no <= device.slot_count:
        raise VendingAdminError("Nomor slot di luar jumlah slot mesin")
    slot = session.scalar(
        select(VendingSlot).where(
            VendingSlot.device_id == device.id, VendingSlot.slot_no == slot_no
        )
    )
    if slot is None:
        raise VendingAdminError("Slot tidak ditemukan")
    return slot


def slot_snapshot(slot: VendingSlot) -> dict:
    return {
        "product_id": slot.product_id,
        "stock": slot.stock,
        "capacity": slot.capacity,
        "servo_type": slot.servo_type,
        "home_deg": slot.home_deg,
        "dispense_deg": slot.dispense_deg,
        "hold_ms": slot.hold_ms,
        "run_ms": slot.run_ms,
    }


def _int_in(value, low: int, high: int, label: str) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise VendingAdminError(f"{label} harus berupa angka") from exc
    if not low <= number <= high:
        raise VendingAdminError(f"{label} harus {low} sampai {high}")
    return number


def update_slot(
    session: Session,
    device: Device,
    slot_no: int,
    *,
    actor: str,
    ip: str | None,
    product_id: int | None,
    capacity,
    servo_type: str | None,
    home_deg,
    dispense_deg,
    hold_ms,
    run_ms,
) -> None:
    slot = _slot(session, device, slot_no)
    if servo_type not in SERVO_TYPES:
        raise VendingAdminError("Tipe servo harus positional atau continuous")
    cap = _int_in(capacity, 0, MAX_CAPACITY, "Kapasitas")
    if cap < slot.stock:
        raise VendingAdminError("Kapasitas tidak boleh lebih kecil dari stok saat ini")
    if product_id is not None:
        product = session.get(Product, product_id)
        if product is None or not product.is_active:
            raise VendingAdminError("Produk tidak aktif atau tidak ditemukan")
    before = slot_snapshot(slot)
    slot.product_id = product_id
    slot.capacity = cap
    slot.servo_type = servo_type
    slot.home_deg = _int_in(home_deg, 0, 180, "Sudut awal")
    slot.dispense_deg = _int_in(dispense_deg, 0, 180, "Sudut buang")
    slot.hold_ms = _int_in(hold_ms, 0, 5000, "Tahan (ms)")
    slot.run_ms = _int_in(run_ms, 0, 10000, "Durasi putar (ms)")
    session.flush()
    bump_catalog_version(session)
    log_admin_action(
        session,
        actor,
        "SLOT_UPDATED",
        "device",
        f"{device.device_id}#{slot_no}",
        before=before,
        after=slot_snapshot(slot),
        ip=ip,
    )


def restock(
    session: Session, device: Device, slot_no: int, add, *, actor: str, ip: str | None
) -> None:
    slot = _slot(session, device, slot_no)
    amount = _int_in(add, 1, MAX_CAPACITY, "Jumlah isi ulang")
    if slot.product_id is None:
        raise VendingAdminError("Pasang produk di slot ini sebelum isi ulang")
    if slot.stock + amount > slot.capacity:
        raise VendingAdminError(f"Melebihi kapasitas: stok {slot.stock} dari {slot.capacity}")
    before = slot_snapshot(slot)
    slot.stock += amount
    session.flush()
    bump_catalog_version(session)
    log_admin_action(
        session,
        actor,
        "SLOT_RESTOCKED",
        "device",
        f"{device.device_id}#{slot_no}",
        before=before,
        after=slot_snapshot(slot),
        ip=ip,
    )


def set_stock(
    session: Session, device: Device, slot_no: int, stock, *, actor: str, ip: str | None
) -> None:
    """Correction after a manual count: the stock is set, not added to."""
    slot = _slot(session, device, slot_no)
    value = _int_in(stock, 0, MAX_CAPACITY, "Stok")
    if value > slot.capacity:
        raise VendingAdminError(f"Stok tidak boleh melebihi kapasitas {slot.capacity}")
    before = slot_snapshot(slot)
    slot.stock = value
    session.flush()
    bump_catalog_version(session)
    log_admin_action(
        session,
        actor,
        "SLOT_STOCK_SET",
        "device",
        f"{device.device_id}#{slot_no}",
        before=before,
        after=slot_snapshot(slot),
        ip=ip,
    )


def request_sync(session: Session, device: Device, *, actor: str, ip: str | None) -> int:
    """Bump the catalog so the machine re-reads it; the WebSocket push goes out after commit."""
    version = bump_catalog_version(session)
    log_admin_action(session, actor, "VENDING_SYNC_REQUESTED", "device", device.device_id, ip=ip)
    return version


def heartbeat_info(device: Device) -> dict:
    try:
        return json.loads(device.last_heartbeat_json or "{}")
    except json.JSONDecodeError:
        return {}
