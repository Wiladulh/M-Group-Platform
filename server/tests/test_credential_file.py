"""Unit tests for the P-01 credential file builder (no HTTP, no database)."""

import base64
from datetime import UTC, datetime

from app.config import Settings
from app.services.credential_file import (
    build_credential_file,
    credential_filename,
    resolve_server_urls,
)


def _settings(**overrides) -> Settings:
    base = {"data_key": base64.b64encode(bytes(range(1, 33))).decode()}
    base.update(overrides)
    return Settings(**base)


def test_filename_uses_device_id():
    assert credential_filename("CSH-001") == "mgroup-CSH-001.json"


def test_request_base_url_is_used_when_no_public_url_is_set():
    primary, fallback = resolve_server_urls(_settings(), "http://192.168.1.10:8000/")
    assert primary == "http://192.168.1.10:8000"
    assert fallback == ""


def test_configured_public_url_wins_over_request_url():
    settings = _settings(
        public_server_url="https://api.contoh.com ",
        public_server_url_fallback="http://192.168.1.10:8000",
    )
    primary, fallback = resolve_server_urls(settings, "http://testserver")
    assert primary == "https://api.contoh.com"
    assert fallback == "http://192.168.1.10:8000"


def test_build_matches_p01_layout_and_utc_timestamp():
    now = datetime(2026, 12, 10, 19, 0, tzinfo=UTC)
    doc = build_credential_file(
        device_type="vending",
        device_id="VND-002",
        device_key="k" * 43,
        server_url="https://api.contoh.com",
        server_url_fallback="",
        now=now,
    )
    assert doc == {
        "schema_version": 1,
        "device_type": "vending",
        "device_id": "VND-002",
        "device_key": "k" * 43,
        "server_url": "https://api.contoh.com",
        "server_url_fallback": "",
        "created_at": "2026-12-10T19:00:00Z",
    }
