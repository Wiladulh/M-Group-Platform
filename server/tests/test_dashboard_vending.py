"""Dashboard Most Used Vending panel (spec §14.6): ranking, window, and period switch."""

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from app import db as app_db
from app.config import get_settings
from app.db import get_session
from app.main import app
from app.models import AdminUser, Base, Device, Member, Transaction
from app.services.admin_auth import create_admin_session
from app.services.dashboard_stats import most_used_vending, normalize_days
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

NOW = datetime.now(UTC).replace(tzinfo=None)


@pytest.fixture
def factory(monkeypatch) -> Iterator[sessionmaker]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    maker = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(app_db, "SessionLocal", maker)
    yield maker
    engine.dispose()


def _txn(
    db: Session,
    member: Member,
    device: Device,
    idx: int,
    *,
    days_ago: float = 1,
    type_: str = "PAYMENT",
    status: str = "COMPLETED",
    amount: int = 4000,
) -> None:
    db.add(
        Transaction(
            txn_uuid=f"txn-{device.device_id}-{idx}",
            member_id=member.id,
            device_id=device.id,
            type=type_,
            amount=amount,
            direction="DEBIT",
            balance_before=10000,
            balance_after=10000 - amount,
            status=status,
            source="ONLINE",
            occurred_at=NOW - timedelta(days=days_ago),
            performed_by_type="DEVICE",
        )
    )


def _seed(maker: sessionmaker) -> None:
    db = maker()
    member = Member(
        member_code="MG-D00001",
        full_name="Dina",
        nik_enc="x",
        nik_idx="d",
        phone="0811",
        balance=99999,
    )
    lobi = Device(
        device_id="VND-LOBI",
        name="Vending Lobi",
        type="vending",
        token_hash="a",
        status="ACTIVE",
        location="Lobi",
    )
    gudang = Device(
        device_id="VND-GDG", name="Vending Gudang", type="vending", token_hash="b", status="ACTIVE"
    )
    kasir = Device(
        device_id="CSH-001", name="Kasir", type="cashier", token_hash="c", status="ACTIVE"
    )
    db.add_all([member, lobi, gudang, kasir])
    db.flush()
    for i in range(3):
        _txn(db, member, lobi, i)
    _txn(db, member, gudang, 0)
    _txn(db, member, gudang, 1, status="REVERSED")
    _txn(db, member, gudang, 2, days_ago=10)
    _txn(db, member, kasir, 0)
    _txn(db, member, kasir, 1, type_="TOPUP")
    db.commit()
    db.close()


def test_ranks_successful_vending_purchases_only(factory):
    _seed(factory)
    db = factory()
    rows = most_used_vending(db, NOW, 7)
    db.close()
    assert [r["device_id"] for r in rows] == ["VND-LOBI", "VND-GDG"]
    assert [r["transactions"] for r in rows] == [3, 1]
    assert rows[0]["location"] == "Lobi"
    assert rows[1]["location"] == "—"
    assert rows[0]["amount"] == 12000
    assert [r["rank"] for r in rows] == [1, 2]


def test_thirty_day_window_includes_older_purchases(factory):
    _seed(factory)
    db = factory()
    rows = most_used_vending(db, NOW, 30)
    db.close()
    gudang = next(r for r in rows if r["device_id"] == "VND-GDG")
    assert gudang["transactions"] == 2


def test_unsupported_window_falls_back_to_seven_days():
    assert normalize_days(7) == 7
    assert normalize_days(30) == 30
    assert normalize_days(90) == 7
    assert normalize_days(None) == 7


@pytest.fixture
def admin_client(factory, monkeypatch):
    monkeypatch.setattr(app_db, "SessionLocal", factory)

    def override_session():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_session] = override_session
    _seed(factory)
    db = factory()
    user = AdminUser(
        id=1,
        username="dash-admin",
        display_name="Dash Admin",
        password_hash=PasswordHasher().hash("CorrectHorseBatteryStaple!"),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token, _ = create_admin_session(db, user, "127.0.0.1", "pytest", 1440)
    db.commit()
    db.close()
    with TestClient(app) as client:
        client.cookies.set(get_settings().session_cookie_name, token)
        yield client
    app.dependency_overrides.clear()


def test_dashboard_shows_panel_and_switches_period(admin_client):
    page = admin_client.get("/admin").text
    assert "Most Used Vending" in page
    assert "Vending Lobi" in page
    assert re.search(r'aria-current="page"[^>]*>7 hari', page) or "7 hari</a>" in page

    thirty = admin_client.get("/admin?days=30").text
    assert (
        'href="/admin?days=30" class="rounded-md border px-3 py-1 text-sm border-slate-900'
        in thirty
    )
    assert "30 hari terakhir" in thirty

    fallback = admin_client.get("/admin?days=999").text
    assert "7 hari terakhir" in fallback
