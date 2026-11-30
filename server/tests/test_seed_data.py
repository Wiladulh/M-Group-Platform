"""Development seed tests: product and vending-slot seeding is idempotent (tools/seed_data.py)."""

import sys
from pathlib import Path

from app.models import Base, Device, Product, VendingSlot
from app.security.device_token import generate_device_token, hash_device_token
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS_DIR))

import seed_data  # noqa: E402


def _factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'seed.db'}")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _vending(factory, device_id, slot_count):
    with factory.begin() as session:
        session.add(
            Device(
                device_id=device_id,
                name=device_id,
                type="vending",
                reported_mode="vending",
                slot_count=slot_count,
                token_hash=hash_device_token(generate_device_token()),
                status="ACTIVE",
                config_json="{}",
            )
        )


def test_seed_creates_products_and_slots_once(tmp_path):
    factory = _factory(tmp_path)
    _vending(factory, "VND-001", 5)
    _vending(factory, "VND-002", 5)
    assert seed_data.seed_products(factory) == 10
    assert seed_data.seed_vending_slots(factory) == 10
    # Second run must not duplicate anything.
    assert seed_data.seed_products(factory) == 0
    assert seed_data.seed_vending_slots(factory) == 0
    with factory() as session:
        slots = session.scalars(select(VendingSlot)).all()
        assert len(slots) == 10
        assert all(slot.product_id is not None and slot.stock == 8 for slot in slots)
        assert session.scalar(select(Product.id).where(Product.sku == "SKU-001")) is not None


def test_each_vending_gets_distinct_products(tmp_path):
    factory = _factory(tmp_path)
    _vending(factory, "VND-001", 5)
    _vending(factory, "VND-002", 5)
    seed_data.seed_products(factory)
    seed_data.seed_vending_slots(factory)
    with factory() as session:
        skus = {}
        for device_id in ("VND-001", "VND-002"):
            device = session.scalar(select(Device).where(Device.device_id == device_id))
            rows = session.execute(
                select(Product.sku)
                .join(VendingSlot, VendingSlot.product_id == Product.id)
                .where(VendingSlot.device_id == device.id)
            ).scalars()
            skus[device_id] = set(rows)
    assert skus["VND-001"].isdisjoint(skus["VND-002"])
