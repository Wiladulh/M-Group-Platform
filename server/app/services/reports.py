"""Admin reports (spec 14.12): eight read-only tabs with a period filter, grouping and export.

Rows are aggregated here in Python for the selected range, never in the browser. Database
timestamps are naive UTC; day buckets and period bounds follow WIB (UTC+7) as the spec requires.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    AdminUser,
    Device,
    DeviceEvent,
    Member,
    Operator,
    Product,
    ShortfallRecord,
    TopUpRequest,
    Transaction,
)
from app.services.admin_views import WIB, fmt_wib, rp

TABS = (
    "transactions",
    "topups",
    "balances",
    "products",
    "shortfall",
    "problems",
    "inactive",
    "uptime",
)
TAB_LABELS = {
    "transactions": "Transaksi",
    "topups": "Top-up",
    "balances": "Saldo Member",
    "products": "Penjualan Produk",
    "shortfall": "Shortfall dan Kerugian",
    "problems": "Antrean Bermasalah",
    "inactive": "Kartu Nonaktif (Offline)",
    "uptime": "Uptime Perangkat",
}
TAB_FILE = {
    "transactions": "transaksi",
    "topups": "topup",
    "balances": "saldo-member",
    "products": "penjualan-produk",
    "shortfall": "shortfall",
    "problems": "antrean-bermasalah",
    "inactive": "kartu-nonaktif",
    "uptime": "uptime-perangkat",
}
PERIODS = {
    "today": "Hari ini",
    "yesterday": "Kemarin",
    "7d": "7 hari terakhir",
    "30d": "30 hari terakhir",
    "custom": "Kustom",
}
GROUPS = {
    "transactions": {"date": "Tanggal", "device": "Perangkat", "member": "Member (50 teratas)"},
    "topups": {"date": "Tanggal", "admin": "Admin", "operator": "Operator", "cashier": "Cashier"},
}
BALANCE_SORTS = {
    "name": "Nama",
    "uid": "UID",
    "balance": "Saldo",
    "topup": "Top-up",
    "usage": "Pemakaian",
}
MAX_CUSTOM_DAYS = 366
SHORTFALL_REASON = "INSUFFICIENT_AT_SYNC"


@dataclass(frozen=True)
class Window:
    period: str
    start_day: date
    end_day: date
    start_utc: datetime  # naive UTC, inclusive
    end_utc: datetime  # naive UTC, exclusive
    error: str | None = None


@dataclass
class Table:
    headers: list[str]
    rows: list[list[Any]]
    money: tuple[int, ...] = ()
    # Shortfall only: record id per row when the row can be resolved, else None.
    row_ids: list[int | None] | None = None

    def display_rows(self) -> list[list[str]]:
        out: list[list[str]] = []
        for row in self.rows:
            out.append(
                [
                    rp(value) if index in self.money else ("" if value is None else str(value))
                    for index, value in enumerate(row)
                ]
            )
        return out


@dataclass
class Report:
    tab: str
    window: Window
    group: str | None
    table: Table
    summary: list[tuple[str, str]] = field(default_factory=list)


def num(value: int | None) -> str:
    return f"{int(value or 0):,}".replace(",", ".")


def _naive(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


def _wib_day(value: datetime) -> date:
    return _naive(value).replace(tzinfo=UTC).astimezone(WIB).date()


def _utc_naive(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=WIB).astimezone(UTC).replace(tzinfo=None)


def resolve_window(
    period: str, date_from: date | None, date_to: date | None, today: date | None = None
) -> Window:
    """Return the WIB day range for a preset or custom period. Unknown or invalid input falls back to 7 days."""
    today = today or datetime.now(WIB).date()
    error = None
    if period == "today":
        start = end = today
    elif period == "yesterday":
        start = end = today - timedelta(days=1)
    elif period == "30d":
        start, end = today - timedelta(days=29), today
    elif period == "custom":
        if date_from and date_to and date_from <= date_to:
            if (date_to - date_from).days + 1 > MAX_CUSTOM_DAYS:
                error = f"Rentang kustom maksimal {MAX_CUSTOM_DAYS} hari. Memakai 7 hari terakhir."
                period = "7d"
                start, end = today - timedelta(days=6), today
            else:
                start, end = date_from, date_to
        else:
            error = "Rentang kustom tidak valid. Memakai 7 hari terakhir."
            period = "7d"
            start, end = today - timedelta(days=6), today
    else:
        period = "7d"
        start, end = today - timedelta(days=6), today
    return Window(
        period=period,
        start_day=start,
        end_day=end,
        start_utc=_utc_naive(start),
        end_utc=_utc_naive(end + timedelta(days=1)),
        error=error,
    )


def _device_labels(session: Session) -> dict[int, str]:
    return {d.id: f"{d.device_id} · {d.name}" for d in session.scalars(select(Device))}


def _member_labels(session: Session, ids) -> dict[int, tuple[str, str]]:
    ids = [i for i in ids if i is not None]
    if not ids:
        return {}
    return {
        m.id: (m.member_code, m.full_name)
        for m in session.scalars(select(Member).where(Member.id.in_(ids)))
    }


def _transactions(session: Session, win: Window, group: str) -> Report:
    rows = session.execute(
        select(
            Transaction.occurred_at,
            Transaction.device_id,
            Transaction.member_id,
            Transaction.type,
            Transaction.amount,
        ).where(
            Transaction.occurred_at >= win.start_utc,
            Transaction.occurred_at < win.end_utc,
            Transaction.status == "COMPLETED",
            Transaction.type.in_(("PAYMENT", "REFUND")),
        )
    ).all()
    buckets: dict[Any, list[int]] = {}  # key -> [payment count, payment total, refund total]
    total = [0, 0, 0]
    for occurred_at, device_id, member_id, type_, amount in rows:
        if group == "device":
            key = device_id
        elif group == "member":
            key = member_id
        else:
            key = _wib_day(occurred_at)
        bucket = buckets.setdefault(key, [0, 0, 0])
        if type_ == "PAYMENT":
            bucket[0] += 1
            bucket[1] += amount
            total[0] += 1
            total[1] += amount
        else:
            bucket[2] += amount
            total[2] += amount

    if group == "device":
        devices = _device_labels(session)

        def label(key):
            return devices.get(key, "Tanpa perangkat")

    elif group == "member":
        members = _member_labels(session, buckets.keys())

        def label(key):
            code, name = members.get(key, ("-", "Tanpa member"))
            return f"{code} · {name}"

    else:

        def label(key):
            return key.strftime("%d-%m-%Y")

    items = list(buckets.items())
    if group == "date":
        items.sort(key=lambda kv: kv[0], reverse=True)
    else:
        items.sort(key=lambda kv: kv[1][1], reverse=True)
        if group == "member":
            items = items[:50]
    out_rows = [[label(k), b[0], b[1], b[2], b[1] - b[2]] for k, b in items]
    table = Table(
        ["Kelompok", "Jumlah transaksi", "Total pembayaran", "Total refund", "Penjualan bersih"],
        out_rows,
        money=(2, 3, 4),
    )
    summary = [
        ("Jumlah transaksi", num(total[0])),
        ("Total pembayaran", rp(total[1])),
        ("Total refund", rp(total[2])),
        ("Penjualan bersih", rp(total[1] - total[2])),
    ]
    return Report("transactions", win, group, table, summary)


def _topups(session: Session, win: Window, group: str) -> Report:
    rows = session.execute(
        select(
            TopUpRequest.created_at,
            TopUpRequest.amount,
            TopUpRequest.source,
            TopUpRequest.device_id,
            TopUpRequest.processed_by_type,
            TopUpRequest.processed_by_id,
        ).where(
            TopUpRequest.created_at >= win.start_utc,
            TopUpRequest.created_at < win.end_utc,
            TopUpRequest.status == "COMPLETED",
        )
    ).all()
    buckets: dict[Any, list[int]] = {}  # key -> [count, total]
    total = [0, 0]
    for created_at, amount, source, device_id, by_type, by_id in rows:
        total[0] += 1
        total[1] += amount
        if group == "date":
            key = _wib_day(created_at)
        elif group == "admin":
            if by_type != "ADMIN":
                continue
            key = by_id
        elif group == "operator":
            if by_type != "OPERATOR":
                continue
            key = by_id
        else:
            # WebUI-source top-ups are counted as their own "WebUI" bucket.
            key = ("device", device_id) if source == "CASHIER" else ("webui", None)
        bucket = buckets.setdefault(key, [0, 0])
        bucket[0] += 1
        bucket[1] += amount

    if group == "admin":
        admins = {
            str(a.id): a.display_name or a.username for a in session.scalars(select(AdminUser))
        }

        def label(key):
            return admins.get(key, f"Admin #{key}")

    elif group == "operator":
        operators = {
            str(o.operator_no): f"{o.operator_no} · {o.nama}"
            for o in session.scalars(select(Operator))
        }

        def label(key):
            return operators.get(key, f"Operator {key}")

    elif group == "cashier":
        devices = _device_labels(session)

        def label(key):
            if key[0] == "webui":
                return "WebUI"
            return devices.get(key[1], "Tanpa perangkat")

    else:

        def label(key):
            return key.strftime("%d-%m-%Y")

    items = list(buckets.items())
    if group == "date":
        items.sort(key=lambda kv: kv[0], reverse=True)
    else:
        items.sort(key=lambda kv: kv[1][1], reverse=True)
    out_rows = [[label(k), b[0], b[1]] for k, b in items]
    table = Table(["Kelompok", "Jumlah top-up", "Total nominal"], out_rows, money=(2,))
    summary = [
        ("Jumlah top-up", num(total[0])),
        ("Total nominal top-up", rp(total[1])),
    ]
    return Report("topups", win, group, table, summary)


def _balances(session: Session, win: Window, sort: str, q: str) -> Report:
    members = list(session.scalars(select(Member).order_by(Member.member_code)))
    topups = dict(
        session.execute(
            select(TopUpRequest.member_id, func.sum(TopUpRequest.amount))
            .where(
                TopUpRequest.created_at >= win.start_utc,
                TopUpRequest.created_at < win.end_utc,
                TopUpRequest.status == "COMPLETED",
            )
            .group_by(TopUpRequest.member_id)
        ).all()
    )
    usage = dict(
        session.execute(
            select(Transaction.member_id, func.sum(Transaction.amount))
            .where(
                Transaction.occurred_at >= win.start_utc,
                Transaction.occurred_at < win.end_utc,
                Transaction.status == "COMPLETED",
                Transaction.type == "PAYMENT",
            )
            .group_by(Transaction.member_id)
        ).all()
    )
    needle = q.lower()
    rows: list[list[Any]] = []
    for m in members:
        haystack = f"{m.member_code} {m.full_name} {m.phone or ''}".lower()
        if needle and needle not in haystack:
            continue
        rows.append(
            [
                m.member_code,
                m.full_name,
                m.balance,
                int(topups.get(m.id) or 0),
                int(usage.get(m.id) or 0),
            ]
        )
    sort_keys = {
        "uid": lambda r: r[0],
        "balance": lambda r: -r[2],
        "topup": lambda r: -r[3],
        "usage": lambda r: -r[4],
    }
    rows.sort(key=sort_keys.get(sort, lambda r: r[1].lower()))
    table = Table(
        ["UID member", "Nama", "Saldo sekarang", "Total top-up (periode)", "Pemakaian (periode)"],
        rows,
        money=(2, 3, 4),
    )
    summary = [
        ("Saldo beredar (semua member)", rp(sum(m.balance for m in members))),
        ("Jumlah member", num(len(members))),
        ("Ditampilkan", num(len(rows))),
    ]
    return Report("balances", win, None, table, summary)


def _products(session: Session, win: Window) -> Report:
    rows = session.execute(
        select(Transaction.device_id, Transaction.amount, Transaction.items_json).where(
            Transaction.occurred_at >= win.start_utc,
            Transaction.occurred_at < win.end_utc,
            Transaction.status == "COMPLETED",
            Transaction.type == "PAYMENT",
        )
    ).all()
    # product_id -> {"units", "revenue", "devices": {device_id: [units, revenue]}}
    agg: dict[int | None, dict[str, Any]] = {}
    total_units = 0
    total_revenue = 0
    for device_id, amount, items_json in rows:
        product_id = None
        if items_json:
            try:
                product_id = json.loads(items_json).get("product_id")
            except (ValueError, AttributeError):
                product_id = None
        entry = agg.setdefault(product_id, {"units": 0, "revenue": 0, "devices": {}})
        entry["units"] += 1
        entry["revenue"] += amount
        per_device = entry["devices"].setdefault(device_id, [0, 0])
        per_device[0] += 1
        per_device[1] += amount
        total_units += 1
        total_revenue += amount

    products = {p.id: f"{p.sku} · {p.name}" for p in session.scalars(select(Product))}
    devices = _device_labels(session)

    def product_label(pid):
        return products.get(pid, "Tanpa produk") if pid is not None else "Tanpa produk"

    out_rows: list[list[Any]] = []
    for pid in sorted(agg, key=lambda k: product_label(k)):
        entry = agg[pid]
        label = product_label(pid)
        out_rows.append([label, "Semua mesin", entry["units"], entry["revenue"]])
        for device_id in sorted(entry["devices"], key=lambda d: devices.get(d, "")):
            units, revenue = entry["devices"][device_id]
            out_rows.append([label, devices.get(device_id, "Tanpa perangkat"), units, revenue])
    table = Table(["Produk", "Perangkat", "Unit terjual", "Pendapatan"], out_rows, money=(3,))
    summary = [
        ("Unit terjual", num(total_units)),
        ("Pendapatan", rp(total_revenue)),
    ]
    return Report("products", win, None, table, summary)


def _shortfall(session: Session, win: Window) -> Report:
    records = list(
        session.scalars(
            select(ShortfallRecord)
            .where(
                ShortfallRecord.occurred_at >= win.start_utc,
                ShortfallRecord.occurred_at < win.end_utc,
            )
            .order_by(ShortfallRecord.occurred_at.desc())
        )
    )
    open_count, open_sum = session.execute(
        select(
            func.count(ShortfallRecord.id), func.coalesce(func.sum(ShortfallRecord.amount), 0)
        ).where(ShortfallRecord.status == "OPEN")
    ).one()
    devices = _device_labels(session)
    members = _member_labels(session, {r.member_id for r in records})
    rows: list[list[Any]] = []
    row_ids: list[int | None] = []
    for r in records:
        code, name = members.get(r.member_id, ("-", "-"))
        rows.append(
            [
                f"SF-{r.id:06d}",
                fmt_wib(r.occurred_at),
                f"{code} · {name}",
                devices.get(r.device_id, "-"),
                r.amount,
                r.reason,
                r.status,
                r.resolution_note or "",
            ]
        )
        row_ids.append(r.id if r.status == "OPEN" else None)
    open_in_period = [r for r in records if r.status == "OPEN"]
    table = Table(
        [
            "ID",
            "Waktu (WIB)",
            "Member",
            "Perangkat",
            "Jumlah",
            "Alasan",
            "Status",
            "Catatan penyelesaian",
        ],
        rows,
        money=(4,),
        row_ids=row_ids,
    )
    summary = [
        ("OPEN (semua waktu)", f"{num(open_count)} kasus · {rp(open_sum)}"),
        ("Kasus pada periode", num(len(records))),
        (
            "OPEN pada periode",
            f"{num(len(open_in_period))} kasus · {rp(sum(r.amount for r in open_in_period))}",
        ),
    ]
    return Report("shortfall", win, None, table, summary)


def _problems(session: Session, win: Window) -> Report:
    rows = session.execute(
        select(
            Transaction.occurred_at,
            Transaction.device_id,
            Transaction.member_id,
            Transaction.reject_reason,
            Transaction.txn_uuid,
        )
        .where(
            Transaction.occurred_at >= win.start_utc,
            Transaction.occurred_at < win.end_utc,
            Transaction.status == "REJECTED",
            or_(
                Transaction.reject_reason.is_(None),
                Transaction.reject_reason != SHORTFALL_REASON,
            ),
        )
        .order_by(Transaction.occurred_at.desc())
    ).all()
    devices = _device_labels(session)
    members = _member_labels(session, {r[2] for r in rows})
    out_rows = []
    for occurred_at, device_id, member_id, reason, txn_uuid in rows:
        code, name = members.get(member_id, ("-", "-"))
        out_rows.append(
            [
                fmt_wib(occurred_at),
                devices.get(device_id, "-"),
                f"{code} · {name}",
                reason or "-",
                txn_uuid,
            ]
        )
    table = Table(["Waktu (WIB)", "Perangkat", "Member", "Alasan", "ID transaksi"], out_rows)
    summary = [("Ditolak pada periode", num(len(out_rows)))]
    return Report("problems", win, None, table, summary)


def _inactive(session: Session, win: Window) -> Report:
    rows = session.execute(
        select(
            Transaction.occurred_at,
            Transaction.device_id,
            Transaction.member_id,
            Transaction.type,
            Transaction.amount,
            Transaction.status,
        )
        .where(
            Transaction.occurred_at >= win.start_utc,
            Transaction.occurred_at < win.end_utc,
            Transaction.card_inactive_at_sync.is_(True),
        )
        .order_by(Transaction.occurred_at.desc())
    ).all()
    devices = _device_labels(session)
    members = _member_labels(session, {r[2] for r in rows})
    out_rows = []
    total = 0
    for occurred_at, device_id, member_id, type_, amount, status in rows:
        code, name = members.get(member_id, ("-", "-"))
        total += amount
        out_rows.append(
            [
                fmt_wib(occurred_at),
                f"{code} · {name}",
                devices.get(device_id, "-"),
                type_,
                amount,
                status,
            ]
        )
    table = Table(
        ["Waktu (WIB)", "Member", "Perangkat", "Jenis", "Jumlah", "Status"],
        out_rows,
        money=(4,),
    )
    summary = [
        ("Transaksi kartu nonaktif", num(len(out_rows))),
        ("Total nominal", rp(total)),
    ]
    return Report("inactive", win, None, table, summary)


def _uptime(session: Session, win: Window, now: datetime) -> Report:
    devices = list(session.scalars(select(Device).order_by(Device.device_id)))
    events = session.scalars(
        select(DeviceEvent).where(
            DeviceEvent.event == "OFFLINE",
            DeviceEvent.at >= win.start_utc,
            DeviceEvent.at < win.end_utc,
        )
    ).all()
    by_device: dict[int, list[DeviceEvent]] = {}
    for ev in events:
        by_device.setdefault(ev.device_id, []).append(ev)

    observed_end = min(win.end_utc, now)
    future = now <= win.start_utc
    denom = max((observed_end - win.start_utc).total_seconds(), 1.0)
    out_rows: list[list[Any]] = []
    uptimes: list[float] = []
    disconnects = 0
    for device in devices:
        dev_events = by_device.get(device.id, [])
        if future or (device.last_seen_at is None and not dev_events):
            out_rows.append(
                [device.device_id, device.name, device.type.capitalize(), "-", 0, "-", "-"]
            )
            continue
        outages: list[float] = []
        for ev in dev_events:
            if ev.duration_s is not None:
                seconds = float(ev.duration_s)
            else:
                # Outage still open: it runs until the end of the observed window.
                seconds = max(0.0, (observed_end - _naive(ev.at)).total_seconds())
            outages.append(min(seconds, denom))
        offline_total = sum(outages)
        uptime = round(max(0.0, denom - offline_total) / denom * 100, 2)
        uptimes.append(uptime)
        disconnects += len(outages)
        longest = max(outages) if outages else 0.0
        out_rows.append(
            [
                device.device_id,
                device.name,
                device.type.capitalize(),
                uptime,
                len(outages),
                round(longest / 60, 1),
                round(offline_total / 60, 1),
            ]
        )
    table = Table(
        [
            "Perangkat",
            "Nama",
            "Tipe",
            "Uptime (%)",
            "Jumlah putus",
            "Terlama (menit)",
            "Total offline (menit)",
        ],
        out_rows,
    )
    average = f"{sum(uptimes) / len(uptimes):.2f} %" if uptimes else "-"
    summary = [
        ("Perangkat dihitung", num(len(uptimes))),
        ("Rata-rata uptime", average),
        ("Total putus koneksi", num(disconnects)),
    ]
    return Report("uptime", win, None, table, summary)


def build_report(
    session: Session,
    tab: str,
    win: Window,
    *,
    group: str | None = None,
    sort: str = "name",
    q: str = "",
    now: datetime | None = None,
) -> Report:
    """Build one report tab for the window. Unknown tab names fall back to Transactions."""
    now = now or datetime.now(UTC).replace(tzinfo=None)
    if tab == "topups":
        g = group if group in GROUPS["topups"] else "date"
        return _topups(session, win, g)
    if tab == "balances":
        return _balances(session, win, sort if sort in BALANCE_SORTS else "name", q.strip())
    if tab == "products":
        return _products(session, win)
    if tab == "shortfall":
        return _shortfall(session, win)
    if tab == "problems":
        return _problems(session, win)
    if tab == "inactive":
        return _inactive(session, win)
    if tab == "uptime":
        return _uptime(session, win, now)
    g = group if group in GROUPS["transactions"] else "date"
    return _transactions(session, win, g)
