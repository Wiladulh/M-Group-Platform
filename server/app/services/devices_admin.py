"""Admin device registration, key rotation, edit, and revoke (spec §3, §14.10)."""

import json
import re
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Device, VendingSlot
from app.security.device_token import generate_device_token, hash_device_token
from app.services.audit import log_admin_action
from app.services.events import ForceDisconnectEvent

CASHIER_MODES = ("manual", "scanner")
DEVICE_ID_PATTERN = re.compile(r"^(CSH|VND)-(\d{3,})$")
PREFIX = {"cashier": "CSH", "vending": "VND"}


class DeviceAdminError(ValueError):
    """Raised with a user-facing Indonesian message for invalid admin input."""


@dataclass
class IssuedDevice:
    device: Device
    device_key: str  # shown once; only its hash is stored


def next_device_id(session: Session, device_type: str) -> str:
    """Sequential ID per type. Devices are revoked, never deleted, so IDs are never reused."""
    prefix = PREFIX[device_type]
    highest = 0
    for (device_id,) in session.execute(
        select(Device.device_id).where(Device.device_id.like(f"{prefix}-%"))
    ):
        match = DEVICE_ID_PATTERN.match(device_id)
        if match:
            highest = max(highest, int(match.group(2)))
    return f"{prefix}-{highest + 1:03d}"


def _clean_name(name: str | None) -> str:
    value = (name or "").strip()
    if not 1 <= len(value) <= 120:
        raise DeviceAdminError("Nama perangkat wajib 1-120 karakter")
    return value


def _clean_location(location: str | None) -> str | None:
    value = (location or "").strip()
    if len(value) > 200:
        raise DeviceAdminError("Lokasi maksimal 200 karakter")
    return value or None


def _config(offline_enabled: bool) -> str:
    return json.dumps({"offline_enabled": offline_enabled}, separators=(",", ":"))


def create_cashier(
    session: Session,
    *,
    actor: str,
    ip: str | None,
    name: str | None,
    location: str | None,
    mode: str | None,
    offline_enabled: bool = True,
) -> IssuedDevice:
    """Register a Cashier and return its one-time device key."""
    if mode not in CASHIER_MODES:
        raise DeviceAdminError("Mode cashier harus manual atau scanner")
    device_key = generate_device_token()
    device = Device(
        device_id=next_device_id(session, "cashier"),
        name=_clean_name(name),
        type="cashier",
        location=_clean_location(location),
        reported_mode=mode,
        token_hash=hash_device_token(device_key),
        status="ACTIVE",
        slot_count=0,
        config_json=_config(offline_enabled),
    )
    session.add(device)
    session.flush()
    log_admin_action(
        session,
        actor,
        "DEVICE_CREATED",
        "device",
        device.device_id,
        after={"type": "cashier", "mode": mode, "name": device.name},
        ip=ip,
    )
    return IssuedDevice(device=device, device_key=device_key)


def update_cashier(
    session: Session,
    device: Device,
    *,
    actor: str,
    ip: str | None,
    name: str | None,
    location: str | None,
    mode: str | None,
    offline_enabled: bool,
) -> None:
    if mode not in CASHIER_MODES:
        raise DeviceAdminError("Mode cashier harus manual atau scanner")
    before = {"name": device.name, "location": device.location, "mode": device.reported_mode}
    device.name = _clean_name(name)
    device.location = _clean_location(location)
    device.reported_mode = mode
    device.config_json = _config(offline_enabled)
    log_admin_action(
        session,
        actor,
        "DEVICE_UPDATED",
        "device",
        device.device_id,
        before=before,
        after={"name": device.name, "location": device.location, "mode": mode},
        ip=ip,
    )


def rotate_key(session: Session, device: Device, *, actor: str, ip: str | None) -> str:
    """Replace the device key. The old key stops working on the next request."""
    if device.status != "ACTIVE":
        raise DeviceAdminError("Perangkat yang dicabut tidak bisa diganti kuncinya")
    device_key = generate_device_token()
    device.token_hash = hash_device_token(device_key)
    log_admin_action(session, actor, "DEVICE_KEY_ROTATED", "device", device.device_id, ip=ip)
    session.info.setdefault("mgt_pending_events", []).append(
        ForceDisconnectEvent(device_id_pk=device.id, reason="key_rotated")
    )
    return device_key


def revoke(session: Session, device: Device, *, actor: str, ip: str | None) -> None:
    """Revoke a device. Its key is refused from then on; the row and history stay."""
    if device.status == "REVOKED":
        return
    device.status = "REVOKED"
    device.ws_connected = False
    log_admin_action(session, actor, "DEVICE_REVOKED", "device", device.device_id, ip=ip)
    session.info.setdefault("mgt_pending_events", []).append(
        ForceDisconnectEvent(device_id_pk=device.id, reason="revoked")
    )


def ensure_vending_slots(session: Session, device: Device, slot_count: int) -> None:
    """Create empty slot rows 1..slot_count for a vending device if they are missing."""
    existing = set(
        session.scalars(select(VendingSlot.slot_no).where(VendingSlot.device_id == device.id))
    )
    for slot_no in range(1, slot_count + 1):
        if slot_no not in existing:
            session.add(VendingSlot(device_id=device.id, slot_no=slot_no, stock=0, capacity=0))
