"""Sales activity from the Sunset Call Dashboard: lead exchanges, lead dials and junk leads.

* ``GET /crm/sales-activity?kind=exchange|dial``: the list, scoped like leads: your own rows
  (you dialled, received or gave the lead), your team's when you lead an active team, rows on
  leads you can see, or all with View All.
* ``GET /crm/sales-activity/fetch-status`` and ``POST /crm/sales-activity/fetch`` (Refresh).
* ``POST /crm/sales-activity/delete`` (CRM delete permission): the picked rows, or every row
  matching the filters. Deleted rows are not imported again.

Rows are pulled by ``app/services/sales_activity_fetch.py``.
"""

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.utils import count_query, page_dict
from app.api.v1.crm.common import lead_team_ids, scoped_lead_ids, team_member_ids
from app.core.audit import record_audit
from app.core.clock import utc_bounds_for_local_dates
from app.core.database import get_db, now_utc
from app.core.permissions import can_view_all
from app.models import CrmLead, CrmSalesActivity, User

router = APIRouter()
GROUP = "crm"
Kind = Literal["exchange", "dial", "junk"]


def activity_scope(stmt: Any, db: Session, user: User) -> Any:
    if can_view_all(db, user, GROUP):
        return stmt
    people = [user.id, *team_member_ids(db, lead_team_ids(db, user))]
    return stmt.where(
        or_(
            CrmSalesActivity.user_id.in_(people),
            CrmSalesActivity.from_user_id.in_(people),
            CrmSalesActivity.by_user_id.in_(people),
            CrmSalesActivity.lead_id.in_(scoped_lead_ids(db, user)),
        )
    )


def _payload(row: CrmSalesActivity, lead: CrmLead | None, names: dict[str, str]) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "external_id": row.external_id,
        "happened_at": row.happened_at.isoformat() if row.happened_at else None,
        "lead_id": row.lead_id,
        "lead_code": lead.lead_code if lead else row.lead_code,
        "customer_name": row.customer_name or (lead.name if lead else None),
        "customer_mobile": row.customer_mobile,
        "user_id": row.user_id,
        "job_id": row.job_id,
        "employee_name": names.get(row.user_id or "") or row.employee_name,
        "from_user_id": row.from_user_id,
        "from_job_id": row.from_job_id,
        "from_name": names.get(row.from_user_id or "") or row.from_name,
        "by_user_id": row.by_user_id,
        "by_job_id": row.by_job_id,
        "by_name": names.get(row.by_user_id or "") or row.by_name,
        "duration_sec": row.duration_sec,
        "result": row.result,
        "connected": row.connected,
        "note": row.note,
    }


@router.get("/sales-activity/fetch-status")
def sales_activity_fetch_status(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission(GROUP, "view")),
):
    from app.services import sales_activity_fetch

    return sales_activity_fetch.status(db)


@router.post("/sales-activity/fetch")
def fetch_sales_activity_now(
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    """Pull new lead exchanges and dials from the Call Dashboard now (the Refresh button)."""
    from app.services import sales_activity_fetch

    return sales_activity_fetch.fetch_activity(db, trigger="manual", actor_id=user.id)


def _filtered(
    db: Session,
    user: User,
    kind: str,
    date_from: date | None,
    date_to: date | None,
    job_id: str | None,
    search: str | None,
) -> Any:
    """The rows of one tab the user can see, without the connected filter."""
    stmt = activity_scope(
        select(CrmSalesActivity).where(CrmSalesActivity.kind == kind, CrmSalesActivity.is_deleted.is_(False)), db, user
    )
    if date_from or date_to:
        start, end = utc_bounds_for_local_dates(db, date_from, date_to)
        if start is not None:
            stmt = stmt.where(CrmSalesActivity.happened_at >= start)
        if end is not None:
            stmt = stmt.where(CrmSalesActivity.happened_at < end)
    if job_id and job_id.strip():
        code = job_id.strip().upper()
        stmt = stmt.where(
            or_(
                func.upper(CrmSalesActivity.job_id) == code,
                func.upper(CrmSalesActivity.from_job_id) == code,
                func.upper(CrmSalesActivity.by_job_id) == code,
            )
        )
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                CrmSalesActivity.customer_name.ilike(term),
                CrmSalesActivity.customer_mobile.ilike(term),
                CrmSalesActivity.lead_code.ilike(term),
                CrmSalesActivity.employee_name.ilike(term),
                CrmSalesActivity.from_name.ilike(term),
                CrmSalesActivity.job_id.ilike(term),
                CrmSalesActivity.from_job_id.ilike(term),
                CrmSalesActivity.by_name.ilike(term),
            )
        )
    return stmt


@router.get("/sales-activity")
def list_sales_activity(
    kind: Kind = Query("dial"),
    page: int = Query(1, ge=1, le=100_000),
    page_size: int = Query(25, ge=1, le=200),
    date_from: date | None = None,
    date_to: date | None = None,
    job_id: str | None = Query(default=None, max_length=30, description="Employee Job ID (not case-sensitive)."),
    connected: bool | None = None,
    search: str | None = Query(default=None, max_length=100),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    stmt = _filtered(db, user, kind, date_from, date_to, job_id, search)

    # Summary ignores the connected filter so the chips always show both counts.
    total_all, connected_count, not_connected_count = db.execute(
        select(
            func.count(CrmSalesActivity.id),
            func.coalesce(func.sum(case((CrmSalesActivity.connected.is_(True), 1), else_=0)), 0),
            func.coalesce(func.sum(case((CrmSalesActivity.connected.is_(False), 1), else_=0)), 0),
        ).where(CrmSalesActivity.id.in_(stmt.with_only_columns(CrmSalesActivity.id)))
    ).one()
    summary = {"total": int(total_all), "connected": int(connected_count), "not_connected": int(not_connected_count)}

    if connected is not None:
        stmt = stmt.where(CrmSalesActivity.connected.is_(connected))
    total = count_query(db, stmt)
    rows = list(
        db.scalars(
            stmt.order_by(CrmSalesActivity.happened_at.desc(), CrmSalesActivity.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    lead_ids = {row.lead_id for row in rows if row.lead_id}
    leads = {lead.id: lead for lead in db.scalars(select(CrmLead).where(CrmLead.id.in_(lead_ids))).all()} if lead_ids else {}
    user_ids = {uid for row in rows for uid in (row.user_id, row.from_user_id, row.by_user_id) if uid}
    names = dict(db.execute(select(User.id, User.name).where(User.id.in_(user_ids))).all()) if user_ids else {}
    items = [_payload(row, leads.get(row.lead_id or ""), names) for row in rows]
    return {**page_dict(items, total, page, page_size), "summary": summary}


class SalesActivityDelete(BaseModel):
    """Either ``ids``, or ``all`` for every row matching the filters."""

    kind: Kind
    ids: list[str] | None = Field(default=None, min_length=1, max_length=200)
    all: bool = False
    date_from: date | None = None
    date_to: date | None = None
    job_id: str | None = Field(default=None, max_length=30)
    connected: bool | None = None
    search: str | None = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def one_target(self) -> "SalesActivityDelete":
        if self.all == (self.ids is not None):
            raise ValueError("Send either ids or all.")
        return self


@router.post("/sales-activity/delete")
def delete_sales_activity(
    payload: SalesActivityDelete,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "delete")),
):
    if payload.ids is not None:
        stmt = _filtered(db, user, payload.kind, None, None, None, None).where(CrmSalesActivity.id.in_(payload.ids))
    else:
        stmt = _filtered(db, user, payload.kind, payload.date_from, payload.date_to, payload.job_id, payload.search)
        if payload.connected is not None:
            stmt = stmt.where(CrmSalesActivity.connected.is_(payload.connected))
    now = now_utc()
    rows = list(db.scalars(stmt).all())
    for row in rows:
        row.removed_at = now
        row.is_deleted = True
        row.lead_id = row.lead_code = row.customer_name = row.customer_mobile = None
        row.note = row.raw = None
    if rows:
        record_audit(
            db, user.id, "sales_activity_delete", "crm_sales_activity", None,
            new_values=payload.model_dump(mode="json", exclude_none=True, exclude={"ids"}) | {"deleted": len(rows)},
        )
    db.commit()
    return {"deleted": len(rows)}
