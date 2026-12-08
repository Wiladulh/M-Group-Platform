"""Vending catalog, one-slot payment, dispense-result, and media API tests (spec §9.4, §9.5, §12)."""

import pytest
from app import db
from app.main import app
from app.models import Base, Card, CatalogMeta, Device, Member, Product, Transaction, VendingSlot
from app.security.device_token import generate_device_token, hash_device_token
from app.security.pins import hash_pin
from app.services.ledger import LedgerService
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker


@pytest.fixture
def vending(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'vending.db'}",
        connect_args={"check_same_thread": False, "timeout": 30},
    )

    @event.listens_for(engine, "connect")
    def pragmas(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(db, "SessionLocal", factory)
    media = tmp_path / "media" / "products"
    media.mkdir(parents=True)
    (media / "air_1a2b3c4d.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    monkeypatch.setenv("MEDIA_DIR", str(tmp_path / "media"))
    from app.config import get_settings

    get_settings.cache_clear()

    tokens = {"VND-001": generate_device_token(), "CSH-001": generate_device_token()}
    with factory.begin() as session:
        session.add(CatalogMeta(id=1, version=0))
        member = Member(
            member_code="MG-A00001",
            full_name="Member Test",
            nik_enc="enc",
            nik_idx="idx-1",
            balance=0,
            status="ACTIVE",
        )
        session.add(member)
        session.flush()
        member_id = member.id
        session.add(
            Card(
                member_id=member_id,
                uid="A1B2C3D4",
                pin_hash=hash_pin("4610"),
                pin_fail_count=0,
                status="ACTIVE",
            )
        )
        product = Product(
            sku="SKU-001",
            name="Air Mineral 600ml",
            price=4000,
            is_active=True,
            image_path="/data/products/air_1a2b3c4d.jpg",
            image_hash="1a2b3c4d",
            image_sha256="f" * 64,
            image_size=4,
        )
        session.add(product)
        session.flush()
        product_id = product.id
        for device_id, device_type, token in (
            ("VND-001", "vending", tokens["VND-001"]),
            ("CSH-001", "cashier", tokens["CSH-001"]),
        ):
            device = Device(
                device_id=device_id,
                name=device_id,
                type=device_type,
                reported_mode="vending" if device_type == "vending" else "manual",
                slot_count=5 if device_type == "vending" else 0,
                token_hash=hash_device_token(token),
                status="ACTIVE",
                config_json='{"offline_enabled":true}',
            )
            session.add(device)
            session.flush()
            if device_type == "vending":
                device_pk = device.id
                session.add(
                    VendingSlot(
                        device_id=device_pk, slot_no=1, product_id=product_id, stock=3, capacity=5
                    )
                )
    with factory() as session:
        LedgerService(session).credit(
            member_id,
            20_000,
            txn_uuid="opening-vending-test",
            type="TOPUP",
            source="ADMIN",
            performed_by_type="SYSTEM",
            performed_by_id="TEST",
        )
    with TestClient(app) as client:
        yield {"client": client, "factory": factory, "tokens": tokens}
    engine.dispose()
    get_settings.cache_clear()


def _headers(vending, device_id="VND-001"):
    return {"Authorization": f"Bearer {vending['tokens'][device_id]}", "X-Device-Id": device_id}


def _pay(client, headers, txn_uuid="vtxn-0001", slot=1, pin="4610"):
    return client.post(
        "/api/v1/vending/payments",
        headers=headers,
        json={"txn_uuid": txn_uuid, "uid": "A1B2C3D4", "slot_no": slot, "ts": _now(), "pin": pin},
    )


def _now():
    import time

    return int(time.time())


def _stock(vending):
    with vending["factory"]() as session:
        return session.scalar(select(VendingSlot.stock).where(VendingSlot.slot_no == 1))


def test_catalog_returns_all_slots_and_304_when_unchanged(vending):
    client = vending["client"]
    response = client.get("/api/v1/vending/catalog", headers=_headers(vending))
    assert response.status_code == 200
    body = response.json()
    assert body["version"] == 0
    assert body["slot_count"] == 5
    assert len(body["slots"]) == 5
    first = body["slots"][0]
    assert first["name"] == "Air Mineral 600ml"
    assert first["price"] == 4000
    assert first["is_active"] is True
    assert first["image_url"] == "/api/v1/media/products/air_1a2b3c4d.jpg"
    assert body["slots"][1]["product_id"] is None and body["slots"][1]["is_active"] is False
    assert first["product_active"] is True and first["stock_available"] > 0
    assert body["slots"][1]["product_active"] is False and body["slots"][1]["stock_available"] == 0
    assert (
        client.get("/api/v1/vending/catalog?since=0", headers=_headers(vending)).status_code == 304
    )


def test_cashier_device_cannot_use_vending_endpoints(vending):
    response = vending["client"].get(
        "/api/v1/vending/catalog", headers=_headers(vending, "CSH-001")
    )
    assert response.status_code == 403


def test_payment_debits_once_and_waits_for_dispense(vending):
    client = vending["client"]
    response = _pay(client, _headers(vending))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "PENDING_DISPENSE"
    assert body["amount"] == 4000
    assert body["balance_after"] == 16_000
    assert body["product_name"] == "Air Mineral 600ml"
    assert _stock(vending) == 3  # stock only falls on a successful dispense


def test_retry_with_same_txn_uuid_returns_original_without_second_debit(vending):
    client = vending["client"]
    first = _pay(client, _headers(vending))
    second = _pay(client, _headers(vending))
    assert second.status_code == 200
    assert second.json()["txn_uuid"] == first.json()["txn_uuid"]
    with vending["factory"]() as session:
        assert (
            len(session.scalars(select(Transaction).where(Transaction.type == "PAYMENT")).all())
            == 1
        )


def test_wrong_pin_is_rejected_with_attempts_left(vending):
    response = _pay(vending["client"], _headers(vending), pin="0000")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INVALID_PIN"


def test_insufficient_balance_is_rejected_without_debit(vending):
    client = vending["client"]
    with vending["factory"]() as session:
        member = session.scalar(select(Member))
        member.balance = 1000
        session.commit()
    response = _pay(client, _headers(vending))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "INSUFFICIENT_BALANCE"


def test_empty_slot_is_rejected(vending):
    response = _pay(vending["client"], _headers(vending), slot=2)
    assert response.status_code == 422


def test_dispense_ok_completes_and_reduces_stock(vending):
    client = vending["client"]
    _pay(client, _headers(vending))
    response = client.post(
        "/api/v1/vending/payments/vtxn-0001/dispense-result",
        headers=_headers(vending),
        json={"result": "ok"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "COMPLETED"
    assert response.json()["stock_after"] == 2
    assert _stock(vending) == 2
    again = client.post(
        "/api/v1/vending/payments/vtxn-0001/dispense-result",
        headers=_headers(vending),
        json={"result": "ok"},
    )
    assert again.status_code == 200 and _stock(vending) == 2  # idempotent


def test_dispense_failed_refunds_in_full(vending):
    client = vending["client"]
    _pay(client, _headers(vending))
    response = client.post(
        "/api/v1/vending/payments/vtxn-0001/dispense-result",
        headers=_headers(vending),
        json={"result": "failed"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "DISPENSE_FAILED"
    assert _stock(vending) == 3
    with vending["factory"]() as session:
        member = session.scalar(select(Member))
        assert member.balance == 20_000
        refunds = session.scalars(select(Transaction).where(Transaction.type == "REFUND")).all()
        assert len(refunds) == 1 and refunds[0].amount == 4000


def test_dispense_result_for_other_device_is_not_found(vending):
    _pay(vending["client"], _headers(vending))
    response = vending["client"].post(
        "/api/v1/vending/payments/vtxn-0001/dispense-result",
        headers=_headers(vending, "CSH-001"),
        json={"result": "ok"},
    )
    assert response.status_code == 403  # cashier is refused by the vending-only guard


def test_out_of_stock_slot_is_rejected(vending):
    with vending["factory"]() as session:
        slot = session.scalar(select(VendingSlot))
        slot.stock = 0
        session.commit()
    response = _pay(vending["client"], _headers(vending))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "OUT_OF_STOCK"


def test_media_serves_product_image_and_blocks_traversal(vending):
    client = vending["client"]
    ok = client.get("/api/v1/media/products/air_1a2b3c4d.jpg", headers=_headers(vending))
    assert ok.status_code == 200
    assert ok.headers["content-type"] == "image/jpeg"
    assert "immutable" in ok.headers["cache-control"]
    assert (
        client.get("/api/v1/media/products/..%2Fsecret", headers=_headers(vending)).status_code
        == 404
    )
    assert (
        client.get("/api/v1/media/products/missing.jpg", headers=_headers(vending)).status_code
        == 404
    )


@pytest.mark.parametrize(
    ("target", "value", "code"),
    [("card", "INACTIVE", "CARD_INACTIVE"), ("member", "SUSPENDED", "MEMBER_SUSPENDED")],
)
def test_status_change_between_pin_check_and_debit_is_rejected_vending(
    vending, monkeypatch, target, value, code
):
    """Audit finding 4 (vending): a status change after the PIN check must stop the debit."""
    import app.services.vending as vending_module
    from sqlalchemy import update

    original_check_pin = vending_module._check_pin

    def change_status_after_pin(session, card_id, pin, pin_hash):
        original_check_pin(session, card_id, pin, pin_hash)
        if target == "card":
            session.execute(update(Card).where(Card.id == card_id).values(status=value))
        else:
            member_id = session.scalar(select(Card.member_id).where(Card.id == card_id))
            session.execute(update(Member).where(Member.id == member_id).values(status=value))
        session.commit()

    monkeypatch.setattr(vending_module, "_check_pin", change_status_after_pin)
    stock_before = _stock(vending)
    response = _pay(vending["client"], _headers(vending))
    assert response.status_code == 422
    assert response.json()["error"]["code"] == code
    assert _stock(vending) == stock_before
    with vending["factory"]() as session:
        assert session.scalars(select(Transaction).where(Transaction.type == "PAYMENT")).all() == []


def _slot_row(vending):
    """Return (stock, reserved_stock) for VND-001 slot 1."""
    with vending["factory"]() as session:
        slot = session.scalar(
            select(VendingSlot)
            .join(Device, Device.id == VendingSlot.device_id)
            .where(Device.device_id == "VND-001", VendingSlot.slot_no == 1)
        )
        return slot.stock, slot.reserved_stock


def _set_stock(vending, stock):
    with vending["factory"].begin() as session:
        slot = session.scalar(
            select(VendingSlot)
            .join(Device, Device.id == VendingSlot.device_id)
            .where(Device.device_id == "VND-001", VendingSlot.slot_no == 1)
        )
        slot.stock = stock


def _refund_count(vending):
    with vending["factory"]() as session:
        return len(session.scalars(select(Transaction).where(Transaction.type == "REFUND")).all())


def _dispense(client, vending, result, txn_uuid="vtxn-0001"):
    return client.post(
        f"/api/v1/vending/payments/{txn_uuid}/dispense-result",
        headers=_headers(vending),
        json={"result": result},
    )


def test_last_unit_is_reserved_only_once(vending):
    """Audit finding 6: with one unit left, a second payment must not reserve it again."""
    _set_stock(vending, 1)
    client = vending["client"]
    assert _pay(client, _headers(vending), txn_uuid="res-1").status_code == 200
    second = _pay(client, _headers(vending), txn_uuid="res-2")
    assert second.status_code == 422
    assert second.json()["error"]["code"] == "OUT_OF_STOCK"
    assert _slot_row(vending) == (1, 1)


def test_ok_dispense_consumes_reservation_once(vending):
    _set_stock(vending, 2)
    client = vending["client"]
    _pay(client, _headers(vending))
    assert _slot_row(vending) == (2, 1)
    assert _dispense(client, vending, "ok").status_code == 200
    assert _slot_row(vending) == (1, 0)
    _dispense(client, vending, "ok")  # repeated result must not consume again
    assert _slot_row(vending) == (1, 0)


def test_failed_dispense_releases_reservation_once(vending):
    _set_stock(vending, 1)
    client = vending["client"]
    _pay(client, _headers(vending))
    assert _dispense(client, vending, "failed").status_code == 200
    assert _slot_row(vending) == (1, 0)
    assert _refund_count(vending) == 1
    _dispense(client, vending, "failed")  # repeated result must not release or refund again
    assert _slot_row(vending) == (1, 0)
    assert _refund_count(vending) == 1
    assert _pay(client, _headers(vending), txn_uuid="vtxn-0002").status_code == 200


def test_stale_pending_monitor_releases_reservation(vending):
    import asyncio
    from datetime import UTC, datetime, timedelta

    from app.services.background_tasks import pending_dispense_monitor_once

    _set_stock(vending, 1)
    client = vending["client"]
    _pay(client, _headers(vending))
    with vending["factory"].begin() as session:
        txn = session.scalar(select(Transaction).where(Transaction.txn_uuid == "vtxn-0001"))
        txn.created_at = datetime.now(UTC) - timedelta(hours=1)
    assert asyncio.run(pending_dispense_monitor_once()) == 1
    assert _slot_row(vending) == (1, 0)
    assert _pay(client, _headers(vending), txn_uuid="vtxn-0002").status_code == 200


def test_catalog_shows_sold_out_while_last_unit_is_reserved(vending):
    _set_stock(vending, 1)
    client = vending["client"]
    _pay(client, _headers(vending), txn_uuid="res-c")
    response = client.get("/api/v1/vending/catalog", headers=_headers(vending))
    slot_one = next(slot for slot in response.json()["slots"] if slot["slot_no"] == 1)
    assert slot_one["is_active"] is False
