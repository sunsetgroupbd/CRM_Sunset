from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.utils import count_query, page_dict
from app.api.v1.crm.common import customer_payload, decorate_lead, scoped_lead_ids, stage_name, user_names
from app.core.database import get_db
from app.core.errors import not_found
from app.core.permissions import can_view_all
from app.models import CrmCustomer, CrmLead, CrmLeadActivity, CrmLeadStageHistory, CrmVisit, User
from app.schemas.common import Page

router = APIRouter()
GROUP = "crm"


def _customers_stmt(db: Session, user: User):
    stmt = select(CrmCustomer)
    if not can_view_all(db, user, GROUP):
        stmt = stmt.where(
            or_(
                CrmCustomer.source_lead_id.in_(scoped_lead_ids(db, user, include_deleted=True)),
                CrmCustomer.converted_by == user.id,
            )
        )
    return stmt


@router.get("/customers", response_model=Page[dict])
def list_customers(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    search: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    stmt = _customers_stmt(db, user)
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                CrmCustomer.name.ilike(term),
                CrmCustomer.mobile.ilike(term),
                CrmCustomer.email.ilike(term),
                CrmCustomer.customer_code.ilike(term),
            )
        )
    total = count_query(db, stmt)
    rows = db.scalars(
        stmt.order_by(CrmCustomer.created_at.desc(), CrmCustomer.id).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return page_dict([customer_payload(db, row) for row in rows], total, page, page_size)


@router.get("/customers/{customer_id}", response_model=dict)
def customer_detail(
    customer_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    row = db.scalar(_customers_stmt(db, user).where(CrmCustomer.id == customer_id))
    if row is None:
        raise not_found("Customer")
    data = customer_payload(db, row)
    lead = db.get(CrmLead, row.source_lead_id) if row.source_lead_id else None
    data["source_lead"] = None
    data["stage_journey"] = []
    data["activity_count"] = 0
    data["visit_count"] = 0
    # The same-mobile customers help staff spot duplicates.
    data["same_mobile_count"] = int(
        db.scalar(select(func.count()).select_from(CrmCustomer).where(CrmCustomer.mobile == row.mobile, CrmCustomer.id != row.id))
        or 0
    )
    if lead is not None:
        decorated = decorate_lead(db, lead)
        data["source_lead"] = {
            key: decorated[key]
            for key in (
                "id", "lead_code", "name", "mobile", "status", "stage_name", "source_name", "project_name",
                "assigned_sr_name", "assigned_cr_name", "lead_date", "sold_at", "sold_date", "sold_amount",
                "is_deleted",
            )
        }
        journey = db.scalars(
            select(CrmLeadStageHistory)
            .where(CrmLeadStageHistory.lead_id == lead.id)
            .order_by(CrmLeadStageHistory.created_at.desc())
        ).all()
        users = user_names(db, [item.changed_by for item in journey])
        data["stage_journey"] = [
            {
                "id": item.id,
                "from_stage_name": stage_name(db, item.from_stage_id),
                "to_stage_name": stage_name(db, item.to_stage_id),
                "changed_by_name": users.get(item.changed_by or ""),
                "reason": item.reason,
                "note": item.note,
                "created_at": item.created_at.isoformat(),
            }
            for item in journey
        ]
        data["activity_count"] = int(
            db.scalar(select(func.count()).select_from(CrmLeadActivity).where(CrmLeadActivity.lead_id == lead.id)) or 0
        )
        data["visit_count"] = int(
            db.scalar(select(func.count()).select_from(CrmVisit).where(CrmVisit.lead_id == lead.id)) or 0
        )
    return data
