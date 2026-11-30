"""Manage Card: binding session start and cancel, card deactivate, activate, and unlock."""

from datetime import UTC, datetime

import pytest
from app import db
from app.config import get_settings
from app.main import app
from app.models import AdminUser, AuditLog, Base, Card, CardBindSession, Device, Member
from app.routers import cards as cards_router
from app.security.device_token import generate_device_token, hash_device_token
from app.security.encryption import blind_index_nik, encrypt_nik
from app.services.admin_auth import create_admin_session
from app.services.cache_version import get_member_cache_version
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

NIK = "3201123456781234"
UID = "04A1B2C3"


@pytest.fixture
def env(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'cards.db'}",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(db, "SessionLocal", factory)

    sent = {"start": [], "cancel": []}

    async def fake_start(device_pk, session_uuid, member_name, mode, timeout_s):
        sent["start"].append((device_pk, session_uuid, mode))
        return True

    async def fake_cancel(device_pk, session_uuid, reason):
        sent["cancel"].append((device_pk, session_uuid, reason))
        return True

    online = {"value": True}

    async def fake_connected(device_pk):
        return online["value"]

    monkeypatch.setattr(cards_router, "send_bind_start", fake_start)
    monkeypatch.setattr(cards_router, "send_bind_cancel", fake_cancel)
    monkeypatch.setattr(cards_router.manager, "is_connected", fake_connected)

    with factory.begin() as session:
        session.add(
            AdminUser(
                id=1,
                username="cards-admin",
                display_name="Cards Admin",
                password_hash=PasswordHasher().hash("CorrectHorseBatteryStaple!"),
                must_change_password=False,
            )
        )
        session.add(
            Member(
                id=1,
                member_code="MG-A00001",
                full_name="Siti Aminah",
                nik_enc=encrypt_nik(NIK),
                nik_idx=blind_index_nik(NIK),
                phone="081234567890",
                balance=0,
            )
        )
        session.add(
            Device(
                id=1,
                device_id="CSH-001",
                name="Cashier 1",
                type="cashier",
                reported_mode="manual",
                slot_count=0,
                token_hash=hash_device_token(generate_device_token()),
                status="ACTIVE",
            )
        )

    with TestClient(app) as client:
        yield {"client": client, "factory": factory, "sent": sent, "online": online}
    app.dependency_overrides.clear()
    engine.dispose()


def _login(env):
    client, factory = env["client"], env["factory"]
    db_session = factory()
    user = db_session.get(AdminUser, 1)
    token, _ = create_admin_session(db_session, user, "127.0.0.1", "pytest", 1440)
    db_session.commit()
    db_session.close()
    client.cookies.set(get_settings().session_cookie_name, token)


def _csrf(client) -> str:
    html = client.get("/admin/members/1/edit").text
    marker = 'name="csrf_token" value="'
    start = html.index(marker) + len(marker)
    return html[start : html.index('"', start)]


def _add_card(factory, status="ACTIVE", fail_count=0):
    with factory.begin() as session:
        card = Card(
            member_id=1,
            uid=UID,
            pin_hash="x",
            status=status,
            pin_fail_count=fail_count,
            bound_at=datetime(2026, 11, 1, tzinfo=UTC),
        )
        session.add(card)
        session.flush()
        return card.id


def test_card_page_requires_login(env):
    response = env["client"].get("/admin/members/1/card", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/admin/login"


def test_start_bind_refused_when_cashier_offline(env):
    _login(env)
    env["online"]["value"] = False
    response = env["client"].post(
        "/admin/members/1/card",
        data={"csrf_token": _csrf(env["client"]), "device_id": 1, "mode": "NEW_CARD"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "offline" in response.headers["location"]
    assert env["sent"]["start"] == []


def test_start_new_card_creates_session_and_pushes_bind_start(env):
    _login(env)
    response = env["client"].post(
        "/admin/members/1/card",
        data={"csrf_token": _csrf(env["client"]), "device_id": 1, "mode": "NEW_CARD"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith("/admin/bind-sessions/")
    with env["factory"]() as session:
        row = session.scalar(select(CardBindSession))
        assert row.mode == "NEW_CARD"
        assert row.state == "WAITING_DEVICE"
        assert row.created_by_admin_id == 1
    assert env["sent"]["start"][0][2] == "NEW_CARD"


def test_replace_without_active_card_is_refused(env):
    _login(env)
    response = env["client"].post(
        "/admin/members/1/card",
        data={"csrf_token": _csrf(env["client"]), "device_id": 1, "mode": "REPLACE_CARD"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "/card?flash=" in response.headers["location"]
    with env["factory"]() as session:
        assert session.scalar(select(CardBindSession)) is None


def test_cancel_bind_session_notifies_cashier(env):
    _login(env)
    client = env["client"]
    client.post(
        "/admin/members/1/card",
        data={"csrf_token": _csrf(client), "device_id": 1, "mode": "NEW_CARD"},
        follow_redirects=False,
    )
    with env["factory"]() as session:
        uuid = session.scalar(select(CardBindSession.session_uuid))
    response = client.post(
        f"/admin/bind-sessions/{uuid}/cancel",
        data={"csrf_token": _csrf(client)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    with env["factory"]() as session:
        assert session.scalar(select(CardBindSession.state)) == "CANCELLED"
    assert env["sent"]["cancel"] == [(1, uuid, "admin_cancel")]


def test_deactivate_requires_reason(env):
    _login(env)
    card_id = _add_card(env["factory"])
    response = env["client"].post(
        f"/admin/cards/{card_id}/status",
        data={"csrf_token": _csrf(env["client"]), "status": "INACTIVE", "reason": ""},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "/card?flash=" in response.headers["location"]
    with env["factory"]() as session:
        assert session.get(Card, card_id).status == "ACTIVE"


def test_deactivate_with_reason_bumps_cache_and_masks_uid_in_audit(env):
    _login(env)
    factory = env["factory"]
    card_id = _add_card(factory)
    before = _cache_version(factory)
    response = env["client"].post(
        f"/admin/cards/{card_id}/status",
        data={"csrf_token": _csrf(env["client"]), "status": "INACTIVE", "reason": "lost"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    with factory() as session:
        card = session.get(Card, card_id)
        assert card.status == "INACTIVE"
        assert card.deactivated_reason == "lost"
        audit = session.scalars(
            select(AuditLog).where(AuditLog.action == "CARD_STATUS_CHANGED")
        ).one()
        assert UID not in (audit.before_json or "") + (audit.after_json or "")
        assert "B2C3" in audit.before_json
    assert _cache_version(factory) > before


def test_unlock_locked_card_resets_pin_failures(env):
    _login(env)
    factory = env["factory"]
    card_id = _add_card(factory, status="LOCKED", fail_count=3)
    response = env["client"].post(
        f"/admin/cards/{card_id}/status",
        data={"csrf_token": _csrf(env["client"]), "status": "ACTIVE", "reason": ""},
        follow_redirects=False,
    )
    assert response.status_code == 303
    with factory() as session:
        card = session.get(Card, card_id)
        assert card.status == "ACTIVE"
        assert card.pin_fail_count == 0


def test_card_status_rejects_bad_csrf(env):
    _login(env)
    card_id = _add_card(env["factory"])
    response = env["client"].post(
        f"/admin/cards/{card_id}/status",
        data={"csrf_token": "salah", "status": "INACTIVE", "reason": "lost"},
    )
    assert response.status_code == 403


def _cache_version(factory) -> int:
    session = factory()
    try:
        return get_member_cache_version(session)
    finally:
        session.close()
