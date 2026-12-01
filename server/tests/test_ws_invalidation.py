"""WebSocket pushes on card deactivation, member suspension, and device key rotation or revocation."""

import asyncio

import pytest
from app import main as app_main
from app.errors import DomainError
from app.models import Base, Card, Device, Member
from app.services import cards as cards_service
from app.services import devices_admin
from app.services.members import change_member_status
from app.ws import broadcast as broadcast_module
from app.ws.connection_manager import manager
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

UID = "04A1B2C3"
# Importing app.main registers the domain event subscribers this module depends on.
SUBSCRIBER_MODULE = app_main


@pytest.fixture
def session_factory():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    yield factory
    engine.dispose()


@pytest.fixture
def sent(monkeypatch):
    """Capture (envelope, target_device_pk, close_reason) instead of sending over a live socket."""
    calls = []

    def fake_enqueue(envelope, target_device_id_pk=None, close_reason=None):
        calls.append((envelope, target_device_id_pk, close_reason))

    monkeypatch.setattr(broadcast_module.broadcast_bus, "enqueue", fake_enqueue)
    return calls


def _seed_member_card(db):
    member = Member(member_code="MG-A00001", full_name="Alice", nik_enc="x", nik_idx="a", balance=0)
    db.add(member)
    db.flush()
    card = Card(member_id=member.id, uid=UID, pin_hash="x", status="ACTIVE")
    db.add(card)
    db.flush()
    return member, card


def _invalidations(sent):
    return [e.data["uid_list"] for e, _, _ in sent if e.type == "cache.invalidate"]


def test_deactivating_card_invalidates_its_uid(session_factory, sent):
    db = session_factory()
    _, card = _seed_member_card(db)
    cards_service.set_card_status(db, card, "INACTIVE", reason="lost")
    db.commit()
    assert _invalidations(sent) == [[UID]]
    db.close()


def test_activating_card_does_not_invalidate(session_factory, sent):
    db = session_factory()
    _, card = _seed_member_card(db)
    cards_service.set_card_status(db, card, "INACTIVE", reason="lost")
    db.commit()
    sent.clear()
    cards_service.set_card_status(db, card, "ACTIVE")
    db.commit()
    assert _invalidations(sent) == []
    db.close()


def test_rejected_card_change_sends_nothing(session_factory, sent):
    db = session_factory()
    _, card = _seed_member_card(db)
    with pytest.raises(DomainError):
        cards_service.set_card_status(db, card, "INACTIVE", reason="bukan")
    db.rollback()
    assert _invalidations(sent) == []
    db.close()


def test_suspending_member_invalidates_all_card_uids(session_factory, sent):
    db = session_factory()
    member, card = _seed_member_card(db)
    db.add(Card(member_id=member.id, uid="0AAAAAAA", pin_hash="x", status="INACTIVE"))
    db.flush()
    change_member_status(db, member, "SUSPENDED", "tes")
    db.commit()
    assert sorted(_invalidations(sent)[0]) == sorted([UID, "0AAAAAAA"])
    db.close()


def test_reactivating_member_does_not_invalidate(session_factory, sent):
    db = session_factory()
    member, _ = _seed_member_card(db)
    change_member_status(db, member, "SUSPENDED", "tes")
    db.commit()
    sent.clear()
    change_member_status(db, member, "ACTIVE", "tes")
    db.commit()
    assert _invalidations(sent) == []
    db.close()


def test_rotating_key_forces_disconnect(session_factory, sent):
    db = session_factory()
    device = Device(
        device_id="CSH-001", name="Kasir", type="cashier", token_hash="h1", status="ACTIVE"
    )
    db.add(device)
    db.flush()
    devices_admin.rotate_key(db, device, actor="tes", ip=None)
    db.commit()
    forced = [(e.type, tgt, cr) for e, tgt, cr in sent if cr is not None]
    assert forced == [("force_disconnect", device.id, "key_rotated")]
    db.close()


def test_revoking_device_forces_disconnect(session_factory, sent):
    db = session_factory()
    device = Device(
        device_id="VND-001", name="Vending", type="vending", token_hash="h2", status="ACTIVE"
    )
    db.add(device)
    db.flush()
    devices_admin.revoke(db, device, actor="tes", ip=None)
    db.commit()
    forced = [(e.type, tgt, cr) for e, tgt, cr in sent if cr is not None]
    assert forced == [("force_disconnect", device.id, "revoked")]
    db.close()


def test_kick_closes_socket_and_runs_normal_disconnect(monkeypatch):
    closed = []
    disconnected = []

    class FakeWs:
        async def close(self, code, reason):
            closed.append((code, reason))

    async def fake_disconnect(device_pk, ws=None):
        disconnected.append((device_pk, ws))

    ws = FakeWs()
    monkeypatch.setitem(manager._connections, 7, ws)
    monkeypatch.setattr(manager, "disconnect", fake_disconnect)
    asyncio.run(manager.kick(7, "revoked"))
    assert closed == [(4003, "revoked")]
    assert disconnected == [(7, ws)]


def test_kick_without_connection_is_noop(monkeypatch):
    called = []

    async def fake_disconnect(device_pk, ws=None):
        called.append(device_pk)

    monkeypatch.setattr(manager, "disconnect", fake_disconnect)
    asyncio.run(manager.kick(99, "revoked"))
    assert called == []
