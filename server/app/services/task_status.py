"""Last-tick registry for background loops, shown in System Information (spec §14.13)."""

from datetime import UTC, datetime
from threading import Lock

_LOCK = Lock()
_LAST_TICK: dict[str, datetime] = {}
TASKS = (
    ("binding_expiry", "Kedaluwarsa sesi binding"),
    ("pending_dispense", "Auto-refund PENDING_DISPENSE"),
    ("offline_monitor", "Monitor perangkat offline"),
    ("admin_session_monitor", "Monitor sesi admin"),
)


def mark(name: str) -> None:
    """Record that a loop finished one cycle. Called from each loop, never from request code."""
    with _LOCK:
        _LAST_TICK[name] = datetime.now(UTC)


def snapshot() -> list[dict]:
    with _LOCK:
        ticks = dict(_LAST_TICK)
    return [{"name": name, "label": label, "last_tick": ticks.get(name)} for name, label in TASKS]
