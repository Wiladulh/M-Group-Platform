"""Dashboard charts, device status, alerts, and recent activity (spec §14.6)."""

from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest
from app import db as app_db
from app.config import get_settings
from app.db import get_session
from app.main import app
from app.models import AdminUser, AuditLog, Base, Device, Member, Transaction
from app.services.admin_auth import create_admin_session
from app.services.dashboard_stats import (
    alerts,
    chart_data,
    device_status,
    is_online,
    recent_activity,
    wib_day,
)
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

# 2026-12-02 03:00 UTC is 2026-12-02 10:00 WIB.
NOW = datetime(2026, 12, 2, 3, 0)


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


def _member(db: Session) -> Member:
    member = Member(
        member_code="MG-C00001",
        full_name="Citra",
        nik_enc="x",
        nik_idx="c",
        phone="0811",
        balance=0,
    )
    db.add(member)
    db.flush()
    return member


def _txn(
    db: Session,
    member: Member,
    device: Device | None,
    when: datetime,
    *,
    type_: str = "PAYMENT",
    amount: int = 1000,
    idx: int = 0,
) -> None:
    db.add(
        Transaction(
            txn_uuid=f"u-{idx}-{type_}-{when.isoformat()}",
            member_id=member.id,
            device_id=device.id if device else None,
            type=type_,
            amount=amount,
            direction="CREDIT" if type_ == "TOPUP" else "DEBIT",
            balance_before=0,
            balance_after=0,
            status="COMPLETED",
            source="ONLINE",
            occurred_at=when,
            performed_by_type="DEVICE",
        )
    )


def test_wib_day_buckets_use_local_calendar():
    # 2026-12-01 17:30 UTC is 2026-12-02 00:30 WIB.
    assert wib_day(datetime(2026, 12, 1, 17, 30)) == datetime(2026, 12, 2).date()


def test_chart_data_zero_fills_and_buckets_per_wib_day(factory):
    db = factory()
    member = _member(db)
    cashier = Device(
        device_id="CSH-001", name="Kasir", type="cashier", token_hash="a", status="ACTIVE"
    )
    db.add(cashier)
    db.flush()
    _txn(db, member, cashier, datetime(2026, 12, 1, 17, 30), amount=2000, idx=1)  # WIB today
    _txn(db, member, cashier, NOW - timedelta(days=2), amount=3000, idx=2)
    _txn(db, member, None, NOW - timedelta(days=1), type_="TOPUP", amount=50000, idx=3)
    db.commit()

    week = chart_data(db, NOW, 7)
    assert len(week["labels"]) == 7
    assert week["labels"][-1] == "2026-12-02"
    assert week["transactions"] == [0, 0, 0, 0, 1, 0, 1]
    assert week["transaction_value"][-1] == 2000
    assert week["topup_value"][-2] == 50000
    assert week["devices"] == [{"name": "Kasir", "count": 2}]
    assert week["empty"] is False

    month = chart_data(db, NOW, 30)
    assert len(month["labels"]) == 30
    assert sum(month["transactions"]) == 2
    db.close()


def test_chart_data_empty_and_invalid_window(factory):
    db = factory()
    data = chart_data(db, NOW, 999)
    db.close()
    assert data["days"] == 7
    assert data["empty"] is True
    assert data["devices"] == []


def test_online_needs_ws_and_recent_ping():
    base = Device(device_id="VND-1", name="V", type="vending", token_hash="h", status="ACTIVE")
    base.ws_connected = True
    base.last_seen_at = NOW - timedelta(seconds=10)
    assert is_online(base, NOW)
    base.last_seen_at = NOW - timedelta(seconds=60)
    assert not is_online(base, NOW)
    base.last_seen_at = NOW - timedelta(seconds=5)
    base.ws_connected = False
    assert not is_online(base, NOW)


def test_device_status_marks_long_offline_and_revoked(factory):
    db = factory()
    db.add_all(
        [
            Device(device_id="CSH-1", name="Lama", type="cashier", token_hash="a", status="ACTIVE"),
            Device(
                device_id="CSH-2", name="Dicabut", type="cashier", token_hash="b", status="REVOKED"
            ),
        ]
    )
    db.commit()
    rows = {row["device_id"]: row for row in device_status(db, NOW)}
    db.close()
    assert rows["CSH-1"]["offline_long"] is True
    assert rows["CSH-1"]["online"] is False
    assert rows["CSH-2"]["revoked"] is True
    assert rows["CSH-2"]["offline_long"] is False


def test_alerts_hidden_when_zero_and_show_offline_devices(factory):
    db = factory()
    assert alerts(db, NOW) == []
    db.add(Device(device_id="VND-9", name="Sepi", type="vending", token_hash="c", status="ACTIVE"))
    db.commit()
    result = alerts(db, NOW)
    db.close()
    assert [item["label"] for item in result] == ["Perangkat offline lama"]
    assert result[0]["count"] == 1


def test_recent_activity_combines_transactions_and_audit(factory):
    db = factory()
    member = _member(db)
    device = Device(
        device_id="CSH-7", name="Kasir Tujuh", type="cashier", token_hash="d", status="ACTIVE"
    )
    db.add(device)
    db.flush()
    _txn(db, member, device, NOW - timedelta(hours=1), amount=4000, idx=7)
    db.add(
        AuditLog(
            actor_type="ADMIN",
            actor_id="1",
            action="MEMBER_CREATED",
            entity="member",
            entity_id=str(member.id),
            created_at=NOW - timedelta(minutes=5),
        )
    )
    db.commit()
    items = recent_activity(db)
    db.close()
    assert [item["type"] for item in items] == ["Member registration", "Payment"]
    assert items[1]["amount"] == 4000
    assert items[1]["device"] == "Kasir Tujuh"


@pytest.fixture
def admin_client(factory, monkeypatch):
    def override_session():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_session] = override_session
    db = factory()
    user = AdminUser(
        id=1,
        username="chart-admin",
        display_name="Chart Admin",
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


def test_chart_endpoint_returns_series(admin_client):
    body = admin_client.get("/admin/dashboard/charts?days=30").json()
    assert body["days"] == 30
    assert len(body["transactions"]) == 30
    assert {"transaction_value", "topup_value", "devices", "empty"} <= body.keys()


def test_partials_render_expected_sections(admin_client):
    cards = admin_client.get("/admin/dashboard/cards")
    assert cards.status_code == 200
    assert "Total Members" in cards.text
    devices = admin_client.get("/admin/dashboard/devices")
    assert devices.status_code == 200
    assert "Device" in devices.text
    assert admin_client.get("/admin/dashboard/alerts").status_code == 200
    activity = admin_client.get("/admin/dashboard/activity")
    assert activity.status_code == 200
    assert "Belum ada aktivitas" in activity.text


def test_dashboard_page_includes_polling_and_charts(admin_client):
    page = admin_client.get("/admin?days=30").text
    assert 'hx-get="/admin/dashboard/cards"' in page
    assert 'hx-trigger="every 10s"' in page
    assert "/static/vendor/chart.umd.js" in page
    assert "chart-count" in page
