"""System Information page data (spec §14.13). Read-only; every value comes from live state."""

import json
import os
import shutil
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Device
from app.services.parameters import current_values
from app.services.task_status import snapshot as task_snapshot
from app.ws.connection_manager import manager

WIB = timedelta(hours=7)
STARTED_AT = datetime.now(UTC)
SERVER_ROOT = Path(__file__).resolve().parents[2]


def app_version() -> str:
    try:
        data = tomllib.loads((SERVER_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        return str(data["project"]["version"])
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return "-"


def _schema_version(session: Session) -> str:
    try:
        return str(session.scalar(text("SELECT version_num FROM alembic_version")) or "-")
    except Exception:  # noqa: BLE001 - table absent on a fresh database
        session.rollback()
        return "-"


def _db_file(database_url: str) -> Path | None:
    prefix = "sqlite:///"
    if database_url.startswith(prefix):
        return Path(database_url[len(prefix) :])
    return None


def _size_text(num_bytes: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if num_bytes < 1024 or unit == "GB":
            return f"{num_bytes:.1f} {unit}" if unit != "B" else f"{num_bytes} B"
        num_bytes /= 1024
    return f"{num_bytes:.1f} GB"


def _device_summary(session: Session) -> dict:
    out = {}
    for device_type in ("cashier", "vending"):
        active = (
            session.scalar(
                select(func.count(Device.id)).where(
                    Device.type == device_type, Device.status == "ACTIVE"
                )
            )
            or 0
        )
        online = (
            session.scalar(
                select(func.count(Device.id)).where(
                    Device.type == device_type,
                    Device.status == "ACTIVE",
                    Device.ws_connected.is_(True),
                )
            )
            or 0
        )
        out[device_type] = {"active": active, "online": online}
    return out


def _last_backup() -> dict | None:
    folder = Path(os.environ.get("BACKUP_DIR", "./backups"))
    marker = folder / "last_backup.json"
    try:
        return json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def gather(session: Session) -> dict:
    settings = get_settings()
    now = datetime.now(UTC)
    db_ok = True
    try:
        session.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001 - reported as a status, not raised
        db_ok = False
        session.rollback()
    db_path = _db_file(settings.database_url)
    db_size = db_path.stat().st_size if db_path and db_path.is_file() else None
    free_bytes = shutil.disk_usage(SERVER_ROOT).free
    uptime = now - STARTED_AT
    return {
        "system_name": "M-Group Platform",
        "app_version": app_version(),
        "api_version": "v1",
        "schema_version": _schema_version(session),
        "server_time_utc": now.strftime("%Y-%m-%d %H:%M:%S"),
        "server_time_wib": (now + WIB).strftime("%Y-%m-%d %H:%M:%S") + " WIB",
        "uptime": f"{uptime.days} hari {uptime.seconds // 3600} jam {(uptime.seconds // 60) % 60} menit",
        "db_ok": db_ok,
        "db_size": _size_text(db_size) if db_size is not None else "-",
        "ws_connections": len(manager.connected_devices()),
        "tasks": task_snapshot(),
        "free_disk": _size_text(free_bytes),
        "devices": _device_summary(session),
        "offline_params": {
            k: v
            for k, v in current_values(session).items()
            if k.startswith("offline_") or k == "device_offline_alert_s"
        },
        "last_backup": _last_backup(),
    }
