"""Persist device heartbeats and decide whether a Vending unit must resync its catalog."""

import json
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.errors import DomainError
from app.models import CatalogMeta, Device
from app.schemas.device_heartbeat import DeviceHeartbeatRequest, DeviceHeartbeatResponse


def bind_hardware(session: Session, device: Device, raw_mac: str | None) -> None:
    """Bind the device's physical identity (chip MAC) on first report; reject any change.

    The MAC is the canonical hardware identity. It is set once, must be unique across
    devices, and is never overwritten. Authentication still uses the device key only.
    """
    if not raw_mac:
        return
    mac = raw_mac.strip().upper()
    if device.hw_mac is None:
        taken = session.scalar(
            select(Device.id).where(Device.hw_mac == mac, Device.id != device.id)
        )
        if taken is not None:
            raise DomainError(
                "MAC perangkat sudah terikat ke perangkat lain",
                code="HARDWARE_ALREADY_BOUND",
                status_code=409,
            )
        device.hw_mac = mac
    elif device.hw_mac != mac:
        raise DomainError(
            "MAC perangkat tidak cocok dengan perangkat yang terdaftar",
            code="HARDWARE_MISMATCH",
            status_code=409,
        )


def record_heartbeat(
    session: Session,
    device_pk: int,
    device_type: str,
    payload: DeviceHeartbeatRequest,
) -> DeviceHeartbeatResponse:
    """Store the latest heartbeat and return the server catalog state.

    Presence (last_seen_at) is already refreshed by the device auth dependency.
    """
    now = datetime.now(UTC)
    device = session.get(Device, device_pk)
    if device is not None:
        bind_hardware(session, device, payload.hw_mac)
        device.fw_version = payload.fw_version
        stored = payload.model_dump(exclude_none=True)
        stored["received_at_utc"] = now.isoformat().replace("+00:00", "Z")
        device.last_heartbeat_json = json.dumps(stored, separators=(",", ":"))

    server_version: int | None = None
    sync_required = False
    if device_type == "vending":
        catalog = session.scalar(select(CatalogMeta).where(CatalogMeta.id == 1))
        server_version = catalog.version if catalog else 0
        sync_required = payload.catalog_version != server_version

    return DeviceHeartbeatResponse(
        server_time_utc=now.isoformat().replace("+00:00", "Z"),
        catalog_version=server_version,
        sync_required=sync_required,
    )
