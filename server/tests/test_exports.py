"""CSV and XLSX exports for top-up and transactions lists (spec 14.8 and 14.9)."""

import io
import uuid
from datetime import UTC, datetime

from app import db
from app.config import get_settings
from app.db import get_session
from app.main import app
from app.models import AdminUser, Base, Card, Member
from app.security.encryption import blind_index_nik, encrypt_nik
from app.services.admin_auth import create_admin_session
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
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


def _topup(client, amount, request_uuid):
    html = client.get("/admin/members/1/edit").text
    marker = 'name="csrf_token" value="'
    start = html.index(marker) + len(marker)
    token = html[start : html.index('"', start)]
    return client.post(
        "/admin/topups/new",
        data={
            "csrf_token": token,
            "member_id": "1",
            "amount": amount,
            "note": "",
            "request_uuid": request_uuid,
        },
        follow_redirects=False,
    )


def test_transactions_csv_has_bom_headers_and_raw_numbers(tmp_path, monkeypatch):
    engine, _factory, client = _env(tmp_path, monkeypatch, balance=10000)
    try:
        _topup(client, "5000", str(uuid.uuid4()))
        response = client.get("/admin/transactions/export?format=csv&type=TOPUP")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert "attachment" in response.headers["content-disposition"]
        text = response.content.decode("utf-8")
        assert text.startswith("\ufeff")
        lines = text.lstrip("\ufeff").strip().splitlines()
        assert lines[0].startswith("No,ID Transaksi,Waktu (WIB)")
        assert "Top-up" in lines[1] and "Kredit" in lines[1]
        assert ",5000," in lines[1]
        assert "Rp" not in lines[1]
    finally:
        _teardown(engine, client)


def test_transactions_csv_respects_filters(tmp_path, monkeypatch):
    engine, _factory, client = _env(tmp_path, monkeypatch, balance=10000)
    try:
        _topup(client, "5000", str(uuid.uuid4()))
        response = client.get("/admin/transactions/export?format=csv&type=PAYMENT")
        lines = response.content.decode("utf-8-sig").strip().splitlines()
        assert len(lines) == 1
    finally:
        _teardown(engine, client)


def test_topups_xlsx_has_rupiah_format_and_rows(tmp_path, monkeypatch):
    engine, _factory, client = _env(tmp_path, monkeypatch, balance=10000)
    try:
        _topup(client, "5000", str(uuid.uuid4()))
        response = client.get("/admin/topups/export?format=xlsx")
        assert response.status_code == 200
        assert "spreadsheetml" in response.headers["content-type"]
        sheet = load_workbook(io.BytesIO(response.content)).active
        assert sheet.title == "Top Up"
        assert sheet["B1"].value == "ID Top-up"
        assert sheet["B2"].value.startswith("TU-")
        assert sheet["F2"].value == 5000
        assert sheet["F2"].number_format == '"Rp "#,##0'
        assert sheet.freeze_panes == "A2"
    finally:
        _teardown(engine, client)


def test_export_rejects_unknown_format_and_requires_login(tmp_path, monkeypatch):
    engine, _factory, client = _env(tmp_path, monkeypatch, balance=10000)
    try:
        bad = client.get("/admin/transactions/export?format=pdf")
        assert bad.status_code == 400
        client.cookies.clear()
        anonymous = client.get("/admin/transactions/export?format=csv", follow_redirects=False)
        assert anonymous.status_code == 303
    finally:
        _teardown(engine, client)
