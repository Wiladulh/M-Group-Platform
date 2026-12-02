"""Hardware identity: the chip MAC binds on first heartbeat and never changes (rebuild-v2 identity rule)."""

import pytest
from app.errors import DomainError
from app.models import Base, Device
from app.schemas.device_heartbeat import DeviceHeartbeatRequest
from app.services.device_heartbeat import record_heartbeat
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

MAC_A = "24:6F:28:AA:BB:01"
MAC_B = "24:6F:28:AA:BB:02"


@pytest.fixture
def factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def _device(session, device_id, mac=None):
    device = Device(
        device_id=device_id,
        name=device_id,
        type="cashier",
        token_hash=device_id.ljust(64, "x"),
        status="ACTIVE",
        hw_mac=mac,
    )
    session.add(device)
    session.flush()
    return device


def _beat(mac=None):
    return DeviceHeartbeatRequest(fw_version="1.0.0", hw_mac=mac, uptime=1, free_heap=1000)


def test_first_heartbeat_binds_mac_in_upper_case(factory):
    with factory() as session:
        device = _device(session, "CSH-001")
        record_heartbeat(session, device.id, "cashier", _beat(MAC_A.lower()))
        session.commit()
        assert device.hw_mac == MAC_A


def test_same_mac_again_is_accepted(factory):
    with factory() as session:
        device = _device(session, "CSH-001", MAC_A)
        record_heartbeat(session, device.id, "cashier", _beat(MAC_A))
        assert device.hw_mac == MAC_A


def test_different_mac_is_rejected_and_never_overwritten(factory):
    with factory() as session:
        device = _device(session, "CSH-001", MAC_A)
        with pytest.raises(DomainError) as info:
            record_heartbeat(session, device.id, "cashier", _beat(MAC_B))
        assert info.value.code == "HARDWARE_MISMATCH"
        assert device.hw_mac == MAC_A


def test_mac_already_used_by_other_device_is_rejected(factory):
    with factory() as session:
        _device(session, "CSH-001", MAC_A)
        new = _device(session, "CSH-002")
        with pytest.raises(DomainError) as info:
            record_heartbeat(session, new.id, "cashier", _beat(MAC_A))
        assert info.value.code == "HARDWARE_ALREADY_BOUND"
        assert new.hw_mac is None


def test_heartbeat_without_mac_keeps_existing_binding(factory):
    with factory() as session:
        device = _device(session, "CSH-001", MAC_A)
        record_heartbeat(session, device.id, "cashier", _beat(None))
        assert device.hw_mac == MAC_A


def test_database_index_blocks_duplicate_mac(factory):
    with factory() as session:
        _device(session, "CSH-001", MAC_A)
        session.commit()
    with factory() as session:
        session.add(
            Device(
                device_id="VND-001",
                name="VND-001",
                type="vending",
                token_hash="y" * 64,
                status="ACTIVE",
                hw_mac=MAC_A,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
