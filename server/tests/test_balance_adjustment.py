"""Balance adjustment: credit and debit as ADMIN ADJUSTMENT rows, never below zero."""

from app import db
from app.config import get_settings
from app.main import app
from app.models import AdminUser, AuditLog, Base, Member, Transaction
from app.security.encryption import blind_index_nik, encrypt_nik
from app.services.admin_auth import create_admin_session
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

NIK = "3201123456781234"


def _setup(tmp_path, monkeypatch, balance=20000):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'adj.db'}",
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
                username="adj-admin",
                display_name="Adj",
                password_hash=PasswordHasher().hash("CorrectHorseBatteryStaple!"),
                must_change_password=False,
            )
        )
        session.add(
            Member(
                id=1,
                member_code="MG-A00001",
                full_name="Rina",
                nik_enc=encrypt_nik(NIK),
                nik_idx=blind_index_nik(NIK),
                phone="081234567890",
                balance=balance,
            )
        )
    return engine, factory


def _client(factory):
    def override():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    from app.db import get_session

    app.dependency_overrides[get_session] = override
    client = TestClient(app)
    client.__enter__()
    session = factory()
    token, _ = create_admin_session(session, session.get(AdminUser, 1), "127.0.0.1", "pytest", 1440)
    session.commit()
    session.close()
    client.cookies.set(get_settings().session_cookie_name, token)
    return client


def _csrf(client) -> str:
    html = client.get("/admin/members/1/edit").text
    marker = 'name="csrf_token" value="'
    start = html.index(marker) + len(marker)
    return html[start : html.index('"', start)]


def _balance(factory) -> int:
    with factory() as session:
        return session.get(Member, 1).balance


def _post(client, data):
    return client.post("/admin/members/1/adjust", data=data, follow_redirects=False)


def teardown_function():
    app.dependency_overrides.clear()


def test_add_creates_admin_adjustment_row(tmp_path, monkeypatch):
    engine, factory = _setup(tmp_path, monkeypatch, balance=20000)
    try:
        client = _client(factory)
        response = _post(
            client,
            {
                "csrf_token": _csrf(client),
                "direction": "add",
                "amount": "5.000",
                "reason": "Salah input",
            },
        )
        assert response.status_code == 303
        assert _balance(factory) == 25000
        with factory() as session:
            row = session.scalar(select(Transaction).where(Transaction.type == "ADJUSTMENT"))
            assert row.direction == "CREDIT"
            assert row.source == "ADMIN"
            assert row.device_id is None
            assert row.performed_by_type == "ADMIN"
            assert row.balance_before == 20000
            assert row.balance_after == 25000
            assert row.note == "Salah input"
            assert session.scalar(select(AuditLog.action)) == "BALANCE_ADJUSTED"
        client.__exit__(None, None, None)
    finally:
        engine.dispose()


def test_subtract_cannot_make_balance_negative(tmp_path, monkeypatch):
    engine, factory = _setup(tmp_path, monkeypatch, balance=10000)
    try:
        client = _client(factory)
        response = _post(
            client,
            {
                "csrf_token": _csrf(client),
                "direction": "subtract",
                "amount": "10.001",
                "reason": "Koreksi",
            },
        )
        assert response.status_code == 303
        assert "Saldo%20tidak%20cukup" in response.headers["location"]
        assert _balance(factory) == 10000
        with factory() as session:
            assert (
                session.scalar(select(Transaction).where(Transaction.type == "ADJUSTMENT")) is None
            )
        client.__exit__(None, None, None)
    finally:
        engine.dispose()


def test_subtract_within_balance_reduces_and_records_debit(tmp_path, monkeypatch):
    engine, factory = _setup(tmp_path, monkeypatch, balance=10000)
    try:
        client = _client(factory)
        _post(
            client,
            {
                "csrf_token": _csrf(client),
                "direction": "subtract",
                "amount": "4000",
                "reason": "Pulsa ganda",
            },
        )
        assert _balance(factory) == 6000
        with factory() as session:
            row = session.scalar(select(Transaction).where(Transaction.type == "ADJUSTMENT"))
            assert row.direction == "DEBIT"
            assert row.balance_after == 6000
        client.__exit__(None, None, None)
    finally:
        engine.dispose()


def test_reason_and_amount_are_required(tmp_path, monkeypatch):
    engine, factory = _setup(tmp_path, monkeypatch, balance=10000)
    try:
        client = _client(factory)
        no_reason = _post(
            client,
            {"csrf_token": _csrf(client), "direction": "add", "amount": "1000", "reason": ""},
        )
        assert "Alasan" in no_reason.headers["location"]
        bad_amount = _post(
            client,
            {"csrf_token": _csrf(client), "direction": "add", "amount": "abc", "reason": "Koreksi"},
        )
        assert "angka" in bad_amount.headers["location"]
        zero = _post(
            client,
            {"csrf_token": _csrf(client), "direction": "add", "amount": "0", "reason": "Koreksi"},
        )
        assert "lebih%20dari%20nol" in zero.headers["location"]
        assert _balance(factory) == 10000
        client.__exit__(None, None, None)
    finally:
        engine.dispose()


def test_bad_csrf_is_forbidden(tmp_path, monkeypatch):
    engine, factory = _setup(tmp_path, monkeypatch, balance=10000)
    try:
        client = _client(factory)
        response = _post(
            client,
            {"csrf_token": "salah", "direction": "add", "amount": "1000", "reason": "Koreksi"},
        )
        assert response.status_code == 403
        assert _balance(factory) == 10000
        client.__exit__(None, None, None)
    finally:
        engine.dispose()
