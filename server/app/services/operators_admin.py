"""Cashier operator management: identity, six-digit PIN, bindings, lock and activation (spec §6.7, §14.10)."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Device, Operator, OperatorDevice
from app.security.operator_pin import hash_operator_pin
from app.services.audit import log_admin_action
from app.services.devices_admin import DeviceAdminError


def next_operator_no(session: Session) -> int:
    highest = session.scalar(select(func.max(Operator.operator_no)))
    return (highest or 0) + 1


def _clean_name(name: str | None) -> str:
    value = (name or "").strip()
    if not 1 <= len(value) <= 160:
        raise DeviceAdminError("Nama operator wajib 1-160 karakter")
    return value


def _cashiers(session: Session, device_ids: list[int]) -> list[Device]:
    if not device_ids:
        return []
    devices = session.scalars(
        select(Device).where(Device.id.in_(device_ids), Device.type == "cashier")
    ).all()
    if len(devices) != len(set(device_ids)):
        raise DeviceAdminError("Cashier yang dipilih tidak valid")
    return list(devices)


def _set_bindings(session: Session, operator: Operator, device_ids: list[int]) -> None:
    for row in session.scalars(
        select(OperatorDevice).where(OperatorDevice.operator_id == operator.id)
    ):
        session.delete(row)
    session.flush()
    for device in _cashiers(session, device_ids):
        session.add(OperatorDevice(operator_id=operator.id, device_id=device.id))


def create_operator(
    session: Session,
    *,
    actor: str,
    ip: str | None,
    name: str | None,
    pin: str | None,
    pin_confirm: str | None,
    device_ids: list[int],
) -> Operator:
    nama = _clean_name(name)
    if pin != pin_confirm:
        raise DeviceAdminError("Konfirmasi PIN tidak sama")
    try:
        pin_hash = hash_operator_pin(pin or "")
    except ValueError as exc:
        raise DeviceAdminError(str(exc)) from exc
    operator = Operator(
        operator_no=next_operator_no(session),
        nama=nama,
        operator_pin_hash=pin_hash,
        pin_fail_count=0,
        is_active=True,
    )
    session.add(operator)
    session.flush()
    _set_bindings(session, operator, device_ids)
    log_admin_action(
        session,
        actor,
        "OPERATOR_CREATED",
        "operator",
        str(operator.operator_no),
        after={"nama": nama, "cashiers": len(device_ids)},
        ip=ip,
    )
    return operator


def update_operator(
    session: Session,
    operator: Operator,
    *,
    actor: str,
    ip: str | None,
    name: str | None,
    device_ids: list[int],
) -> None:
    before = {"nama": operator.nama}
    operator.nama = _clean_name(name)
    _set_bindings(session, operator, device_ids)
    log_admin_action(
        session,
        actor,
        "OPERATOR_UPDATED",
        "operator",
        str(operator.operator_no),
        before=before,
        after={"nama": operator.nama, "cashiers": len(device_ids)},
        ip=ip,
    )


def reset_pin(
    session: Session,
    operator: Operator,
    *,
    actor: str,
    ip: str | None,
    pin: str | None,
    pin_confirm: str | None,
) -> None:
    if pin != pin_confirm:
        raise DeviceAdminError("Konfirmasi PIN tidak sama")
    try:
        operator.operator_pin_hash = hash_operator_pin(pin or "")
    except ValueError as exc:
        raise DeviceAdminError(str(exc)) from exc
    operator.pin_fail_count = 0
    operator.locked_until = None
    # The PIN itself is never written to the audit log.
    log_admin_action(
        session, actor, "OPERATOR_PIN_RESET", "operator", str(operator.operator_no), ip=ip
    )


def unlock(session: Session, operator: Operator, *, actor: str, ip: str | None) -> None:
    operator.pin_fail_count = 0
    operator.locked_until = None
    log_admin_action(
        session, actor, "OPERATOR_UNLOCKED", "operator", str(operator.operator_no), ip=ip
    )


def set_active(
    session: Session, operator: Operator, active: bool, *, actor: str, ip: str | None
) -> None:
    operator.is_active = active
    log_admin_action(
        session,
        actor,
        "OPERATOR_ACTIVATED" if active else "OPERATOR_DEACTIVATED",
        "operator",
        str(operator.operator_no),
        ip=ip,
    )


def operator_status(operator: Operator, now: datetime) -> str:
    """Status label shown in the list: Inactive, Locked, or Active."""
    if not operator.is_active:
        return "Inactive"
    if operator.locked_until is not None and _aware(operator.locked_until) > now:
        return "Locked"
    return "Active"


def _aware(value: datetime) -> datetime:
    from datetime import UTC

    return value if value.tzinfo else value.replace(tzinfo=UTC)
