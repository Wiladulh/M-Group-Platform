"""Admin Settings: profile, system information, parameters, and audit log (spec §14.13)."""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import distinct, select
from sqlalchemy.orm import Session

from app.db import get_session
from app.dependencies.admin import require_admin
from app.models import AuditLog
from app.routers.web import _token, _valid, templates
from app.services import audit_view, system_info
from app.services.parameters import PARAMETERS, ParameterError, current_values, save

router = APIRouter(prefix="/admin/settings", tags=["admin-settings"])
CSRF_CONTEXT = "admin-csrf:"


def _check_csrf(token: str | None) -> None:
    if not token or not _valid(token, CSRF_CONTEXT):
        raise HTTPException(status_code=403, detail="Token CSRF tidak valid")


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("")
@router.get("/")
def settings_root():
    return RedirectResponse("/admin/settings/profile", status_code=303)


@router.get("/profile")
def profile(request: Request, user=Depends(require_admin)):  # noqa: B008
    return templates.TemplateResponse(
        request,
        "admin/settings/profile.html",
        {"user": user, "active": "settings", "tab": "profile"},
    )


@router.get("/system")
def system(
    request: Request,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    return templates.TemplateResponse(
        request,
        "admin/settings/system.html",
        {"user": user, "active": "settings", "tab": "system", "info": system_info.gather(db)},
    )


def _param_rows(values: dict, submitted: dict | None = None) -> list[dict]:
    rows = []
    for p in PARAMETERS:
        current = (submitted or {}).get(p.key, values.get(p.key))
        rows.append(
            {
                "key": p.key,
                "label": p.label,
                "unit": p.unit,
                "help": p.help,
                "value": current,
                "choices": p.choices,
                "low": p.low,
                "high": p.high,
            }
        )
    return rows


def _params_page(
    request,
    user,
    db,
    *,
    error: str | None = None,
    submitted: dict | None = None,
    flash: str | None = None,
    status: int = 200,
):
    return templates.TemplateResponse(
        request,
        "admin/settings/parameters.html",
        {
            "user": user,
            "active": "settings",
            "tab": "parameters",
            "rows": _param_rows(current_values(db), submitted),
            "error": error,
            "flash": flash,
            "csrf_token": _token(CSRF_CONTEXT),
        },
        status_code=status,
    )


@router.get("/parameters")
def parameters_page(
    request: Request,
    flash: str | None = None,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    return _params_page(request, user, db, flash=flash)


@router.post("/parameters")
async def parameters_save(
    request: Request,
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    form = await request.form()
    _check_csrf(form.get("csrf_token"))
    raw = {p.key: form.get(p.key) for p in PARAMETERS}
    try:
        changed = save(db, raw, actor=user.username, ip=_ip(request))
        db.commit()
    except ParameterError as exc:
        db.rollback()
        return _params_page(request, user, db, error=str(exc), submitted=raw, status=422)
    message = f"{len(changed)} parameter disimpan" if changed else "Tidak ada perubahan"
    return _params_page(request, user, db, flash=message)


@router.get("/audit")
def audit_page(
    request: Request,
    actor: str | None = None,
    action: str | None = None,
    entity: str | None = None,
    date_from: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    page: int = Query(default=1, ge=1),
    user=Depends(require_admin),  # noqa: B008
    db: Session = Depends(get_session),  # noqa: B008
):
    filters = audit_view.Filters(
        actor=(actor or "").strip() or None,
        action=action or None,
        entity=(entity or "").strip() or None,
        date_from=date_from,
        date_to=date_to,
    )
    data = audit_view.query(db, filters, page)
    return templates.TemplateResponse(
        request,
        "admin/settings/audit.html",
        {
            "user": user,
            "active": "settings",
            "tab": "audit",
            "data": data,
            "filters": {
                "actor": filters.actor or "",
                "action": filters.action or "",
                "entity": filters.entity or "",
                "date_from": date_from or "",
                "date_to": date_to or "",
            },
            "actions": db.scalars(
                select(distinct(AuditLog.action)).order_by(AuditLog.action)
            ).all(),
        },
    )
