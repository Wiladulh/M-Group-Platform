"""HTTP and service tests for admin Cashier devices and operators (spec §6.7, §14.10)."""

import re
from collections.abc import Iterator
from datetime import datetime

import pytest
from app import db as app_db
from app.config import get_settings
from app.db import get_session
from app.main import app
from app.models import AdminUser, Base, Device, Operator, OperatorDevice, TopupReset
from app.security.device_token import verify_device_token
from app.security.operator_pin import verify_operator_pin
from app.services.admin_auth import create_admin_session
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
KEY_RE = re.compile(r'<dd class="mt-1 break-all[^"]*">([^<]+)</dd>')
GOOD_PIN = "482915"


@pytest.fixture
def cashier_app(monkeypatch) -> Iterator[tuple[TestClient, sessionmaker]]:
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
    # Device auth opens its own session; point it at the same test database.
    monkeypatch.setattr(app_db, "SessionLocal", factory)
    with TestClient(app) as client:
        yield client, factory
    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture
def admin_client(cashier_app):
    client, factory = cashier_app
    db = factory()
    user = AdminUser(
        id=1,
        username="cashier-admin",
        display_name="Cashier Admin",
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
    return CSRF_RE.search(client.get("/admin/cashiers/new").text).group(1)


def _create_cashier(client: TestClient, name="Kasir Depan", mode="manual"):
    return client.post(
        "/admin/cashiers",
        data={
            "name": name,
            "location": "Lobi",
            "mode": mode,
            "csrf_token": _csrf(client),
            "offline_enabled": "on",
        },
    )


def test_cashier_pages_require_login(cashier_app):
    client, _ = cashier_app
    response = client.get("/admin/cashiers", follow_redirects=False)
    assert response.status_code in (302, 303, 401, 307)
    assert "/admin/login" in response.headers.get("location", "") or response.status_code == 401


def test_create_cashier_shows_key_once_and_stores_only_hash(admin_client):
    client, factory = admin_client
    response = _create_cashier(client)
    assert response.status_code == 200, response.text
    key = KEY_RE.search(response.text).group(1)
    assert len(key) >= 32
    with factory() as db:
        device = db.scalar(select(Device).where(Device.device_id == "CSH-001"))
        assert device is not None and device.type == "cashier" and device.status == "ACTIVE"
        assert device.reported_mode == "manual"
        assert device.token_hash != key
        assert verify_device_token(key, device.token_hash)


def test_device_id_is_sequential_and_not_reused(admin_client):
    client, factory = admin_client
    _create_cashier(client, name="Satu")
    _create_cashier(client, name="Dua")
    with factory() as db:
        ids = sorted(db.scalars(select(Device.device_id).where(Device.type == "cashier")).all())
    assert ids == ["CSH-001", "CSH-002"]


def test_invalid_mode_shows_error_without_creating(admin_client):
    client, factory = admin_client
    response = _create_cashier(client, mode="vending")
    assert response.status_code == 422
    assert "Mode cashier harus" in response.text
    with factory() as db:
        assert db.scalar(select(Device.id).where(Device.type == "cashier")) is None


def test_post_without_csrf_is_forbidden(admin_client):
    client, _ = admin_client
    response = client.post("/admin/cashiers", data={"name": "X", "mode": "manual"})
    assert response.status_code == 403


def test_edit_cashier_updates_fields(admin_client):
    client, factory = admin_client
    _create_cashier(client)
    with factory() as db:
        pk = db.scalar(select(Device.id).where(Device.device_id == "CSH-001"))
    response = client.post(
        f"/admin/cashiers/{pk}/edit",
        data={
            "name": "Kasir Baru",
            "location": "Gudang",
            "mode": "scanner",
            "csrf_token": _csrf(client),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    with factory() as db:
        device = db.get(Device, pk)
        assert device.name == "Kasir Baru" and device.reported_mode == "scanner"
        assert '"offline_enabled":false' in device.config_json


def test_rotate_key_invalidates_old_key(admin_client):
    client, factory = admin_client
    old = KEY_RE.search(_create_cashier(client).text).group(1)
    with factory() as db:
        pk = db.scalar(select(Device.id).where(Device.device_id == "CSH-001"))
    response = client.post(f"/admin/cashiers/{pk}/rotate-key", data={"csrf_token": _csrf(client)})
    assert response.status_code == 200
    new = KEY_RE.search(response.text).group(1)
    assert new != old
    with factory() as db:
        device = db.get(Device, pk)
        assert verify_device_token(new, device.token_hash)
        assert not verify_device_token(old, device.token_hash)


def test_revoke_blocks_device_api_access(admin_client):
    client, factory = admin_client
    key = KEY_RE.search(_create_cashier(client).text).group(1)
    with factory() as db:
        pk = db.scalar(select(Device.id).where(Device.device_id == "CSH-001"))
    body = {
        "fw_version": "1.0.0",
        "mode": "manual",
        "uptime": 1,
        "rssi": -50,
        "free_heap": 1000,
        "queue_len": 0,
        "reconnect_count": 0,
    }
    headers = {"Authorization": f"Bearer {key}", "X-Device-Id": "CSH-001"}
    assert client.post("/api/v1/device/heartbeat", json=body, headers=headers).status_code == 200
    response = client.post(
        f"/admin/cashiers/{pk}/revoke", data={"csrf_token": _csrf(client)}, follow_redirects=False
    )
    assert response.status_code == 303
    assert client.post("/api/v1/device/heartbeat", json=body, headers=headers).status_code == 401
    with factory() as db:
        assert db.get(Device, pk).status == "REVOKED"


def test_vending_device_is_not_shown_on_cashier_pages(admin_client):
    client, factory = admin_client
    with factory.begin() as db:
        db.add(
            Device(
                device_id="VND-001",
                name="Mesin",
                type="vending",
                reported_mode="vending",
                token_hash="x" * 64,
                status="ACTIVE",
                slot_count=5,
                config_json="{}",
            )
        )
    with factory() as db:
        pk = db.scalar(select(Device.id).where(Device.device_id == "VND-001"))
    assert client.get(f"/admin/cashiers/{pk}").status_code == 404
    assert "VND-001" not in client.get("/admin/cashiers").text


def test_operator_create_binds_cashier_and_hashes_pin(admin_client):
    client, factory = admin_client
    _create_cashier(client)
    with factory() as db:
        cashier_pk = db.scalar(select(Device.id).where(Device.device_id == "CSH-001"))
    response = client.post(
        "/admin/operators",
        data={
            "nama": "Rina",
            "pin": GOOD_PIN,
            "pin_confirm": GOOD_PIN,
            "cashier_ids": [str(cashier_pk)],
            "csrf_token": _csrf(client),
        },
        follow_redirects=False,
    )
    assert response.status_code == 303
    with factory() as db:
        op = db.scalar(select(Operator).where(Operator.nama == "Rina"))
        assert op.operator_no == 1 and op.is_active
        assert op.operator_pin_hash != GOOD_PIN
        assert verify_operator_pin(GOOD_PIN, op.operator_pin_hash)
        links = db.scalars(select(OperatorDevice).where(OperatorDevice.operator_id == op.id)).all()
        assert [link.device_id for link in links] == [cashier_pk]


@pytest.mark.parametrize("pin", ["123456", "000000", "111111", "12345", "abcdef"])
def test_weak_or_malformed_operator_pin_is_rejected(admin_client, pin):
    client, factory = admin_client
    response = client.post(
        "/admin/operators",
        data={"nama": "Weak", "pin": pin, "pin_confirm": pin, "csrf_token": _csrf(client)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "error=" in response.headers["location"]
    with factory() as db:
        assert db.scalar(select(Operator.id)) is None


def test_operator_pin_mismatch_is_rejected(admin_client):
    client, factory = admin_client
    response = client.post(
        "/admin/operators",
        data={
            "nama": "Beda",
            "pin": GOOD_PIN,
            "pin_confirm": "482916",
            "csrf_token": _csrf(client),
        },
        follow_redirects=False,
    )
    assert "error=" in response.headers["location"]
    with factory() as db:
        assert db.scalar(select(Operator.id)) is None


def test_operator_numbers_increment(admin_client):
    client, factory = admin_client
    for name in ("Satu", "Dua"):
        client.post(
            "/admin/operators",
            data={
                "nama": name,
                "pin": GOOD_PIN,
                "pin_confirm": GOOD_PIN,
                "csrf_token": _csrf(client),
            },
        )
    with factory() as db:
        numbers = sorted(db.scalars(select(Operator.operator_no)).all())
    assert numbers == [1, 2]


def test_reset_pin_unlocks_and_unlock_clears_fail_count(admin_client):
    client, factory = admin_client
    client.post(
        "/admin/operators",
        data={
            "nama": "Kunci",
            "pin": GOOD_PIN,
            "pin_confirm": GOOD_PIN,
            "csrf_token": _csrf(client),
        },
    )
    with factory.begin() as db:
        op = db.scalar(select(Operator))
        op.pin_fail_count = 5
        op.locked_until = datetime(2099, 1, 1)
        op_id = op.id
    client.post(f"/admin/operators/{op_id}/unlock", data={"csrf_token": _csrf(client)})
    with factory() as db:
        op = db.get(Operator, op_id)
        assert op.pin_fail_count == 0 and op.locked_until is None
    client.post(
        f"/admin/operators/{op_id}/pin",
        data={"pin": "739184", "pin_confirm": "739184", "csrf_token": _csrf(client)},
    )
    with factory() as db:
        assert verify_operator_pin("739184", db.get(Operator, op_id).operator_pin_hash)


def test_deactivate_operator_marks_inactive(admin_client):
    client, factory = admin_client
    client.post(
        "/admin/operators",
        data={
            "nama": "Nonaktif",
            "pin": GOOD_PIN,
            "pin_confirm": GOOD_PIN,
            "csrf_token": _csrf(client),
        },
    )
    with factory() as db:
        op_id = db.scalar(select(Operator.id))
    client.post(
        f"/admin/operators/{op_id}/active", data={"active": "0", "csrf_token": _csrf(client)}
    )
    with factory() as db:
        assert db.get(Operator, op_id).is_active is False
    page = client.get("/admin/cashiers/operators").text
    assert "Inactive" in page


def _device_pk(factory, device_id="CSH-001") -> int:
    with factory() as db:
        return db.scalar(select(Device.id).where(Device.device_id == device_id))


def test_topup_reset_form_and_pending_list_on_detail_page(admin_client):
    client, factory = admin_client
    _create_cashier(client)
    pk = _device_pk(factory)
    with factory.begin() as db:
        db.add(
            TopupReset(
                txn_uuid="topup-ui-0001",
                device_id=pk,
                status="PENDING_DELIVERY",
                created_by="cashier-admin",
            )
        )

    page = client.get(f"/admin/cashiers/{pk}")

    assert page.status_code == 200
    assert f'action="/admin/cashiers/{pk}/topup-reset"' in page.text
    assert "topup-ui-0001" in page.text


def test_topup_reset_post_creates_tombstone_and_reports_offline(admin_client):
    client, factory = admin_client
    _create_cashier(client)
    pk = _device_pk(factory)

    response = client.post(
        f"/admin/cashiers/{pk}/topup-reset",
        data={"txn_uuid": "topup-ui-0002", "csrf_token": _csrf(client)},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert "flash=" in response.headers["location"]
    with factory() as db:
        row = db.scalar(select(TopupReset).where(TopupReset.txn_uuid == "topup-ui-0002"))
        assert row is not None
        assert row.status == "PENDING_DELIVERY"


def test_topup_reset_post_rejects_empty_uuid(admin_client):
    client, factory = admin_client
    _create_cashier(client)
    pk = _device_pk(factory)

    response = client.post(
        f"/admin/cashiers/{pk}/topup-reset",
        data={"txn_uuid": "  ", "csrf_token": _csrf(client)},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert "error=" in response.headers["location"]
    with factory() as db:
        assert db.scalar(select(TopupReset.id)) is None


def test_topup_reset_post_without_csrf_creates_nothing(admin_client):
    client, factory = admin_client
    _create_cashier(client)
    pk = _device_pk(factory)

    response = client.post(
        f"/admin/cashiers/{pk}/topup-reset",
        data={"txn_uuid": "topup-ui-0003"},
        follow_redirects=False,
    )

    assert response.status_code in (400, 403)
    with factory() as db:
        assert db.scalar(select(TopupReset.id)) is None


CREDENTIAL_RE = re.compile(
    r'<script type="application/json" id="credential-data">(.*?)</script>', re.S
)


def test_key_page_embeds_credential_file_matching_key(admin_client):
    import json

    client, _factory = admin_client
    response = _create_cashier(client)
    key = KEY_RE.search(response.text).group(1)
    raw = CREDENTIAL_RE.search(response.text)
    assert raw is not None
    credential = json.loads(raw.group(1))
    assert credential["schema_version"] == 1
    assert credential["device_type"] == "cashier"
    assert credential["device_id"] == "CSH-001"
    assert credential["device_key"] == key
    assert credential["server_url"] == "http://testserver"
    assert credential["server_url_fallback"] == ""
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", credential["created_at"])
    assert 'data-filename="mgroup-CSH-001.json"' in response.text


def test_rotate_key_page_embeds_new_credential(admin_client):
    import json

    client, _factory = admin_client
    _create_cashier(client)
    response = client.post("/admin/cashiers/1/rotate-key", data={"csrf_token": _csrf(client)})
    assert response.status_code == 200, response.text
    new_key = KEY_RE.search(response.text).group(1)
    credential = json.loads(CREDENTIAL_RE.search(response.text).group(1))
    assert credential["device_key"] == new_key
    assert credential["device_id"] == "CSH-001"


def test_plaintext_device_key_is_not_stored_anywhere(admin_client):
    client, factory = admin_client
    response = _create_cashier(client)
    key = KEY_RE.search(response.text).group(1)
    with factory() as db:
        for table in Base.metadata.sorted_tables:
            for row in db.execute(table.select()):
                assert key not in str(row), table.name
