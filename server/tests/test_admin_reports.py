"""Admin Reports: tabs, period rules, export, and shortfall resolution (spec §14.12)."""

import io
import re
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from app import db as app_db
from app.config import get_settings
from app.db import get_session
from app.main import app
from app.models import (
    AdminUser,
    AuditLog,
    Base,
    Device,
    DeviceEvent,
    Member,
    Product,
    ShortfallRecord,
    TopUpRequest,
    Transaction,
)
from app.services.admin_auth import create_admin_session
from app.services.admin_views import WIB
from app.services.reports import build_report, resolve_window
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
WIB_TODAY = datetime.now(WIB).date()
NOW = datetime.now(UTC).replace(tzinfo=None)


@pytest.fixture
def reports_app(monkeypatch) -> Iterator[tuple[TestClient, sessionmaker]]:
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
    with TestClient(app) as client:
        yield client, factory
    app.dependency_overrides.clear()
    engine.dispose()


@pytest.fixture
def admin(reports_app):
    client, factory = reports_app
    db = factory()
    user = AdminUser(
        id=1,
        username="report-admin",
        display_name="Report Admin",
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


def _window():
    """Two WIB days ending today: covers every row the seed creates."""
    return resolve_window("custom", WIB_TODAY - timedelta(days=1), WIB_TODAY, today=WIB_TODAY)


def _seed(factory):
    db = factory()
    cashier = Device(
        device_id="CSH-001", name="Kasir Utama", type="cashier", token_hash="h1", status="ACTIVE"
    )
    vending = Device(
        device_id="VND-001",
        name="Vending Lobi",
        type="vending",
        token_hash="h2",
        status="ACTIVE",
        slot_count=5,
    )
    db.add_all([cashier, vending])
    alice = Member(
        member_code="MG-A00001",
        full_name="Alice",
        nik_enc="x",
        nik_idx="a",
        phone="0811",
        balance=5000,
    )
    bob = Member(
        member_code="MG-A00002",
        full_name="Bob",
        nik_enc="x",
        nik_idx="b",
        phone="0822",
        balance=3000,
    )
    db.add_all([alice, bob])
    product = Product(sku="SKU-001", name="Air Mineral", price=4000, is_active=True)
    db.add(product)
    db.flush()
    items = f'{{"slot_no":1,"product_id":{product.id}}}'

    def txn(uuid_, member, type_, amount, **extra):
        direction = "CREDIT" if type_ in ("TOPUP", "REFUND") else "DEBIT"
        row = Transaction(
            txn_uuid=uuid_,
            member_id=member.id,
            type=type_,
            amount=amount,
            direction=direction,
            balance_before=0,
            balance_after=0,
            status=extra.pop("status", "COMPLETED"),
            source=extra.pop("source", "ONLINE"),
            occurred_at=extra.pop("occurred_at", NOW - timedelta(hours=1)),
            performed_by_type="DEVICE",
            **extra,
        )
        db.add(row)
        db.flush()
        return row

    pay1 = txn("t-pay-1", alice, "PAYMENT", 4000, device_id=vending.id, items_json=items)
    txn("t-pay-2", bob, "PAYMENT", 6000, device_id=cashier.id)
    txn("t-refund", bob, "REFUND", 1000, device_id=cashier.id)
    txn(
        "t-reject",
        alice,
        "PAYMENT",
        2000,
        status="REJECTED",
        device_id=cashier.id,
        reject_reason="CLOCK_SKEW_OFFLINE",
    )
    txn(
        "t-short",
        alice,
        "PAYMENT",
        3000,
        status="REJECTED",
        device_id=cashier.id,
        reject_reason="INSUFFICIENT_AT_SYNC",
    )
    txn(
        "t-inactive",
        bob,
        "PAYMENT",
        1500,
        device_id=vending.id,
        items_json=items,
        card_inactive_at_sync=True,
    )
    topup_txn = txn("t-topup", alice, "TOPUP", 10000, device_id=cashier.id, source="ADMIN")
    db.add(
        TopUpRequest(
            request_uuid="req-1",
            member_id=alice.id,
            amount=10000,
            status="COMPLETED",
            source="CASHIER",
            device_id=cashier.id,
            processed_by_type="OPERATOR",
            processed_by_id="1",
            txn_id=topup_txn.id,
        )
    )
    webui_txn = txn("t-topup-web", bob, "TOPUP", 5000, source="ADMIN")
    db.add(
        TopUpRequest(
            request_uuid="req-2",
            member_id=bob.id,
            amount=5000,
            status="COMPLETED",
            source="WEBUI",
            processed_by_type="ADMIN",
            processed_by_id="1",
            txn_id=webui_txn.id,
        )
    )
    db.add(
        ShortfallRecord(
            txn_uuid="t-short",
            device_id=cashier.id,
            member_id=alice.id,
            amount=3000,
            occurred_at=NOW - timedelta(hours=1),
            reason="insufficient at sync",
            status="OPEN",
        )
    )
    db.add_all(
        [
            DeviceEvent(
                device_id=vending.id, event="OFFLINE", at=NOW - timedelta(hours=2), duration_s=600
            ),
            DeviceEvent(
                device_id=vending.id,
                event="ONLINE",
                at=NOW - timedelta(hours=2) + timedelta(seconds=600),
            ),
        ]
    )
    cashier.last_seen_at = NOW
    vending.last_seen_at = NOW
    db.commit()
    ids = {"product": product.id, "pay1": pay1.id}
    db.close()
    return ids


def test_resolve_window_presets_and_custom_rules():
    today = date(2026, 12, 1)
    assert resolve_window("today", None, None, today=today).start_day == today
    assert resolve_window("yesterday", None, None, today=today).start_day == date(2026, 11, 30)
    seven = resolve_window("7d", None, None, today=today)
    assert (seven.start_day, seven.end_day) == (date(2026, 11, 25), today)
    thirty = resolve_window("30d", None, None, today=today)
    assert thirty.start_day == date(2026, 11, 2)
    custom = resolve_window("custom", date(2026, 11, 1), date(2026, 11, 3), today=today)
    assert (custom.period, custom.start_day, custom.end_day, custom.error) == (
        "custom",
        date(2026, 11, 1),
        date(2026, 11, 3),
        None,
    )
    too_long = resolve_window("custom", date(2025, 1, 1), date(2026, 12, 1), today=today)
    assert too_long.period == "7d" and "maksimal" in too_long.error
    inverted = resolve_window("custom", date(2026, 12, 2), date(2026, 12, 1), today=today)
    assert inverted.period == "7d" and inverted.error
    # The window is WIB days stored as UTC: 00:00 WIB is 17:00 UTC of the previous day.
    assert custom.start_utc == datetime(2026, 10, 31, 17, 0)


def test_transactions_group_by_date_totals(reports_app):
    _, factory = reports_app
    _seed(factory)
    db = factory()
    report = build_report(db, "transactions", _window(), group="date")
    summary = dict(report.summary)
    assert summary["Jumlah transaksi"] == "3"
    assert summary["Total pembayaran"] == "Rp 11.500"
    assert summary["Total refund"] == "Rp 1.000"
    assert summary["Penjualan bersih"] == "Rp 10.500"
    db.close()


def test_transactions_group_by_device_and_member(reports_app):
    _, factory = reports_app
    _seed(factory)
    db = factory()
    by_device = build_report(db, "transactions", _window(), group="device")
    labels = {row[0]: row for row in by_device.table.rows}
    # VND-001: pay-1 4000 + inactive 1500; CSH-001: pay-2 6000, refund 1000.
    assert labels["VND-001 · Vending Lobi"][1:] == [2, 5500, 0, 5500]
    assert labels["CSH-001 · Kasir Utama"][1:] == [1, 6000, 1000, 5000]
    by_member = build_report(db, "transactions", _window(), group="member")
    # Bob pays 7500 (6000 + 1500), Alice 4000. Highest payment first.
    assert by_member.table.rows[0][0] == "MG-A00002 · Bob"
    assert by_member.table.rows[0][2] == 7500
    assert by_member.table.rows[1][0] == "MG-A00001 · Alice"
    assert len(by_member.table.rows) <= 50
    db.close()


def test_topups_grouping_counts_webui_separately(reports_app):
    _, factory = reports_app
    setup = factory()
    setup.add(
        AdminUser(id=1, username="report-admin", display_name="Report Admin", password_hash="x")
    )
    setup.commit()
    setup.close()
    _seed(factory)
    db = factory()
    by_cashier = build_report(db, "topups", _window(), group="cashier")
    labels = {row[0]: (row[1], row[2]) for row in by_cashier.table.rows}
    assert labels["WebUI"] == (1, 5000)
    assert labels["CSH-001 · Kasir Utama"] == (1, 10000)
    by_admin = build_report(db, "topups", _window(), group="admin")
    assert [row[0] for row in by_admin.table.rows] == ["Report Admin"]
    assert dict(by_admin.summary)["Total nominal top-up"] == "Rp 15.000"
    db.close()


def test_balances_current_balance_and_search(reports_app):
    _, factory = reports_app
    _seed(factory)
    db = factory()
    report = build_report(db, "balances", _window(), sort="balance")
    rows = report.table.rows
    assert rows[0][1] == "Alice" and rows[0][2] == 5000
    assert rows[0][3] == 10000  # alice top-ups in period
    assert rows[0][4] == 4000  # alice completed payment in period
    assert dict(report.summary)["Saldo beredar (semua member)"] == "Rp 8.000"
    searched = build_report(db, "balances", _window(), q="bob")
    assert [r[1] for r in searched.table.rows] == ["Bob"]
    db.close()


def test_products_units_and_per_machine(reports_app):
    _, factory = reports_app
    _seed(factory)
    db = factory()
    report = build_report(db, "products", _window())
    total_row = next(r for r in report.table.rows if r[1] == "Semua mesin")
    assert total_row[0] == "SKU-001 · Air Mineral"
    assert total_row[2] == 2 and total_row[3] == 5500
    assert any(r[1] == "VND-001 · Vending Lobi" for r in report.table.rows)
    db.close()


def test_problem_queue_excludes_shortfall_and_inactive_lists_flagged(reports_app):
    _, factory = reports_app
    _seed(factory)
    db = factory()
    problems = build_report(db, "problems", _window())
    reasons = [row[3] for row in problems.table.rows]
    assert reasons == ["CLOCK_SKEW_OFFLINE"]
    inactive = build_report(db, "inactive", _window())
    assert dict(inactive.summary)["Total nominal"] == "Rp 1.500"
    db.close()


def test_shortfall_lists_open_records_with_ids(reports_app):
    _, factory = reports_app
    _seed(factory)
    db = factory()
    report = build_report(db, "shortfall", _window())
    assert report.table.rows[0][0].startswith("SF-")
    assert report.table.row_ids == [report.table.row_ids[0]]
    assert dict(report.summary)["OPEN (semua waktu)"] == "1 kasus · Rp 3.000"
    db.close()


def test_uptime_counts_outage_and_longest(reports_app):
    _, factory = reports_app
    _seed(factory)
    db = factory()
    report = build_report(db, "uptime", _window(), now=NOW)
    vending = next(r for r in report.table.rows if r[0] == "VND-001")
    assert vending[4] == 1  # disconnects
    assert vending[5] == 10.0  # longest outage in minutes
    assert vending[6] == 10.0  # total offline minutes
    assert 0 < vending[3] < 100
    db.close()


def test_balances_all_tabs_render_without_error(admin):
    client, factory = admin
    _seed(factory)
    for tab in (
        "transactions",
        "topups",
        "balances",
        "products",
        "shortfall",
        "problems",
        "inactive",
        "uptime",
    ):
        response = client.get(f"/admin/reports?tab={tab}&period=30d")
        assert response.status_code == 200, tab
        assert "Laporan" in response.text


def test_reports_page_requires_login(reports_app):
    client, _ = reports_app
    response = client.get("/admin/reports", follow_redirects=False)
    assert response.status_code in (302, 303, 307, 401)
    assert "Laporan" not in response.text


def test_custom_range_error_is_shown(admin):
    client, _ = admin
    response = client.get(
        "/admin/reports?tab=transactions&period=custom&from=2020-01-01&to=2026-12-01"
    )
    assert "maksimal" in response.text


def test_csv_export_has_bom_and_indonesian_headers(admin):
    client, factory = admin
    _seed(factory)
    response = client.get("/admin/reports/export?format=csv&tab=transactions&period=30d")
    assert response.status_code == 200
    assert response.content.startswith(b"\xef\xbb\xbf")
    assert "Kelompok" in response.content.decode("utf-8-sig")
    disposition = response.headers["content-disposition"]
    assert re.search(r'filename="mgroup-transaksi-\d{8}-\d{8}\.csv"', disposition)


def test_xlsx_export_has_one_sheet_per_tab(admin):
    client, factory = admin
    _seed(factory)
    response = client.get("/admin/reports/export?format=xlsx&period=30d")
    assert response.status_code == 200
    workbook = load_workbook(io.BytesIO(response.content))
    assert len(workbook.sheetnames) == 8
    assert "Shortfall dan Kerugian" in workbook.sheetnames


def test_export_rejects_unknown_format(admin):
    client, _ = admin
    assert client.get("/admin/reports/export?format=pdf").status_code == 400


def test_shortfall_resolve_requires_csrf(admin):
    client, factory = admin
    _seed(factory)
    response = client.post(
        "/admin/reports/shortfall/1/resolve", data={"note": "ok", "csrf_token": "bad"}
    )
    assert response.status_code == 403


def test_shortfall_resolve_requires_note_and_is_audited(admin):
    client, factory = admin
    _seed(factory)
    page = client.get("/admin/reports?tab=shortfall&period=30d")
    token = CSRF_RE.search(page.text).group(1)

    short = client.post(
        "/admin/reports/shortfall/1/resolve",
        data={"note": "ya", "csrf_token": token, "period": "30d"},
        follow_redirects=False,
    )
    assert short.status_code == 303 and "minimal" in short.headers["location"]

    done = client.post(
        "/admin/reports/shortfall/1/resolve",
        data={"note": "Dibayar tunai di kasir", "csrf_token": token, "period": "30d"},
        follow_redirects=False,
    )
    assert done.status_code == 303
    db = factory()
    record = db.get(ShortfallRecord, 1)
    assert record.status == "RESOLVED"
    assert record.resolution_note == "Dibayar tunai di kasir"
    assert record.resolved_by == 1
    audit = db.query(AuditLog).filter(AuditLog.action == "SHORTFALL_RESOLVED").one()
    assert audit.entity == "shortfall_record"
    db.close()

    again = client.post(
        "/admin/reports/shortfall/1/resolve",
        data={"note": "lagi", "csrf_token": token, "period": "30d"},
        follow_redirects=False,
    )
    assert "sudah" in again.headers["location"]
