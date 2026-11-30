"""Admin WebUI top-up and transaction pages: create, idempotency, reverse, filters, and detail."""

import uuid
from datetime import UTC, datetime

from app import db
from app.config import get_settings
from app.db import get_session
from app.main import app
from app.models import AdminUser, Base, Card, Member, TopUpRequest, Transaction
from app.security.encryption import blind_index_nik, encrypt_nik
from app.services.admin_auth import create_admin_session
from app.services.admin_views import naive_utc_range, parse_topup_ref, parse_txn_ref, rp
from app.services.cache_version import get_member_cache_version
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

NIK = "3201123456781234"


def _env(tmp_path, monkeypatch, balance=10000):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'ledger.db'}",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(db, "SessionLocal", factory)
    with factory.begin() as session:
        session.add(
            AdminUser(
                id=1,
                username="ledger-admin",
                display_name="Ledger",
                password_hash=PasswordHasher().hash("CorrectHorseBatteryStaple!"),
                must_change_password=False,
            )
        )
        session.add(
            Member(
                id=1,
                member_code="MG-A00001",
                full_name="Dewi Lestari",
                nik_enc=encrypt_nik(NIK),
                nik_idx=blind_index_nik(NIK),
                phone="081234567890",
                balance=balance,
            )
        )

    with factory.begin() as session:
        session.add(
            Card(
                id=1,
                member_id=1,
                uid="04A1B2C3",
                pin_hash="x",
                status="ACTIVE",
                bound_at=datetime(2026, 11, 1, tzinfo=UTC),
            )
        )

    def override():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_session] = override
    client = TestClient(app)
    client.__enter__()
    session = factory()
    token, _ = create_admin_session(session, session.get(AdminUser, 1), "127.0.0.1", "pytest", 1440)
    session.commit()
    session.close()
    client.cookies.set(get_settings().session_cookie_name, token)
    return engine, factory, client


def _teardown(engine, client):
    client.__exit__(None, None, None)
    app.dependency_overrides.clear()
    engine.dispose()


def _csrf(client) -> str:
    html = client.get("/admin/members/1/edit").text
    marker = 'name="csrf_token" value="'
    start = html.index(marker) + len(marker)
    return html[start : html.index('"', start)]


def _balance(factory) -> int:
    with factory() as session:
        return session.get(Member, 1).balance


def _topup(client, amount, request_uuid, csrf=None):
    return client.post(
        "/admin/topups/new",
        data={
            "csrf_token": csrf or _csrf(client),
            "member_id": "1",
            "amount": amount,
            "note": "",
            "request_uuid": request_uuid,
        },
        follow_redirects=False,
    )


def test_topup_page_requires_login(tmp_path, monkeypatch):
    engine, _factory, client = _env(tmp_path, monkeypatch)
    try:
        client.cookies.clear()
        response = client.get("/admin/topups", follow_redirects=False)
        assert response.status_code == 303
    finally:
        _teardown(engine, client)


def test_topup_success_credits_balance_and_creates_row(tmp_path, monkeypatch):
    engine, factory, client = _env(tmp_path, monkeypatch, balance=10000)
    try:
        response = _topup(client, "5.000", str(uuid.uuid4()))
        assert response.status_code == 303
        assert response.headers["location"].startswith("/admin/topups/TU-")
        assert _balance(factory) == 15000
        with factory() as session:
            row = session.scalar(select(TopUpRequest))
            assert row.status == "COMPLETED"
            assert row.source == "WEBUI"
            assert row.processed_by_type == "ADMIN"
            txn = session.get(Transaction, row.txn_id)
            assert txn.type == "TOPUP" and txn.direction == "CREDIT"
            assert txn.balance_before == 10000 and txn.balance_after == 15000
        assert get_member_cache_version_value(factory) > 0
    finally:
        _teardown(engine, client)


def get_member_cache_version_value(factory) -> int:
    session = factory()
    try:
        return get_member_cache_version(session)
    finally:
        session.close()


def test_resubmitting_same_request_does_not_credit_twice(tmp_path, monkeypatch):
    engine, factory, client = _env(tmp_path, monkeypatch, balance=10000)
    try:
        request_uuid = str(uuid.uuid4())
        _topup(client, "5000", request_uuid)
        _topup(client, "5000", request_uuid)
        assert _balance(factory) == 15000
        with factory() as session:
            assert len(session.scalars(select(TopUpRequest)).all()) == 1
    finally:
        _teardown(engine, client)


def test_topup_rules_are_enforced(tmp_path, monkeypatch):
    engine, factory, client = _env(tmp_path, monkeypatch, balance=10000)
    try:
        not_multiple = _topup(client, "5500", str(uuid.uuid4()))
        below_min = _topup(client, "1000", str(uuid.uuid4()))
        assert "kelipatan" in not_multiple.headers["location"]
        assert "Minimal" in below_min.headers["location"]
        assert _balance(factory) == 10000
    finally:
        _teardown(engine, client)


def test_reverse_topup_when_balance_covers_it(tmp_path, monkeypatch):
    engine, factory, client = _env(tmp_path, monkeypatch, balance=10000)
    try:
        _topup(client, "5000", str(uuid.uuid4()))
        with factory() as session:
            topup_id = session.scalar(select(TopUpRequest.id))
        response = client.post(
            f"/admin/topups/TU-{topup_id:06d}/reverse",
            data={"csrf_token": _csrf(client), "reason": "Salah input"},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert _balance(factory) == 10000
        with factory() as session:
            assert session.get(TopUpRequest, topup_id).status == "REVERSED"
    finally:
        _teardown(engine, client)


def test_reverse_refused_when_balance_already_spent(tmp_path, monkeypatch):
    engine, factory, client = _env(tmp_path, monkeypatch, balance=10000)
    try:
        _topup(client, "5000", str(uuid.uuid4()))
        with factory.begin() as session:
            member = session.get(Member, 1)
            member.balance = 2000
        with factory() as session:
            topup_id = session.scalar(select(TopUpRequest.id))
        response = client.post(
            f"/admin/topups/TU-{topup_id:06d}/reverse",
            data={"csrf_token": _csrf(client), "reason": "Coba batal"},
            follow_redirects=False,
        )
        assert "Gunakan%20Koreksi%20Saldo" in response.headers["location"]
        with factory() as session:
            assert session.get(TopUpRequest, topup_id).status == "COMPLETED"
    finally:
        _teardown(engine, client)


def test_topup_list_and_detail_render(tmp_path, monkeypatch):
    engine, factory, client = _env(tmp_path, monkeypatch, balance=10000)
    try:
        _topup(client, "5000", str(uuid.uuid4()))
        listing = client.get("/admin/topups?period=30d")
        assert listing.status_code == 200
        assert "Dewi Lestari" in listing.text
        assert "1 top-up selesai" in listing.text
        with factory() as session:
            topup_id = session.scalar(select(TopUpRequest.id))
        detail = client.get(f"/admin/topups/TU-{topup_id:06d}")
        assert detail.status_code == 200
        assert "Rp 15.000" in detail.text
        assert client.get("/admin/topups/TU-999999").status_code == 404
    finally:
        _teardown(engine, client)


def test_new_form_search_and_preview_render(tmp_path, monkeypatch):
    engine, _factory, client = _env(tmp_path, monkeypatch, balance=10000)
    try:
        search = client.get("/admin/topups/new?q=Dewi")
        assert "Dewi Lestari" in search.text
        form = client.get("/admin/topups/new?member=1")
        assert form.status_code == 200
        assert "Rp 10.000" in form.text
        assert "••••B2C3" in form.text
    finally:
        _teardown(engine, client)


def test_transactions_list_filters_and_detail(tmp_path, monkeypatch):
    engine, factory, client = _env(tmp_path, monkeypatch, balance=10000)
    try:
        _topup(client, "5000", str(uuid.uuid4()))
        listing = client.get("/admin/transactions?period=30d&type=TOPUP&status=COMPLETED")
        assert listing.status_code == 200
        assert "Dewi Lestari" in listing.text
        assert "+Rp 5.000" in listing.text
        assert "1 transaksi selesai" in listing.text
        empty = client.get("/admin/transactions?period=30d&type=PAYMENT")
        assert "Tidak ada transaksi" in empty.text
        with factory() as session:
            txn_id = session.scalar(select(Transaction.id))
        detail = client.get(f"/admin/transactions/T-{txn_id:06d}")
        assert detail.status_code == 200
        assert "Rp 10.000" in detail.text and "Rp 15.000" in detail.text
        assert client.get("/admin/transactions/T-999999").status_code == 404
    finally:
        _teardown(engine, client)


def test_helpers_parse_refs_and_ranges():
    assert parse_topup_ref("TU-000123") == 123
    assert parse_topup_ref("abc") is None
    assert parse_txn_ref("t-000007") == 7
    assert rp(15000) == "Rp 15.000"
    start, end = naive_utc_range("custom", None, None)
    assert start < end
    assert start.tzinfo is None
