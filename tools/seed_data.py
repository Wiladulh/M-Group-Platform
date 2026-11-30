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
from app.models import AdminUser, Member, Product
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
    members = seed_members()
    print(f"seed-data complete: {products} product(s), {members} member(s) created.")
    print("Development database only; do not run against production.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
