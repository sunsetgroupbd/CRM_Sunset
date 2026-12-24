from datetime import date

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.utils import count_query, page_dict
from app.api.v1.crm.common import get_lead, scoped_lead_ids
from app.api.v1.crm.leads import _negotiation_rows
from app.core.audit import record_audit
from app.core.clock import utc_bounds_for_local_dates
from app.core.database import get_db
from app.core.errors import AppError, not_found
from app.models import CrmDealNegotiation, CrmLead, CrmProjectLookup, User
from app.schemas.crm import NegotiationPayload
from app.services import crm_negotiation  # noqa: F401  (registers the approval decision hook)
from app.services.approval_service import submit_document

router = APIRouter()
GROUP = "crm"


def _validate(db: Session, payload: NegotiationPayload) -> None:
    if payload.project_id and db.get(CrmProjectLookup, payload.project_id) is None:
        raise AppError(422, "Please choose a valid project.", "invalid_project")


@router.post("/leads/{lead_id}/negotiations", status_code=201)
def create_negotiation(
    lead_id: str,
    payload: NegotiationPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    lead = get_lead(db, user, lead_id)
    if lead.status == "junk":
        raise AppError(409, "This lead is in the junk list. Restore the lead first.", "lead_is_junk")
    if lead.status == "converted":
        raise AppError(409, "This lead is already a customer, so new negotiation rounds are closed.", "lead_converted")
    _validate(db, payload)
    last_round = db.scalar(
        select(func.max(CrmDealNegotiation.round_number)).where(CrmDealNegotiation.lead_id == lead.id)
    ) or 0
    row = CrmDealNegotiation(
        lead_id=lead.id,
        project_id=payload.project_id,
        property_description=payload.property_description,
        client_offer=payload.client_offer,
        counter_offer=payload.counter_offer,
        listed_price=payload.listed_price,
        final_price=payload.final_price,
        round_number=last_round + 1,
        status="pending",
        note=payload.note,
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    approval = submit_document(
        db,
        user,
        "deal_negotiation",
        row.id,
        document_number=f"{lead.lead_code} / round {row.round_number}",
        notes=payload.note,
    )
    row.approval_request_id = approval.id
    # An auto-approved request already ran the hook; keep the row in step either way.
    row.status = approval.status
    record_audit(
        db, user.id, "create", "crm_negotiation", row.id,
        new_values={**payload.model_dump(mode="json"), "lead_id": lead.id, "round_number": row.round_number},
        request=request,
    )
    db.commit()
    db.refresh(row)
    return {
        "message": (
            "Negotiation saved and approved automatically because no approval steps are set up."
            if approval.status == "approved"
            else "Negotiation saved and sent for approval."
        ),
        "negotiation": _negotiation_rows(db, rows=[row])[0],
    }


@router.put("/negotiations/{negotiation_id}")
def update_negotiation(
    negotiation_id: str,
    payload: NegotiationPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    row = db.get(CrmDealNegotiation, negotiation_id)
    if row is None:
        raise not_found("Negotiation")
    get_lead(db, user, row.lead_id)
    if row.status != "pending":
        raise AppError(409, "Only negotiations that are still waiting for approval can be changed.", "negotiation_decided")
    _validate(db, payload)
    old = {
        "project_id": row.project_id,
        "client_offer": float(row.client_offer) if row.client_offer is not None else None,
        "counter_offer": float(row.counter_offer) if row.counter_offer is not None else None,
        "listed_price": float(row.listed_price) if row.listed_price is not None else None,
        "final_price": float(row.final_price) if row.final_price is not None else None,
    }
    row.project_id = payload.project_id
    row.property_description = payload.property_description
    row.client_offer = payload.client_offer
    row.counter_offer = payload.counter_offer
    row.listed_price = payload.listed_price
    row.final_price = payload.final_price
    row.note = payload.note
    record_audit(
        db, user.id, "update", "crm_negotiation", row.id,
        old_values=old, new_values=payload.model_dump(mode="json"), request=request,
    )
    db.commit()
    db.refresh(row)
    return {"message": "Negotiation updated.", "negotiation": _negotiation_rows(db, rows=[row])[0]}


@router.get("/negotiations")
def list_negotiations(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    lead_id: str | None = None,
    status: str | None = None,
    project_id: str | None = None,
    user_id: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    search: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    stmt = select(CrmDealNegotiation).where(CrmDealNegotiation.lead_id.in_(scoped_lead_ids(db, user)))
    if lead_id:
        stmt = stmt.where(CrmDealNegotiation.lead_id == lead_id)
    if status:
        stmt = stmt.where(CrmDealNegotiation.status == status)
    if project_id:
        stmt = stmt.where(CrmDealNegotiation.project_id == project_id)
    if user_id:
        stmt = stmt.where(CrmDealNegotiation.created_by == user_id)
    start, end = utc_bounds_for_local_dates(db, date_from, date_to)
    if start:
        stmt = stmt.where(CrmDealNegotiation.created_at >= start)
    if end:
        stmt = stmt.where(CrmDealNegotiation.created_at < end)
    if search and search.strip():
        like = f"%{search.strip()}%"
        stmt = stmt.where(
            CrmDealNegotiation.lead_id.in_(
                select(CrmLead.id).where(
                    CrmLead.name.ilike(like) | CrmLead.mobile.ilike(like) | CrmLead.lead_code.ilike(like)
                )
            )
        )
    total = count_query(db, stmt)
    rows = db.scalars(
        stmt.order_by(CrmDealNegotiation.created_at.desc(), CrmDealNegotiation.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return page_dict(_negotiation_rows(db, rows=list(rows)), total, page, page_size)


@router.get("/negotiations/{negotiation_id}")
def negotiation_detail(
    negotiation_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    row = db.scalar(
        select(CrmDealNegotiation).where(
            CrmDealNegotiation.id == negotiation_id,
            CrmDealNegotiation.lead_id.in_(scoped_lead_ids(db, user)),
        )
    )
    if row is None:
        raise not_found("Negotiation")
    return _negotiation_rows(db, rows=[row])[0]


@router.get("/leads/{lead_id}/negotiations")
def lead_negotiations(
    lead_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    get_lead(db, user, lead_id)
    return _negotiation_rows(db, lead_id=lead_id)
