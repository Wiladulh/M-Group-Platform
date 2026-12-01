"""System parameters (spec §10.7): ranges, validation, persistence, audit, and config.changed push."""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.services.audit import log_admin_action
from app.services.events import ConfigChangedEvent
from app.services.settings import get_setting, set_setting


class ParameterError(ValueError):
    """Validation failure with an Indonesian message for one parameter."""


@dataclass(frozen=True)
class Param:
    key: str
    label: str
    default: object
    low: int | None = None
    high: int | None = None
    choices: tuple[str, ...] | None = None
    unit: str = ""
    help: str = ""


PARAMETERS: tuple[Param, ...] = (
    Param(
        "offline_hold_mode",
        "Mode tahan offline",
        "soft",
        choices=("soft", "hard"),
        help="soft: peringatan saja. hard: tolak bila batas offline terlampaui.",
    ),
    Param(
        "offline_txn_max", "Maks. nominal transaksi offline", 30_000, 1_000, 1_000_000, unit="Rp"
    ),
    Param("offline_card_cap", "Batas offline per kartu", 50_000, 1_000, 10_000_000, unit="Rp"),
    Param("offline_max_window_h", "Jendela offline maksimal", 24, 1, 168, unit="jam"),
    Param("offline_queue_max", "Antrean offline maksimal", 500, 10, 5_000, unit="transaksi"),
    Param(
        "topup_min",
        "Top-up minimum",
        5_000,
        1_000,
        1_000_000,
        unit="Rp",
        help="Kelipatan Rp 1.000 dan tidak boleh melebihi top-up maksimum.",
    ),
    Param("topup_max", "Top-up maksimum", 1_000_000, 1_000, 100_000_000, unit="Rp"),
    Param("device_offline_alert_s", "Alarm perangkat offline", 120, 30, 3_600, unit="detik"),
    Param("session_idle_min", "Idle sesi admin", 1_440, 5, 10_080, unit="menit"),
)
BY_KEY = {p.key: p for p in PARAMETERS}


def current_values(session: Session) -> dict[str, object]:
    return {p.key: get_setting(session, p.key, p.default) for p in PARAMETERS}


def _parse(param: Param, raw: str | None):
    value = (raw or "").strip()
    if param.choices is not None:
        if value not in param.choices:
            raise ParameterError(f"{param.label}: pilih salah satu dari {', '.join(param.choices)}")
        return value
    try:
        number = int(value)
    except ValueError as exc:
        raise ParameterError(f"{param.label}: harus berupa angka bulat") from exc
    if param.low is not None and number < param.low:
        raise ParameterError(f"{param.label}: minimal {param.low}")
    if param.high is not None and number > param.high:
        raise ParameterError(f"{param.label}: maksimal {param.high}")
    return number


def validate(raw: dict[str, str | None]) -> dict[str, object]:
    """Parse every field, then check cross-field rules. Raises ParameterError with the first problem."""
    values = {p.key: _parse(p, raw.get(p.key)) for p in PARAMETERS}
    if values["topup_min"] % 1_000 != 0:
        raise ParameterError("Top-up minimum harus kelipatan Rp 1.000")
    if values["topup_min"] > values["topup_max"]:
        raise ParameterError("Top-up minimum tidak boleh lebih besar dari maksimum")
    if values["offline_txn_max"] > values["offline_card_cap"]:
        raise ParameterError("Maks. nominal transaksi offline tidak boleh melebihi batas per kartu")
    return values


def save(session: Session, raw: dict[str, str | None], *, actor: str, ip: str | None) -> list[str]:
    """Validate and persist changed values. Returns the keys that actually changed."""
    values = validate(raw)
    before = current_values(session)
    changed = [key for key, value in values.items() if before.get(key) != value]
    for key in changed:
        set_setting(session, key, values[key])
    if changed:
        log_admin_action(
            session,
            actor,
            "PARAMETERS_UPDATED",
            "settings",
            None,
            before={k: before[k] for k in changed},
            after={k: values[k] for k in changed},
            ip=ip,
        )
        session.info.setdefault("mgt_pending_events", []).append(
            ConfigChangedEvent(keys=tuple(changed))
        )
    return changed
