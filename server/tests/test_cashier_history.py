"""Cashier top-up history, operator activity, and member balance history pagination (spec 14.7, 14.8)."""

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from app import db as app_db
from app.config import get_settings
from app.db import get_session
from app.main import app
from app.models import (
    AdminUser,
    Base,
    Device,
    Member,
    Operator,
    TopUpRequest,
    Transaction,
)
from app.services.admin_auth import create_admin_session
from app.services.cashier_views import operator_activity, topup_history
from app.services.members import member_detail_summary
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

NOW = datetime.now(UTC).replace(tzinfo=None)


@pytest.fixture
def history_app(monkeypatch) -> Iterator[tuple[TestClient, sessionmaker]]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    def override_session():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_session] = override_session
    monkeypatch.setattr(app_db, "SessionLocal", factory)
    with TestClient(app) as client:
        yield client, factory
    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture
def logged_in(history_app):
    client, factory = history_app
    db = factory()
    user = AdminUser(
        id=1,
        username="history-admin",
        display_name="History Admin",
        password_hash=PasswordHasher().hash("CorrectHorseBatteryStaple!"),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token, _ = create_admin_session(db, user, "127.0.0.1", "pytest", 1440)
    db.commit()
    db.close()
    client.cookies.set(get_settings().session_cookie_name, token)
    return client, factory


def _member(db, code="MG-A00001", name="Alice"):
    member = Member(member_code=code, full_name=name, nik_enc="x", nik_idx=code, balance=0)
    db.add(member)
    db.flush()
    return member


def _txn(db, member, uuid_, *, type_="PAYMENT", amount=1000, device=None, when=None):
    row = Transaction(
        txn_uuid=uuid_,
        member_id=member.id,
        device_id=device.id if device else None,
        type=type_,
        amount=amount,
        direction="DEBIT" if type_ == "PAYMENT" else "CREDIT",
        balance_before=0,
        balance_after=0,
        status="COMPLETED",
        source="ONLINE",
        occurred_at=when or NOW,
        performed_by_type="DEVICE",
    )
    db.add(row)
    db.flush()
    return row


def _cashier_topup(db, member, device, operator_no, amount, uuid_, when):
    txn = _txn(db, member, uuid_, type_="TOPUP", amount=amount, device=device, when=when)
    db.add(
        TopUpRequest(
            request_uuid=uuid_,
            member_id=member.id,
            amount=amount,
            status="COMPLETED",
            source="CASHIER",
            device_id=device.id,
            processed_by_type="OPERATOR",
            processed_by_id=str(operator_no),
            txn_id=txn.id,
            created_at=when,
        )
    )
    db.flush()


def test_member_history_paginates_newest_first(history_app):
    _, factory = history_app
    db = factory()
    member = _member(db)
    for index in range(5):
        _txn(db, member, f"t-{index}", when=NOW - timedelta(minutes=index))
    db.commit()

    first = member_detail_summary(db, member, page=1, per_page=2)
    assert (first["history_total"], first["history_pages"], first["history_page"]) == (5, 3, 1)
    assert [row[0].txn_uuid for row in first["history"]] == ["t-0", "t-1"]

    second = member_detail_summary(db, member, page=2, per_page=2)
    assert [row[0].txn_uuid for row in second["history"]] == ["t-2", "t-3"]

    clamped = member_detail_summary(db, member, page=99, per_page=2)
    assert clamped["history_page"] == 3
    assert [row[0].txn_uuid for row in clamped["history"]] == ["t-4"]
    db.close()


def test_member_history_empty_has_one_page(history_app):
    _, factory = history_app
    db = factory()
    member = _member(db)
    db.commit()
    summary = member_detail_summary(db, member)
    assert (summary["history_total"], summary["history_pages"], summary["history"]) == (0, 1, [])
    db.close()


def test_topup_history_and_operator_activity(history_app):
    _, factory = history_app
    db = factory()
    device = Device(
        device_id="CSH-001", name="Kasir Utama", type="cashier", token_hash="h1", status="ACTIVE"
    )
    other = Device(
        device_id="CSH-002", name="Kasir Dua", type="cashier", token_hash="h2", status="ACTIVE"
    )
    db.add_all([device, other, Operator(operator_no=1, nama="Sari", operator_pin_hash="x")])
    member = _member(db)
    db.flush()
    _cashier_topup(db, member, device, 1, 10000, "u1", NOW - timedelta(hours=2))
    _cashier_topup(db, member, device, 1, 5000, "u2", NOW - timedelta(hours=1))
    _cashier_topup(db, member, other, 1, 99000, "u3", NOW)
    db.commit()

    history = topup_history(db, device.id)
    assert [h["amount"] for h in history] == ["Rp 5.000", "Rp 10.000"]
    assert history[0]["operator"] == "1 · Sari"
    assert history[0]["member"] == "MG-A00001 · Alice"

    activity = operator_activity(db, device.id)
    assert activity == [
        {
            "operator": "1 · Sari",
            "count": 2,
            "total": "Rp 15.000",
            "last": activity[0]["last"],
        }
    ]
    assert operator_activity(db, other.id)[0]["total"] == "Rp 99.000"
    db.close()


def test_cashier_detail_page_shows_history(logged_in):
    client, factory = logged_in
    db = factory()
    device = Device(
        device_id="CSH-001", name="Kasir Utama", type="cashier", token_hash="h1", status="ACTIVE"
    )
    db.add_all([device, Operator(operator_no=7, nama="Budi", operator_pin_hash="x")])
    member = _member(db)
    db.flush()
    _cashier_topup(db, member, device, 7, 20000, "u9", NOW)
    db.commit()
    device_pk = device.id
    db.close()

    response = client.get(f"/admin/cashiers/{device_pk}")
    assert response.status_code == 200
    assert "Aktivitas operator" in response.text
    assert "7 · Budi" in response.text
    assert "Rp 20.000" in response.text


def test_member_detail_page_accepts_page_parameter(logged_in):
    client, factory = logged_in
    db = factory()
    member = _member(db)
    for index in range(55):
        _txn(db, member, f"m-{index}", when=NOW - timedelta(minutes=index))
    db.commit()
    member_pk = member.id
    db.close()

    first = client.get(f"/admin/members/{member_pk}")
    assert first.status_code == 200
    assert "Halaman 1 dari 2" in first.text
    second = client.get(f"/admin/members/{member_pk}?page=2")
    assert second.status_code == 200
    assert "Halaman 2 dari 2" in second.text
    assert re.search(r"Sebelumnya", second.text)
