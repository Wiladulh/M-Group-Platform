"""Device simulator scenarios run in-process against the real API (spec §16 acceptance test 14)."""

import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from app import db as app_db
from app.db import get_session
from app.main import app
from app.models import Base, Card, Device, Member, OfflineAllowance, Transaction
from app.security.device_token import generate_device_token, hash_device_token
from app.security.pins import hash_pin
from app.services.cache_version import bump_member_cache_version
from app.services.ledger import LedgerService
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS_DIR))
import device_simulator as sim  # noqa: E402

UID = "A1B2C3D4"
PIN = "4610"


@pytest.fixture
def env(monkeypatch) -> Iterator[tuple[TestClient, sessionmaker, str]]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    token = generate_device_token()

    with factory() as session:
        member = Member(
            member_code="MG-A00001", full_name="Sim Member", nik_enc="x", nik_idx="s", balance=0
        )
        device = Device(
            device_id="CSH-001",
            name="Cashier 001",
            type="cashier",
            token_hash=hash_device_token(token),
            status="ACTIVE",
            slot_count=0,
            config_json='{"offline_enabled":true}',
        )
        session.add_all([member, device])
        session.flush()
        session.add(Card(member_id=member.id, uid=UID, pin_hash=hash_pin(PIN), status="ACTIVE"))
        session.add(
            OfflineAllowance(
                member_id=member.id,
                device_id=device.id,
                amount=10_000,
                computed_at=datetime.now(UTC),
                version=1,
            )
        )
        session.commit()
        member_id = member.id
    LedgerService(factory()).credit(
        member_id,
        10_000,
        txn_uuid="sim-opening-balance",
        type="TOPUP",
        source="ADMIN",
        performed_by_type="SYSTEM",
        performed_by_id="TEST",
    )
    # Real top-ups bump the member cache version (see topup.py / admin_topup.py); mirror that here.
    with factory() as session:
        bump_member_cache_version(session, member_id)
        session.commit()

    def override_session():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_session] = override_session
    monkeypatch.setattr(app_db, "SessionLocal", factory)
    with TestClient(app, base_url="http://testserver") as client:
        # A card enters the device member cache only after a completed payment on that device,
        # so the first payment is an online one. Opening balance 10000 becomes 9000.
        opening = sim.pay_online(
            client, "CSH-001", token, txn_uuid="sim-opening-pay", uid=UID, amount=1000, pin=PIN
        )
        assert opening.status_code == 200, opening.text
        yield client, factory, token
    app.dependency_overrides.clear()
    engine.dispose()


def _balance(factory) -> int:
    with factory() as session:
        return session.scalar(select(Member.balance).where(Member.member_code == "MG-A00001"))


def test_offline_batch_applies_in_time_order_and_rejects_shortfall(env):
    client, factory, token = env
    checks = sim.offline_scenario(client, "CSH-001", token, UID, [3000, 4000, 9000], reverse=True)
    failures = [check for check in checks if not check[1]]
    assert not failures, failures
    assert _balance(factory) == 2000


def test_offline_batch_in_time_order_also_passes(env):
    client, factory, token = env
    checks = sim.offline_scenario(client, "CSH-001", token, UID, [3000, 4000, 9000], reverse=False)
    assert all(ok for _, ok, _ in checks), checks
    assert _balance(factory) == 2000


def test_offline_resend_never_debits_twice(env):
    client, factory, token = env
    checks = sim.offline_scenario(client, "CSH-001", token, UID, [2000])
    assert all(ok for _, ok, _ in checks), checks
    assert _balance(factory) == 7000
    with factory() as session:
        debits = session.scalars(
            select(Transaction).where(
                Transaction.type == "PAYMENT", Transaction.status == "COMPLETED"
            )
        ).all()
        # One opening online payment plus exactly one offline debit.
        assert len(debits) == 2


def test_online_payment_retry_with_same_txn_uuid_debits_once(env):
    client, factory, token = env
    first = sim.pay_online(
        client, "CSH-001", token, txn_uuid="online-1", uid=UID, amount=2000, pin=PIN
    )
    assert first.status_code == 200, first.text
    second = sim.pay_online(
        client, "CSH-001", token, txn_uuid="online-1", uid=UID, amount=2000, pin=PIN
    )
    assert second.status_code == 200, second.text
    assert _balance(factory) == 7000


def test_online_payment_wrong_pin_is_rejected_without_debit(env):
    client, factory, token = env
    response = sim.pay_online(
        client, "CSH-001", token, txn_uuid="online-bad", uid=UID, amount=2000, pin="0000"
    )
    assert response.status_code >= 400
    assert _balance(factory) == 9000


def test_offline_unknown_card_is_reported_not_silently_passed(env):
    client, _, token = env
    with pytest.raises(RuntimeError, match="member cache"):
        sim.offline_scenario(client, "CSH-001", token, "FFFFFFFF", [1000])
