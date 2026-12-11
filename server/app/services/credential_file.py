"""Berkas kredensial perangkat (P-01).

Berkas dibuat dari Device Key yang baru saja dibuat dan dikembalikan ke browser
admin sekali saja. Server tidak menyimpan isi berkas dan tidak mencatatnya.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import Request

from ..config import Settings, get_settings

CREDENTIAL_SCHEMA_VERSION = 1


def credential_filename(device_id: str) -> str:
    """Return the download name, e.g. ``mgroup-CSH-001.json``."""
    return f"mgroup-{device_id}.json"


def resolve_server_urls(settings: Settings, request_base_url: str) -> tuple[str, str]:
    """Return ``(server_url, server_url_fallback)`` for the file.

    Uses the configured public URL when set; otherwise the address the admin
    used to reach this WebUI.
    """
    primary = settings.public_server_url.strip() or request_base_url.rstrip("/")
    return primary, settings.public_server_url_fallback.strip()


def build_credential_file(
    *,
    device_type: str,
    device_id: str,
    device_key: str,
    server_url: str,
    server_url_fallback: str,
    now: datetime | None = None,
) -> dict:
    """Return the JSON document described in P-01 section A2."""
    stamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "schema_version": CREDENTIAL_SCHEMA_VERSION,
        "device_type": device_type,
        "device_id": device_id,
        "device_key": device_key,
        "server_url": server_url,
        "server_url_fallback": server_url_fallback,
        "created_at": stamp,
    }


def credential_for_response(
    request: Request, device_type: str, device_id: str, device_key: str
) -> dict:
    """Build the file for the key page that is about to be rendered."""
    server_url, fallback = resolve_server_urls(get_settings(), str(request.base_url))
    return build_credential_file(
        device_type=device_type,
        device_id=device_id,
        device_key=device_key,
        server_url=server_url,
        server_url_fallback=fallback,
    )
