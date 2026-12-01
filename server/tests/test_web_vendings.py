"""Admin Vending machines, slots, products, and the device catalog they produce (spec §9.4, §12, §14.11)."""

import io
import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from app import db as app_db
from app.config import get_settings
from app.db import get_session
from app.main import app
from app.models import AdminUser, AuditLog, Base, CatalogMeta, Device, Product, VendingSlot
from app.security.device_token import verify_device_token
from app.services.admin_auth import create_admin_session
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
KEY_RE = re.compile(r'<dd class="mt-1 break-all[^"]*">([^<]+)</dd>')


@pytest.fixture
def vend_app(monkeypatch, tmp_path) -> Iterator[tuple[TestClient, sessionmaker]]:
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
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    get_settings.cache_clear()
    with TestClient(app) as client:
        yield client, factory
    app.dependency_overrides.clear()
    get_settings.cache_clear()
    engine.dispose()


@pytest.fixture
def admin(vend_app):
    client, factory = vend_app
    db = factory()
    user = AdminUser(
        id=1,
        username="vend-admin",
        display_name="Vend Admin",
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
    return CSRF_RE.search(client.get("/admin/vendings/new").text).group(1)


def _create_machine(client, name="Mesin Lobi", slot_count="5"):
    return client.post(
        "/admin/vendings",
        data={
            "name": name,
            "location": "Lobi",
            "slot_count": slot_count,
            "csrf_token": _csrf(client),
            "offline_enabled": "on",
        },
    )


def _machine_pk(factory, device_id="VND-001") -> int:
    with factory() as db:
        return db.scalar(select(Device.id).where(Device.device_id == device_id))


def _create_product(client, name="Air Mineral", price="4000"):
    return client.post(
        "/admin/vendings/products",
        data={"name": name, "price": price, "csrf_token": _csrf(client)},
        follow_redirects=False,
    )


def _product_id(factory, name="Air Mineral") -> int:
    with factory() as db:
        return db.scalar(select(Product.id).where(Product.name == name))


def _png(width=400, height=300) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (30, 120, 200)).save(buffer, format="PNG")
    return buffer.getvalue()


def _version(factory) -> int:
    with factory() as db:
        meta = db.get(CatalogMeta, 1)
        return meta.version if meta else 0


def test_create_machine_creates_empty_slots_and_one_time_key(admin):
    client, factory = admin
    response = _create_machine(client)
    assert response.status_code == 200, response.text
    key = KEY_RE.search(response.text).group(1)
    with factory() as db:
        device = db.scalar(select(Device).where(Device.device_id == "VND-001"))
        assert device.type == "vending" and device.slot_count == 5
        assert verify_device_token(key, device.token_hash)
        slots = db.scalars(select(VendingSlot).where(VendingSlot.device_id == device.id)).all()
        assert sorted(s.slot_no for s in slots) == [1, 2, 3, 4, 5]
        assert all(s.product_id is None and s.stock == 0 for s in slots)


@pytest.mark.parametrize("count", ["0", "17", "abc"])
def test_slot_count_outside_1_to_16_is_rejected(admin, count):
    client, factory = admin
    response = _create_machine(client, slot_count=count)
    assert response.status_code == 422
    with factory() as db:
        assert db.scalar(select(Device.id).where(Device.type == "vending")) is None


def test_machine_detail_tabs_and_cashier_id_is_not_found(admin):
    client, factory = admin
    _create_machine(client)
    pk = _machine_pk(factory)
    for tab in ("summary", "slots", "sync", "history", "config"):
        assert client.get(f"/admin/vendings/{pk}?tab={tab}").status_code == 200
    assert client.get("/admin/vendings/99999").status_code == 404


def test_product_create_validates_price_and_name(admin):
    client, factory = admin
    assert "error=" in _create_product(client, price="50").headers["location"]
    assert "error=" in _create_product(client, price="2000000").headers["location"]
    assert "error=" in _create_product(client, name="A").headers["location"]
    with factory() as db:
        assert db.scalar(select(Product.id)) is None
    response = _create_product(client)
    assert "flash=" in response.headers["location"]
    with factory() as db:
        product = db.scalar(select(Product))
        assert product.sku == "PRD-0001" and product.price == 4000 and product.is_active


def test_image_upload_converts_to_160_jpeg_and_records_hash(admin, tmp_path):
    client, factory = admin
    _create_product(client)
    pid = _product_id(factory)
    response = client.post(
        f"/admin/vendings/products/{pid}/image",
        files={"file": ("p.png", _png(), "image/png")},
        data={"csrf_token": _csrf(client)},
        follow_redirects=False,
    )
    assert "flash=" in response.headers["location"], response.headers["location"]
    with factory() as db:
        product = db.get(Product, pid)
        stored = get_settings().media_dir
        path = Path(stored) / product.image_path
        assert path.is_file()
        data = path.read_bytes()
        img = Image.open(io.BytesIO(data))
        assert img.format == "JPEG" and img.size == (160, 160)
        assert len(data) <= 20 * 1024
        assert len(product.image_hash) == 8 and product.image_sha256.startswith(product.image_hash)
        assert product.image_size == len(data)
    thumb = client.get(f"/admin/vendings/products/{pid}/thumb")
    assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/jpeg"


def test_image_upload_rejects_non_image_and_keeps_product_without_image(admin):
    client, factory = admin
    _create_product(client)
    pid = _product_id(factory)
    response = client.post(
        f"/admin/vendings/products/{pid}/image",
        files={"file": ("x.txt", b"bukan gambar", "text/plain")},
        data={"csrf_token": _csrf(client)},
        follow_redirects=False,
    )
    assert "error=" in response.headers["location"]
    with factory() as db:
        assert db.get(Product, pid).image_path is None


def test_replacing_image_removes_old_file(admin):
    client, factory = admin
    _create_product(client)
    pid = _product_id(factory)
    for color in ((30, 120, 200), (200, 40, 40)):
        img = io.BytesIO()
        Image.new("RGB", (300, 300), color).save(img, format="PNG")
        client.post(
            f"/admin/vendings/products/{pid}/image",
            files={"file": ("p.png", img.getvalue(), "image/png")},
            data={"csrf_token": _csrf(client)},
        )
    with factory() as db:
        product = db.get(Product, pid)
        files = list((Path(get_settings().media_dir) / "products").glob("*.jpg"))
        assert len(files) == 1 and files[0].name.endswith(f"{product.image_hash}.jpg")


def test_deactivating_product_and_status_bump_catalog_version(admin):
    client, factory = admin
    _create_product(client)
    pid = _product_id(factory)
    before = _version(factory)
    client.post(
        f"/admin/vendings/products/{pid}/status", data={"active": "0", "csrf_token": _csrf(client)}
    )
    with factory() as db:
        assert db.get(Product, pid).is_active is False
    assert _version(factory) > before


def test_slot_assignment_rejects_inactive_product_and_bad_capacity(admin):
    client, factory = admin
    _create_machine(client)
    _create_product(client)
    pid = _product_id(factory)
    pk = _machine_pk(factory)
    client.post(
        f"/admin/vendings/products/{pid}/status", data={"active": "0", "csrf_token": _csrf(client)}
    )
    slot_url = f"/admin/vendings/{pk}/slots/1"
    base = {
        "capacity": "10",
        "servo_type": "positional",
        "home_deg": "0",
        "dispense_deg": "90",
        "hold_ms": "700",
        "run_ms": "0",
        "csrf_token": _csrf(client),
    }
    assert (
        "error="
        in client.post(
            slot_url, data={**base, "product_id": str(pid)}, follow_redirects=False
        ).headers["location"]
    )
    client.post(
        f"/admin/vendings/products/{pid}/status", data={"active": "1", "csrf_token": _csrf(client)}
    )
    assert (
        "error="
        in client.post(
            slot_url, data={**base, "product_id": str(pid), "capacity": "x"}, follow_redirects=False
        ).headers["location"]
    )
    assert (
        "error="
        in client.post(
            slot_url,
            data={**base, "product_id": str(pid), "dispense_deg": "200"},
            follow_redirects=False,
        ).headers["location"]
    )
    with factory() as db:
        assert db.scalar(select(VendingSlot.product_id).where(VendingSlot.slot_no == 1)) is None


def test_slot_assign_restock_and_stock_correction_respect_capacity(admin):
    client, factory = admin
    _create_machine(client)
    _create_product(client)
    pid = _product_id(factory)
    pk = _machine_pk(factory)
    csrf = _csrf(client)
    client.post(
        f"/admin/vendings/{pk}/slots/1",
        data={
            "product_id": str(pid),
            "capacity": "10",
            "servo_type": "continuous",
            "home_deg": "0",
            "dispense_deg": "90",
            "hold_ms": "700",
            "run_ms": "450",
            "csrf_token": csrf,
        },
    )
    with factory() as db:
        slot = db.scalar(select(VendingSlot).where(VendingSlot.slot_no == 1))
        assert (
            slot.product_id == pid
            and slot.capacity == 10
            and slot.run_ms == 450
            and slot.servo_type == "continuous"
        )
    client.post(f"/admin/vendings/{pk}/slots/1/restock", data={"add": "6", "csrf_token": csrf})
    assert (
        "error="
        in client.post(
            f"/admin/vendings/{pk}/slots/1/restock",
            data={"add": "5", "csrf_token": csrf},
            follow_redirects=False,
        ).headers["location"]
    )
    with factory() as db:
        assert db.scalar(select(VendingSlot.stock).where(VendingSlot.slot_no == 1)) == 6
    assert (
        "error="
        in client.post(
            f"/admin/vendings/{pk}/slots/1/stock",
            data={"stock": "11", "csrf_token": csrf},
            follow_redirects=False,
        ).headers["location"]
    )
    client.post(f"/admin/vendings/{pk}/slots/1/stock", data={"stock": "3", "csrf_token": csrf})
    with factory() as db:
        assert db.scalar(select(VendingSlot.stock).where(VendingSlot.slot_no == 1)) == 3
        actions = set(db.scalars(select(AuditLog.action)).all())
    assert {"SLOT_UPDATED", "SLOT_RESTOCKED", "SLOT_STOCK_SET"} <= actions


def test_restock_on_empty_slot_is_rejected(admin):
    client, factory = admin
    _create_machine(client)
    pk = _machine_pk(factory)
    response = client.post(
        f"/admin/vendings/{pk}/slots/2/restock",
        data={"add": "2", "csrf_token": _csrf(client)},
        follow_redirects=False,
    )
    assert "error=" in response.headers["location"]


def test_shrinking_slots_is_blocked_while_slot_is_occupied(admin):
    client, factory = admin
    _create_machine(client, slot_count="5")
    _create_product(client)
    pid = _product_id(factory)
    pk = _machine_pk(factory)
    client.post(
        f"/admin/vendings/{pk}/slots/4",
        data={
            "product_id": str(pid),
            "capacity": "5",
            "servo_type": "positional",
            "home_deg": "0",
            "dispense_deg": "90",
            "hold_ms": "700",
            "run_ms": "0",
            "csrf_token": _csrf(client),
        },
    )
    blocked = client.post(
        f"/admin/vendings/{pk}/edit",
        data={
            "name": "Mesin Lobi",
            "location": "Lobi",
            "slot_count": "3",
            "csrf_token": _csrf(client),
        },
        follow_redirects=False,
    )
    assert "error=" in blocked.headers["location"]
    with factory() as db:
        assert db.get(Device, pk).slot_count == 5
    ok = client.post(
        f"/admin/vendings/{pk}/edit",
        data={
            "name": "Mesin Lobi",
            "location": "Lobi",
            "slot_count": "4",
            "csrf_token": _csrf(client),
        },
        follow_redirects=False,
    )
    assert "flash=" in ok.headers["location"]
    with factory() as db:
        assert db.get(Device, pk).slot_count == 4


def test_sync_request_bumps_catalog_and_revoke_blocks_device(admin):
    client, factory = admin
    key = KEY_RE.search(_create_machine(client).text).group(1)
    pk = _machine_pk(factory)
    before = _version(factory)
    client.post(f"/admin/vendings/{pk}/sync", data={"csrf_token": _csrf(client)})
    assert _version(factory) == before + 1
    headers = {"Authorization": f"Bearer {key}", "X-Device-Id": "VND-001"}
    assert client.get("/api/v1/vending/catalog", headers=headers).status_code == 200
    client.post(f"/admin/vendings/{pk}/revoke", data={"csrf_token": _csrf(client)})
    assert client.get("/api/v1/vending/catalog", headers=headers).status_code == 401


def test_device_catalog_reflects_admin_setup(admin):
    client, factory = admin
    key = KEY_RE.search(_create_machine(client).text).group(1)
    _create_product(client)
    pid = _product_id(factory)
    pk = _machine_pk(factory)
    client.post(
        f"/admin/vendings/products/{pid}/image",
        files={"file": ("p.png", _png(), "image/png")},
        data={"csrf_token": _csrf(client)},
    )
    client.post(
        f"/admin/vendings/{pk}/slots/1",
        data={
            "product_id": str(pid),
            "capacity": "10",
            "servo_type": "positional",
            "home_deg": "0",
            "dispense_deg": "90",
            "hold_ms": "700",
            "run_ms": "0",
            "csrf_token": _csrf(client),
        },
    )
    client.post(
        f"/admin/vendings/{pk}/slots/1/restock", data={"add": "4", "csrf_token": _csrf(client)}
    )
    headers = {"Authorization": f"Bearer {key}", "X-Device-Id": "VND-001"}
    body = client.get("/api/v1/vending/catalog", headers=headers).json()
    slot = body["slots"][0]
    assert slot["name"] == "Air Mineral" and slot["price"] == 4000
    assert slot["stock"] == 4 and slot["is_active"] is True
    assert slot["image_url"] and slot["image_url"].startswith("/api/v1/media/products/")
    assert body["slots"][1]["is_active"] is False
    assert body["version"] > 0
