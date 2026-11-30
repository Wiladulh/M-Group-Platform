"""Development seed for M-Group Platform (spec §5).

Creates, without overwriting existing rows:
- 1 admin account from ADMIN_USERNAME / ADMIN_PASSWORD (via seed-minimal)
- 1 cashier and 2 vending devices (via seed-minimal, keys printed once)
- 10 products
- 20 members with balances funded through the top-up service (ledger stays consistent)

Development database only. Never run against production.

Usage (from repo root, with the server venv active and DATABASE_URL pointing at a dev DB):
    ADMIN_USERNAME=admin ADMIN_PASSWORD='...' python tools/seed_data.py
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
sys.path.insert(0, str(SERVER_DIR))

from app.cli import seed_minimal
from app.db import SessionLocal
from app.models import AdminUser, Device, Member, Product, VendingSlot
from app.schemas.member import MemberCreateForm
from app.services.admin_topup import AdminTopupService
from app.services.members import create_member
from sqlalchemy import func, select

PRODUCTS = (
    ("SKU-001", "Air Mineral 600ml", 4000),
    ("SKU-002", "Teh Botol 500ml", 6000),
    ("SKU-003", "Kopi Kaleng", 8000),
    ("SKU-004", "Biskuit Coklat", 5000),
    ("SKU-005", "Keripik Kentang", 7000),
    ("SKU-006", "Roti Sobek", 9000),
    ("SKU-007", "Susu UHT 250ml", 6500),
    ("SKU-008", "Permen Mint", 2000),
    ("SKU-009", "Energi Drink 250ml", 10000),
    ("SKU-010", "Mie Instan", 3500),
)

MEMBER_NAMES = (
    "Budi Santoso",
    "Siti Aminah",
    "Agus Setiawan",
    "Dewi Lestari",
    "Rizky Pratama",
    "Nur Hidayah",
    "Eko Prasetyo",
    "Rina Marlina",
    "Hendra Wijaya",
    "Yuni Astuti",
    "Fajar Nugroho",
    "Sri Wahyuni",
    "Dedi Kurniawan",
    "Lia Permata",
    "Andi Saputra",
    "Ratna Sari",
    "Bambang Hartono",
    "Ayu Lestari",
    "Wahyu Ramadhan",
    "Mega Anggraini",
)

TOPUP_AMOUNTS = (50_000, 100_000, 150_000, 200_000)


def seed_products(session_factory=SessionLocal) -> int:
    created = 0
    with session_factory() as session:
        for sku, name, price in PRODUCTS:
            if session.scalar(select(Product.id).where(Product.sku == sku)) is not None:
                continue
            session.add(Product(sku=sku, name=name, price=price, is_active=True))
            created += 1
        session.commit()
    return created


def seed_vending_slots(
    session_factory=SessionLocal, stock: int = 8, capacity: int = 10
) -> int:
    """Fill each vending device's slots 1..slot_count with products.

    VND-001 gets the first half of PRODUCTS and VND-002 the second half, so a
    catalog read shows distinct products per device. Existing slots are left alone.
    """
    created = 0
    with session_factory() as session:
        vendings = session.scalars(
            select(Device).where(Device.type == "vending").order_by(Device.device_id)
        ).all()
        if not vendings:
            raise RuntimeError(
                "Run seed_minimal before seed_vending_slots: no vending device exists."
            )
        skus = [sku for sku, _, _ in PRODUCTS]
        half = max(1, len(skus) // max(1, len(vendings)))
        for device_index, device in enumerate(vendings):
            device_skus = skus[device_index * half : (device_index + 1) * half] or skus
            for slot_no in range(1, (device.slot_count or 0) + 1):
                sku = device_skus[(slot_no - 1) % len(device_skus)]
                exists = session.scalar(
                    select(VendingSlot.id).where(
                        VendingSlot.device_id == device.id,
                        VendingSlot.slot_no == slot_no,
                    )
                )
                if exists is not None:
                    continue
                product_id = session.scalar(
                    select(Product.id).where(Product.sku == sku)
                )
                session.add(
                    VendingSlot(
                        device_id=device.id,
                        slot_no=slot_no,
                        product_id=product_id,
                        stock=stock,
                        capacity=capacity,
                    )
                )
                created += 1
        session.commit()
    return created


def seed_members(session_factory=SessionLocal, topups_per_member: int = 2) -> int:
    """Create members that do not yet exist and fund them via top-ups.

    NIKs are synthetic 16-digit values derived from the index; they are unique and
    not real identities.
    """
    created = 0
    with session_factory() as session:
        admin = session.scalar(select(AdminUser).order_by(AdminUser.id).limit(1))
        if admin is None:
            raise RuntimeError("Run seed_minimal before seed_members: no admin exists.")
        admin_id = admin.id
        existing = session.scalar(select(func.count(Member.id))) or 0
        session.rollback()

    if existing >= len(MEMBER_NAMES):
        return 0

    for index, name in enumerate(MEMBER_NAMES[existing:], start=existing + 1):
        nik = f"3275{index:012d}"
        phone = f"08123{index:07d}"
        data = MemberCreateForm(full_name=name, nik=nik, phone=phone)
        with session_factory() as session:
            member = create_member(session, data, actor="seed")
            session.commit()
            member_id = member.id
        created += 1

        service_session = session_factory()
        try:
            for amount in TOPUP_AMOUNTS[:topups_per_member]:
                service = AdminTopupService(service_session)
                service.create_topup(
                    member_id,
                    amount,
                    request_uuid=str(uuid.uuid4()),
                    note="seed",
                    performed_by_admin_id=admin_id,
                    ip=None,
                )
                service_session.expire_all()
        finally:
            service_session.close()
    return created


def main() -> int:
    env = os.environ
    if seed_minimal(environ=env) != 0:
        return 2
    products = seed_products()
    slots = seed_vending_slots()
    members = seed_members()
    print(
        f"seed-data complete: {products} product(s), {slots} vending slot(s), {members} member(s) created."
    )
    print("Development database only; do not run against production.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
