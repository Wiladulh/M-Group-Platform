"""Admin Settings: parameters (validation, persistence, wiring), system information, audit log (spec §10.7, §14.13)."""

import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from app import db as app_db
from app.config import get_settings
from app.db import get_session
from app.main import app
from app.models import AdminSession, AdminUser, AuditLog, Base, Device
from app.security.device_token import generate_device_token, hash_device_token
from app.services import audit_view
from app.services.admin_auth import create_admin_session
from app.services.parameters import ParameterError, validate
from app.services.settings import get_setting, set_setting
from app.services.task_status import mark, snapshot
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


@pytest.fixture
def settings_app(monkeypatch) -> Iterator[tuple[TestClient, sessionmaker]]:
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
def admin(settings_app):
    client, factory = settings_app
    db = factory()
    user = AdminUser(
        id=1,
        username="settings-admin",
        display_name="Settings Admin",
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


def _csrf(client: TestClient) -> str:
    return CSRF_RE.search(client.get("/admin/settings/parameters").text).group(1)


def _form(client, **overrides) -> dict:
    base = {
        "offline_hold_mode": "soft",
        "offline_txn_max": "30000",
        "offline_card_cap": "50000",
        "offline_max_window_h": "24",
        "offline_queue_max": "500",
        "topup_min": "5000",
        "topup_max": "1000000",
        "device_offline_alert_s": "120",
        "session_idle_min": "1440",
        "csrf_token": _csrf(client),
    }
    base.update(overrides)
    return base


def test_settings_pages_require_login(settings_app):
    client, _ = settings_app
    response = client.get("/admin/settings/system", follow_redirects=False)
    assert response.status_code in (303, 401, 307)
    assert "/admin/login" in response.headers.get("location", "") or response.status_code == 401


def test_settings_root_redirects_to_profile(admin):
    client, _ = admin
    response = client.get("/admin/settings", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/admin/settings/profile"
    assert client.get("/admin/settings/profile").status_code == 200


def test_system_page_shows_status_and_task_ticks(admin):
    client, _ = admin
    mark("offline_monitor")
    page = client.get("/admin/settings/system")
    assert page.status_code == 200
    for label in (
        "Kedaluwarsa sesi binding",
        "Auto-refund PENDING_DISPENSE",
        "Monitor perangkat offline",
        "Monitor sesi admin",
    ):
        assert label in page.text
    assert "Versi API" in page.text and "v1" in page.text
    assert "belum berjalan" in page.text  # tasks that have not ticked in this process


def test_task_status_snapshot_records_last_tick():
    mark("binding_expiry")
    row = next(item for item in snapshot() if item["name"] == "binding_expiry")
    assert isinstance(row["last_tick"], datetime)


def test_valid_parameter_change_is_saved_and_audited(admin):
    client, factory = admin
    response = client.post(
        "/admin/settings/parameters", data=_form(client, offline_txn_max="40000")
    )
    assert response.status_code == 200 and "1 parameter disimpan" in response.text
    with factory() as db:
        assert get_setting(db, "offline_txn_max", 0) == 40000
        row = db.scalar(select(AuditLog).where(AuditLog.action == "PARAMETERS_UPDATED"))
        assert row is not None
        assert (
            '"offline_txn_max": 30000' in row.before_json
            and '"offline_txn_max": 40000' in row.after_json
        )


def test_unchanged_save_reports_no_change_and_writes_no_audit(admin):
    client, factory = admin
    response = client.post("/admin/settings/parameters", data=_form(client))
    assert "Tidak ada perubahan" in response.text
    with factory() as db:
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "PARAMETERS_UPDATED")) is None


@pytest.mark.parametrize(
    "override, message",
    [
        ({"offline_hold_mode": "maybe"}, "pilih salah satu"),
        ({"session_idle_min": "1"}, "minimal 5"),
        ({"offline_queue_max": "999999"}, "maksimal 5000"),
        ({"topup_min": "5500"}, "kelipatan Rp 1.000"),
        ({"topup_min": "900000", "topup_max": "100000"}, "tidak boleh lebih besar"),
        (
            {"offline_txn_max": "60000", "offline_card_cap": "50000"},
            "tidak boleh melebihi batas per kartu",
        ),
        ({"topup_max": "abc"}, "harus berupa angka"),
    ],
)
def test_invalid_parameters_are_rejected_with_message(admin, override, message):
    client, factory = admin
    response = client.post("/admin/settings/parameters", data=_form(client, **override))
    assert response.status_code == 422
    assert message in response.text
    with factory() as db:
        assert get_setting(db, "offline_txn_max", 30000) == 30000


def test_parameters_post_without_csrf_is_forbidden(admin):
    client, _ = admin
    data = _form(client)
    data["csrf_token"] = "salah"
    assert client.post("/admin/settings/parameters", data=data).status_code == 403


def test_validate_returns_typed_values_and_rejects_bad_choice():
    values = validate(
        {"offline_hold_mode": "hard", "topup_min": "5000", "topup_max": "1000000"}
        | {
            "offline_txn_max": "30000",
            "offline_card_cap": "50000",
            "offline_max_window_h": "24",
            "offline_queue_max": "500",
            "device_offline_alert_s": "120",
            "session_idle_min": "1440",
        }
    )
    assert values["offline_hold_mode"] == "hard" and values["topup_min"] == 5000
    with pytest.raises(ParameterError):
        validate({"offline_hold_mode": "soft"})  # missing numeric fields


def test_session_idle_change_applies_to_next_request(admin):
    client, factory = admin
    client.post("/admin/settings/parameters", data=_form(client, session_idle_min="60"))
    client.get("/admin/settings/system")
    with factory() as db:
        session = db.scalar(select(AdminSession).order_by(AdminSession.id.desc()))
        expires = session.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        remaining = expires - datetime.now(UTC)
    assert timedelta(minutes=55) < remaining <= timedelta(minutes=61)


def test_device_config_reflects_saved_parameters(admin):
    client, factory = admin
    client.post(
        "/admin/settings/parameters",
        data=_form(
            client, offline_txn_max="45000", offline_queue_max="800", offline_max_window_h="12"
        ),
    )
    token = generate_device_token()
    with factory.begin() as db:
        db.add(
            Device(
                device_id="CSH-001",
                name="Kasir",
                type="cashier",
                reported_mode="manual",
                token_hash=hash_device_token(token),
                status="ACTIVE",
                slot_count=0,
                config_json="{}",
            )
        )
    body = client.get(
        "/api/v1/device/config",
        headers={"Authorization": f"Bearer {token}", "X-Device-Id": "CSH-001"},
    )
    assert body.status_code == 200, body.text
    data = body.json()
    assert data["offline_txn_max"] == 45000
    assert data["offline_queue_max"] == 800
    assert data["offline_max_window_h"] == 12


def test_parameter_change_broadcasts_config_changed(admin, monkeypatch):
    from app.main import broadcast_bus

    sent = []
    monkeypatch.setattr(broadcast_bus, "enqueue", lambda envelope, **kw: sent.append(envelope))
    client, _ = admin
    client.post("/admin/settings/parameters", data=_form(client, offline_txn_max="35000"))
    types = [
        getattr(e, "type", None) or (e.get("type") if isinstance(e, dict) else None) for e in sent
    ]
    assert "config.changed" in types


def test_audit_page_filters_and_masks_sensitive_values(admin):
    client, factory = admin
    client.post("/admin/settings/parameters", data=_form(client, offline_txn_max="31000"))
    with factory.begin() as db:
        db.add(
            AuditLog(
                actor_type="ADMIN",
                actor_id="x",
                action="OPERATOR_PIN_RESET",
                entity="operator",
                entity_id="1",
                after_json='{"nama":"Rina","operator_pin_hash":"abc","pin":"482915"}',
                created_at=datetime.now(UTC),
            )
        )
    page = client.get("/admin/settings/audit?action=PARAMETERS_UPDATED")
    assert page.status_code == 200 and "PARAMETERS_UPDATED" in page.text
    assert "OPERATOR_PIN_RESET" not in page.text.split("<tbody>")[1].split("</tbody>")[0]
    with factory() as db:
        data = audit_view.query(db, audit_view.Filters(action="OPERATOR_PIN_RESET"))
    shown = data["items"][0]["after"]
    assert shown["nama"] == "Rina"
    assert shown["operator_pin_hash"] == audit_view.MASK and shown["pin"] == audit_view.MASK


def test_mask_is_recursive():
    masked = audit_view.mask({"a": {"member_token": "t", "ok": 1}, "list": [{"password": "p"}]})
    assert masked == {
        "a": {"member_token": audit_view.MASK, "ok": 1},
        "list": [{"password": audit_view.MASK}],
    }


def test_stored_setting_defaults_when_absent(admin):
    _, factory = admin
    with factory() as db:
        assert get_setting(db, "device_offline_alert_s", 120) == 120
        set_setting(db, "device_offline_alert_s", 300)
        db.commit()
        assert get_setting(db, "device_offline_alert_s", 120) == 300
