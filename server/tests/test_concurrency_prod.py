"""Concurrency on a file-backed SQLite database with the production engine configuration.

Covers audit findings 4 (status re-check inside the debit transaction) and 6 (last vending
unit sold once). Unlike the older ledger tests, these build the engine with app.db.make_engine,
so they exercise the same transaction behaviour the server runs with.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from app.db import make_engine
from app.errors import DomainError
from app.models import Base, Card, Device, Member, Product, Transaction, VendingSlot
from app.schemas.payment import PaymentRequest
from app.schemas.vending import VendingPaymentRequest
from app.security.device_auth import DeviceAuthInfo
from app.security.pins import hash_pin
from app.services import payment as payment_module
from app.services import vending as vending_module
from app.services.payment import PaymentService
from app.services.vending import VendingService
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

PRICE = 4_000
UID = "A1B2C3D4"
PIN = "4610"


@pytest.fixture
def prod_db(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'prod-concurrency.db'}")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    yield factory
    engine.dispose()


def _seed(factory, *, slot_stock, balance):
    with factory.begin() as session:
        member = Member(
            member_code="MG-A00001",
            full_name="Member Test",
            nik_enc="enc",
            nik_idx="idx-1",
            balance=balance,
            status="ACTIVE",
        )
        session.add(member)
        session.flush()
        session.add(Card(member_id=member.id, uid=UID, pin_hash=hash_pin(PIN), status="ACTIVE"))
        device = Device(
            device_id="VND-001",
            name="VND-001",
            type="vending",
            reported_mode="vending",
            slot_count=5,
            token_hash="x" * 64,
            status="ACTIVE",
            config_json='{"offline_enabled":true}',
        )
        session.add(device)
        session.flush()
        product = Product(
            sku="SKU-001",
            name="Air Mineral 600ml",
            price=PRICE,
            is_active=True,
            image_path="/data/products/air.jpg",
            image_hash="1a2b3c4d",
            image_sha256="f" * 64,
            image_size=4,
        )
        session.add(product)
        session.flush()
        session.add(
            VendingSlot(
                device_id=device.id,
                slot_no=1,
                product_id=product.id,
                stock=slot_stock,
                capacity=max(5, slot_stock),
            )
        )
        return member.id, device.id


def _device_auth(device_pk, device_type="vending"):
    return DeviceAuthInfo(
        id=device_pk,
        device_id="VND-001",
        name="VND-001",
        type=device_type,
        config_json='{"offline_enabled":true}',
        slot_count=5,
        reported_mode="vending",
    )


def _vend_request(index):
    return VendingPaymentRequest(
        txn_uuid=f"vend-parallel-{index}",
        uid=UID,
        slot_no=1,
        ts=int(time.time()),
        pin=PIN,
    )


def test_last_units_sold_once_under_parallel_vending(prod_db):
    member_id, device_pk = _seed(prod_db, slot_stock=3, balance=100_000)
    barrier = threading.Barrier(10)

    def worker(index):
        with prod_db() as session:
            barrier.wait(timeout=10)
            try:
                VendingService(session).process_payment(
                    session, _device_auth(device_pk), _vend_request(index)
                )
                return "ok"
            except DomainError as exc:
                return exc.code
            except Exception as exc:  # e.g. sqlite "database is locked": must fail the test
                return f"unexpected:{type(exc).__name__}:{exc}"

    with ThreadPoolExecutor(max_workers=10) as pool:
        outcomes = list(pool.map(worker, range(10)))

    assert outcomes.count("ok") == 3, outcomes
    assert outcomes.count("OUT_OF_STOCK") == 7, outcomes
    with prod_db() as session:
        slot = session.scalar(select(VendingSlot).where(VendingSlot.device_id == device_pk))
        assert slot.stock == 3
        assert slot.reserved_stock == 3
        assert session.get(Member, member_id).balance == 100_000 - 3 * PRICE
        pending = session.scalar(
            select(func.count())
            .select_from(Transaction)
            .where(Transaction.status == "PENDING_DISPENSE")
        )
        assert pending == 3


def test_parallel_payments_never_overdraw(prod_db):
    member_id, device_pk = _seed(prod_db, slot_stock=50, balance=6 * PRICE)
    barrier = threading.Barrier(10)

    def worker(index):
        with prod_db() as session:
            barrier.wait(timeout=10)
            try:
                VendingService(session).process_payment(
                    session, _device_auth(device_pk), _vend_request(index)
                )
                return "ok"
            except DomainError as exc:
                return exc.code
            except Exception as exc:
                return f"unexpected:{type(exc).__name__}:{exc}"

    with ThreadPoolExecutor(max_workers=10) as pool:
        outcomes = list(pool.map(worker, range(10)))

    assert outcomes.count("ok") == 6, outcomes
    assert outcomes.count("INSUFFICIENT_BALANCE") == 4, outcomes
    with prod_db() as session:
        assert session.get(Member, member_id).balance == 0


@pytest.mark.parametrize("flow", ["payment", "vending"])
def test_status_change_cannot_commit_inside_debit_window(prod_db, monkeypatch, flow):
    """Finding 4: the status read and the debit write must share one locked transaction.

    The pause sits after the in-transaction status check and before the first write of the
    debit. While it is held, another connection tries to suspend the member. With a write
    transaction that starts at BEGIN, that write must wait; with a deferred transaction it
    commits inside the window, and the debit would then run for a suspended member.
    """
    member_id, device_pk = _seed(prod_db, slot_stock=3, balance=100_000)
    if flow == "payment":
        module, target = payment_module, "assert_can_spend_online"
    else:
        module, target = vending_module, "reserve_unit"
    original = getattr(module, target)
    ready = threading.Event()
    release = threading.Event()

    def paused(*args, **kwargs):
        ready.set()
        assert release.wait(timeout=20)
        return original(*args, **kwargs)

    monkeypatch.setattr(module, target, paused)
    outcome: dict[str, object] = {}

    def run():
        with prod_db() as session:
            try:
                if flow == "payment":
                    PaymentService(session).process_payment(
                        session,
                        _device_auth(device_pk, "cashier"),
                        PaymentRequest(
                            txn_uuid="window-race-1",
                            uid=UID,
                            amount=PRICE,
                            ts=int(time.time()),
                            pin=PIN,
                        ),
                    )
                else:
                    VendingService(session).process_payment(
                        session, _device_auth(device_pk), _vend_request(1)
                    )
                outcome["result"] = "ok"
            except DomainError as exc:
                outcome["result"] = exc.code
            except Exception as exc:
                outcome["result"] = f"unexpected:{type(exc).__name__}:{exc}"

    def suspend():
        with prod_db() as session:
            session.get(Member, member_id).status = "SUSPENDED"
            session.commit()

    worker = threading.Thread(target=run)
    worker.start()
    assert ready.wait(timeout=10)
    suspender = threading.Thread(target=lambda: outcome.update(suspend=_try(suspend)))
    suspender.start()
    # Give the suspension write a chance to commit while the debit is paused.
    suspender.join(timeout=2)
    committed_inside_window = not suspender.is_alive() and outcome.get("suspend") is None
    release.set()
    worker.join(timeout=20)
    suspender.join(timeout=20)

    assert not committed_inside_window, "status change committed inside the debit window"
    assert outcome["result"] == "ok", outcome
    with prod_db() as session:
        # The suspension is serialised after the debit, so the debit is committed exactly once.
        assert session.get(Member, member_id).balance == 100_000 - PRICE


def _try(fn):
    try:
        fn()
        return None
    except Exception as exc:  # the write is expected to be blocked and fail with a lock error
        return exc
