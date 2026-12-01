"""Admin WebUI: Reports (spec 14.12) with period filter, CSV/XLSX export and shortfall resolution."""

from datetime import datetime
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from app.db import get_session
from app.dependencies.admin import require_admin
from app.models import ShortfallRecord
from app.routers.web import _token, _valid, templates
from app.services.admin_views import WIB, parse_date
from app.services.audit import log_admin_action
from app.services.exports import build_csv, build_xlsx_book
from app.services.reports import (
    BALANCE_SORTS,
    GROUPS,
    PERIODS,
    TAB_FILE,
    TAB_LABELS,
    TABS,
    Window,
    build_report,
    resolve_window,
)

router = APIRouter(tags=["admin-reports"])


def _params(request: Request) -> dict:
    qp = request.query_params
    tab = qp.get("tab", "transactions")
    return {
        "tab": tab if tab in TABS else "transactions",
        "period": qp.get("period", "7d"),
        "date_from": parse_date(qp.get("from")),
        "date_to": parse_date(qp.get("to")),
        "group": qp.get("group") or None,
        "sort": qp.get("sort", "name"),
        "q": qp.get("q", "").strip(),
    }


def _window(p: dict) -> Window:
    return resolve_window(p["period"], p["date_from"], p["date_to"])


def _query(p: dict, win: Window, **overrides) -> str:
    values = {
        "tab": p["tab"],
        "period": win.period,
        "from": win.start_day.isoformat(),
        "to": win.end_day.isoformat(),
        "group": p["group"] or "",
        "sort": p["sort"],
        "q": p["q"],
    }
    values.update(overrides)
    return urlencode({k: v for k, v in values.items() if v not in ("", None)})


@router.get("/admin/reports")
def reports_page(
    request: Request,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    p = _params(request)
    win = _window(p)
    report = build_report(db, p["tab"], win, group=p["group"], sort=p["sort"], q=p["q"])
    flash = request.query_params.get("flash")
    return templates.TemplateResponse(
        request,
        "admin/reports/index.html",
        {
            "user": user,
            "active": "reports",
            "csrf_token": _token("admin-csrf:"),
            "flash": flash,
            "notice": win.error or None,
            "report": report,
            "tab_label": TAB_LABELS[p["tab"]],
            "tabs": TAB_LABELS,
            "tab_links": {
                key: "/admin/reports?" + _query(p, win, tab=key, group="") for key in TABS
            },
            "periods": PERIODS,
            "groups": GROUPS.get(p["tab"], {}),
            "group": report.group,
            "sorts": BALANCE_SORTS,
            "sort": p["sort"],
            "q": p["q"],
            "filters": {"period": win.period, "date_from": win.start_day, "date_to": win.end_day},
            "period_label": f"{win.start_day:%d-%m-%Y} s/d {win.end_day:%d-%m-%Y}",
            "printed_at": datetime.now(WIB).strftime("%d-%m-%Y %H:%M WIB"),
            "display": report.table.display_rows(),
            "export_qs": _query(p, win),
        },
    )


@router.get("/admin/reports/export")
def reports_export(
    request: Request,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """CSV exports the current tab. XLSX exports every tab, one sheet each, with the same filters."""
    p = _params(request)
    fmt = request.query_params.get("format", "csv")
    win = _window(p)
    days = f"{win.start_day:%Y%m%d}-{win.end_day:%Y%m%d}"
    if fmt == "csv":
        report = build_report(db, p["tab"], win, group=p["group"], sort=p["sort"], q=p["q"])
        return Response(
            content=build_csv(report.table.headers, report.table.rows),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="mgroup-{TAB_FILE[p["tab"]]}-{days}.csv"'
            },
        )
    if fmt == "xlsx":
        sheets = []
        for key in TABS:
            rep = build_report(db, key, win, group=p["group"], sort=p["sort"], q=p["q"])
            sheets.append((TAB_LABELS[key], rep.table.headers, rep.table.rows, rep.table.money))
        return Response(
            content=build_xlsx_book(sheets),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="mgroup-laporan-{days}.xlsx"'},
        )
    raise HTTPException(status_code=400, detail="Format harus csv atau xlsx")


@router.post("/admin/reports/shortfall/{shortfall_id}/resolve")
def shortfall_resolve(
    request: Request,
    shortfall_id: int,
    note: str | None = Form(None),  # noqa: B008
    csrf_token: str | None = Form(None),  # noqa: B008
    period: str = Form("7d"),  # noqa: B008
    date_from: str | None = Form(None),  # noqa: B008
    date_to: str | None = Form(None),  # noqa: B008
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    """Mark an OPEN shortfall as resolved. A note is mandatory and the action is audited."""
    if not csrf_token or not _valid(csrf_token, "admin-csrf:"):
        raise HTTPException(status_code=403, detail="Token CSRF tidak valid")
    back_params = {
        "tab": "shortfall",
        "period": period if period in PERIODS else "7d",
        "from": date_from or "",
        "to": date_to or "",
    }
    back = "/admin/reports?" + urlencode({k: v for k, v in back_params.items() if v})

    def bounce(message: str) -> RedirectResponse:
        return RedirectResponse(f"{back}&flash={quote(message)}", status_code=303)

    cleaned = (note or "").strip()
    if len(cleaned) < 3:
        return bounce("Catatan penyelesaian wajib diisi (minimal 3 karakter)")
    record = db.get(ShortfallRecord, shortfall_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Kasus shortfall tidak ditemukan")
    if record.status != "OPEN":
        return bounce("Kasus ini sudah diselesaikan")
    ip = request.client.host if request.client else None
    before = {"status": record.status}
    record.status = "RESOLVED"
    record.resolved_by = user.id
    record.resolution_note = cleaned[:500]
    log_admin_action(
        db,
        actor_id=str(user.id),
        action="SHORTFALL_RESOLVED",
        entity="shortfall_record",
        entity_id=str(record.id),
        before=before,
        after={"status": "RESOLVED", "resolution_note": record.resolution_note},
        ip=ip,
    )
    db.commit()
    return bounce("Kasus shortfall ditandai selesai")
