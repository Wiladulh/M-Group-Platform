"""WebSocket hello reports the chip MAC (spec §13): bind on first hello, reject changes."""

from collections.abc import Iterator

import pytest
from app import db as app_db
from app.main import app
from app.models import Base, Device
from app.security.device_token import generate_device_token, hash_device_token
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketDisconnect


@pytest.fixture
def world(monkeypatch) -> Iterator[tuple[sessionmaker, dict[str, str]]]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(app_db, "SessionLocal", factory)
    tokens = {}
    db = factory()
    for device_id in ("CSH-H1", "CSH-H2"):
        token = generate_device_token()
        tokens[device_id] = token
        db.add(
            Device(
                device_id=device_id,
                name=device_id,
                type="cashier",
                token_hash=hash_device_token(token),
                status="ACTIVE",
            )
        )
    db.commit()
    db.close()
    yield factory, tokens
    engine.dispose()


def _hello(device_id: str, token: str, mac: str | None) -> dict:
    data = {"device_id": device_id, "token": token, "fw_version": "1.0.0", "mode": "manual"}
    if mac is not None:
        data["hw_mac"] = mac
    return {"v": 1, "id": "hello-1", "type": "hello", "ts": 0, "data": data}


def test_first_hello_binds_mac_in_uppercase(world):
    factory, tokens = world
    with TestClient(app).websocket_connect("/ws/device") as ws:
        ws.send_json(_hello("CSH-H1", tokens["CSH-H1"], "aa:bb:cc:dd:ee:01"))
        assert ws.receive_json()["type"] == "hello_ok"
    db = factory()
    device = db.query(Device).filter_by(device_id="CSH-H1").one()
    assert device.hw_mac == "AA:BB:CC:DD:EE:01"
    db.close()


def test_hello_with_different_mac_is_rejected(world):
    factory, tokens = world
    with TestClient(app).websocket_connect("/ws/device") as ws:
        ws.send_json(_hello("CSH-H1", tokens["CSH-H1"], "AA:BB:CC:DD:EE:01"))
        ws.receive_json()
    with TestClient(app).websocket_connect("/ws/device") as ws:
        ws.send_json(_hello("CSH-H1", tokens["CSH-H1"], "AA:BB:CC:DD:EE:99"))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == 4003
    assert exc.value.reason == "HARDWARE_MISMATCH"
    db = factory()
    assert db.query(Device).filter_by(device_id="CSH-H1").one().hw_mac == "AA:BB:CC:DD:EE:01"
    db.close()


def test_mac_already_bound_to_other_device_is_rejected(world):
    _, tokens = world
    with TestClient(app).websocket_connect("/ws/device") as ws:
        ws.send_json(_hello("CSH-H1", tokens["CSH-H1"], "AA:BB:CC:DD:EE:02"))
        ws.receive_json()
    with TestClient(app).websocket_connect("/ws/device") as ws:
        ws.send_json(_hello("CSH-H2", tokens["CSH-H2"], "AA:BB:CC:DD:EE:02"))
        with pytest.raises(WebSocketDisconnect) as exc:
            ws.receive_json()
    assert exc.value.code == 4003
    assert exc.value.reason == "HARDWARE_ALREADY_BOUND"


def test_hello_without_mac_is_accepted_and_keeps_binding(world):
    factory, tokens = world
    with TestClient(app).websocket_connect("/ws/device") as ws:
        ws.send_json(_hello("CSH-H1", tokens["CSH-H1"], "AA:BB:CC:DD:EE:03"))
        ws.receive_json()
    with TestClient(app).websocket_connect("/ws/device") as ws:
        ws.send_json(_hello("CSH-H1", tokens["CSH-H1"], None))
        assert ws.receive_json()["type"] == "hello_ok"
    db = factory()
    assert db.query(Device).filter_by(device_id="CSH-H1").one().hw_mac == "AA:BB:CC:DD:EE:03"
    db.close()
