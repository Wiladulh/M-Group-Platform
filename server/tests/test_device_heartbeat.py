"""POST /api/v1/device/heartbeat: auth, validation, storage, and catalog sync flag."""

import json

from app import db
from app.main import app
from app.models import Base, CatalogMeta, Device
from app.security.device_token import generate_device_token, hash_device_token
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker


def _setup(tmp_path, monkeypatch, device_type="cashier", catalog_version=None):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'hb.db'}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(db, "SessionLocal", factory)
    token = generate_device_token()
    with factory.begin() as session:
        session.add(
            Device(
                device_id="VND-001" if device_type == "vending" else "CSH-001",
                name="Unit",
                type=device_type,
                reported_mode="vending" if device_type == "vending" else "manual",
                slot_count=5 if device_type == "vending" else 0,
                token_hash=hash_device_token(token),
                status="ACTIVE",
            )
        )
        if catalog_version is not None:
            session.add(CatalogMeta(id=1, version=catalog_version))
    return engine, factory, token


def _headers(token, device_type="cashier"):
    device_id = "VND-001" if device_type == "vending" else "CSH-001"
    return {"Authorization": f"Bearer {token}", "X-Device-Id": device_id}


def _body(**overrides):
    body = {
        "fw_version": "1.0.0",
        "hw_mac": "AA:BB:CC:DD:EE:FF",
        "mode": "manual",
        "uptime": 120,
        "rssi": -60,
        "free_heap": 150000,
        "queue_len": 0,
        "reconnect_count": 1,
    }
    body.update(overrides)
    return body


def test_heartbeat_requires_device_token(tmp_path, monkeypatch):
    engine, _factory, _token = _setup(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            response = client.post("/api/v1/device/heartbeat", json=_body())
        assert response.status_code == 401
    finally:
        engine.dispose()


def test_heartbeat_stores_payload_and_updates_firmware(tmp_path, monkeypatch):
    engine, factory, token = _setup(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/device/heartbeat", json=_body(), headers=_headers(token)
            )
        assert response.status_code == 200
        assert response.json()["ok"] is True
        assert response.json()["sync_required"] is False
        with factory() as session:
            device = session.scalar(select(Device).where(Device.device_id == "CSH-001"))
            assert device.fw_version == "1.0.0"
            stored = json.loads(device.last_heartbeat_json)
            assert stored["uptime"] == 120
            assert stored["hw_mac"] == "AA:BB:CC:DD:EE:FF"
            assert "received_at_utc" in stored
    finally:
        engine.dispose()


def test_heartbeat_rejects_invalid_values(tmp_path, monkeypatch):
    engine, _factory, token = _setup(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            negative = client.post(
                "/api/v1/device/heartbeat",
                json=_body(uptime=-1),
                headers=_headers(token),
            )
            bad_mode = client.post(
                "/api/v1/device/heartbeat",
                json=_body(mode="turbo"),
                headers=_headers(token),
            )
            bad_rssi = client.post(
                "/api/v1/device/heartbeat",
                json=_body(rssi=5),
                headers=_headers(token),
            )
        assert negative.status_code == 400
        assert bad_mode.status_code == 400
        assert bad_rssi.status_code == 400
    finally:
        engine.dispose()


def test_heartbeat_ignores_unknown_fields(tmp_path, monkeypatch):
    engine, _factory, token = _setup(tmp_path, monkeypatch)
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/device/heartbeat",
                json=_body(future_field="ok"),
                headers=_headers(token),
            )
        assert response.status_code == 200
    finally:
        engine.dispose()


def test_vending_reports_sync_required_when_catalog_differs(tmp_path, monkeypatch):
    engine, _factory, token = _setup(
        tmp_path, monkeypatch, device_type="vending", catalog_version=7
    )
    try:
        with TestClient(app) as client:
            stale = client.post(
                "/api/v1/device/heartbeat",
                json=_body(mode="vending", catalog_version=6, images_ok=4, images_total=5),
                headers=_headers(token, "vending"),
            )
            current = client.post(
                "/api/v1/device/heartbeat",
                json=_body(mode="vending", catalog_version=7),
                headers=_headers(token, "vending"),
            )
        assert stale.json()["sync_required"] is True
        assert stale.json()["catalog_version"] == 7
        assert current.json()["sync_required"] is False
    finally:
        engine.dispose()
