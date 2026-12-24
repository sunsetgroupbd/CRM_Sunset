from datetime import date, datetime, time, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.utils import count_query, page_dict
from app.api.v1.crm.common import get_lead, named_map, require_assignable_user, scoped_lead_ids, user_names
from app.core.audit import record_audit
from app.core.clock import local_now
from app.core.database import get_db, now_utc
from app.core.errors import AppError, not_found
from app.models import (
    CrmCommunicationStatus,
    CrmLead,
    CrmTaskType,
    CrmVisit,
    CrmVisitPlace,
    CrmVisitStatus,
    User,
)
from app.schemas.crm import (
    FollowUpPayload,
    VisitCancelPayload,
    VisitCompletePayload,
    VisitPayload,
    VisitUpdatePayload,
)
from app.services.crm_followup import NEXT_DATE_GRACE, apply_follow_up
from app.services.crm_reminders import clear_unread_followup_reminders

router = APIRouter()
GROUP = "crm"

DEFAULT_VISIT_TIME = time(10, 0)
BUCKETS = ("today", "upcoming", "missed", "completed", "cancelled")


# --------------------------------------------------------------------------- #
# Status helpers. "Missed" is derived in SQL: still Scheduled but already past.
# --------------------------------------------------------------------------- #
def _status_name_expr():
    return func.coalesce(CrmVisitStatus.name, "Scheduled")


def _derived_missed(today: date, now_hm: str):
    return and_(
        _status_name_expr() == "Scheduled",
        or_(
            CrmVisit.visit_date < today,
            and_(
                CrmVisit.visit_date == today,
                CrmVisit.visit_time.is_not(None),
                CrmVisit.visit_time < now_hm,
            ),
        ),
    )


def _effective_status_expr(today: date, now_hm: str):
    return case((_derived_missed(today, now_hm), "Missed"), else_=_status_name_expr())


def _visit_datetime(row: CrmVisit) -> datetime:
    when = DEFAULT_VISIT_TIME
    if row.visit_time:
        when = time.fromisoformat(row.visit_time)
    return datetime.combine(row.visit_date, when)


def _is_missed_python(row: CrmVisit, status_name: str | None, now: datetime) -> bool:
    if (status_name or "Scheduled") != "Scheduled":
        return False
    if row.visit_date < now.date():
        return True
    return bool(row.visit_date == now.date() and row.visit_time and row.visit_time < now.strftime("%H:%M"))


def _status_by_name(db: Session, name: str) -> CrmVisitStatus | None:
    return db.scalar(select(CrmVisitStatus).where(CrmVisitStatus.name == name))


def _visible_visits(db: Session, user: User, include_junk: bool = False):
    """Visits of leads the user may see. Deleted leads never appear; junk only on request."""
    lead_ids = scoped_lead_ids(db, user)
    if not include_junk:
        lead_ids = lead_ids.where(CrmLead.status != "junk")
    return CrmVisit.lead_id.in_(lead_ids)


def _payloads(db: Session, rows: list[CrmVisit]) -> list[dict]:
    if not rows:
        return []
    now = local_now(db)
    leads = {
        row.id: row
        for row in db.scalars(select(CrmLead).where(CrmLead.id.in_({r.lead_id for r in rows}))).all()
    }
    places = named_map(db, CrmVisitPlace, [r.visit_place_id for r in rows])
    task_types = named_map(db, CrmTaskType, [r.task_type_id for r in rows])
    status_map = named_map(db, CrmVisitStatus, [r.visit_status_id for r in rows])
    users = user_names(db, [value for r in rows for value in (r.assigned_user_id, r.created_by)])
    result = []
    for row in rows:
        lead = leads.get(row.lead_id)
        stored = status_map.get(row.visit_status_id or "") or "Scheduled"
        missed = _is_missed_python(row, stored, now)
        result.append(
            {
                "id": row.id,
                "lead_id": row.lead_id,
                "lead_code": lead.lead_code if lead else None,
                "lead_name": lead.name if lead else None,
                "lead_mobile": lead.mobile if lead else None,
                "lead_status": lead.status if lead else None,
                "visit_type": row.visit_type,
                "task_type_id": row.task_type_id,
                "task_type_name": task_types.get(row.task_type_id or ""),
                "visit_place_id": row.visit_place_id,
                "visit_place_name": places.get(row.visit_place_id or ""),
                "visit_date": row.visit_date.isoformat(),
                "visit_time": row.visit_time,
                "assigned_user_id": row.assigned_user_id,
                "assigned_user_name": users.get(row.assigned_user_id or ""),
                "visit_status_id": row.visit_status_id,
                "visit_status_name": stored,
                "status": "Missed" if missed else stored,
                "is_missed": missed or stored == "Missed",
                "note": row.note,
                "outcome": row.outcome,
                "cancel_reason": row.cancel_reason,
                "completed_at": row.completed_at.isoformat() if row.completed_at else None,
                "created_by_name": users.get(row.created_by or ""),
                "created_at": row.created_at.isoformat(),
            }
        )
    return result


def _payload(db: Session, row: CrmVisit) -> dict:
    return _payloads(db, [row])[0]


def _points_at(lead: CrmLead, row: CrmVisit) -> bool:
    return lead.next_activity_type in ("visit", "task") and lead.next_activity_at == _visit_datetime(row)


def _check_schedule(db: Session, visit_date: date, visit_time: str | None) -> None:
    now = local_now(db)
    when = datetime.combine(visit_date, time.fromisoformat(visit_time) if visit_time else time(23, 59))
    if when < now - NEXT_DATE_GRACE:
        raise AppError(422, "The visit date and time cannot be in the past.", "visit_in_past")


def _validate_refs(db: Session, place_id: str | None, task_type_id: str | None, user_id: str | None) -> None:
    if place_id and db.get(CrmVisitPlace, place_id) is None:
        raise AppError(422, "Please choose a valid visit place.", "invalid_visit_place")
    if task_type_id and db.get(CrmTaskType, task_type_id) is None:
        raise AppError(422, "Please choose a valid task type.", "invalid_task_type")
    require_assignable_user(db, user_id, "employee", require_phone=False)


def _filtered(
    db: Session,
    user: User,
    *,
    date_from: date | None,
    date_to: date | None,
    user_id: str | None = None,
    lead_id: str | None = None,
    include_junk: bool = False,
    search: str | None = None,
):
    stmt = (
        select(CrmVisit)
        .outerjoin(CrmVisitStatus, CrmVisitStatus.id == CrmVisit.visit_status_id)
        .where(_visible_visits(db, user, include_junk))
    )
    if date_from:
        stmt = stmt.where(CrmVisit.visit_date >= date_from)
    if date_to:
        stmt = stmt.where(CrmVisit.visit_date <= date_to)
    if user_id:
        stmt = stmt.where(CrmVisit.assigned_user_id == user_id)
    if lead_id:
        stmt = stmt.where(CrmVisit.lead_id == lead_id)
    if search and search.strip():
        like = f"%{search.strip()}%"
        stmt = stmt.where(
            CrmVisit.lead_id.in_(
                select(CrmLead.id).where(
                    or_(CrmLead.name.ilike(like), CrmLead.mobile.ilike(like), CrmLead.lead_code.ilike(like))
                )
            )
        )
    return stmt


@router.get("/visits")
def list_visits(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    date_from: date | None = None,
    date_to: date | None = None,
    user_id: str | None = None,
    status_id: str | None = None,
    status: Literal["Scheduled", "Visited", "Cancelled", "Missed"] | None = None,
    bucket: Literal["today", "upcoming", "missed", "completed", "cancelled"] | None = None,
    lead_id: str | None = None,
    search: str | None = None,
    include_junk: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    now = local_now(db)
    today, now_hm = now.date(), now.strftime("%H:%M")
    stmt = _filtered(
        db, user, date_from=date_from, date_to=date_to, user_id=user_id,
        lead_id=lead_id, include_junk=include_junk, search=search,
    )
    if status_id:
        stmt = stmt.where(CrmVisit.visit_status_id == status_id)
    effective = _effective_status_expr(today, now_hm)
    if status:
        stmt = stmt.where(effective == status)
    if bucket == "today":
        stmt = stmt.where(effective == "Scheduled", CrmVisit.visit_date == today)
    elif bucket == "upcoming":
        stmt = stmt.where(effective == "Scheduled", CrmVisit.visit_date > today)
    elif bucket == "missed":
        stmt = stmt.where(effective == "Missed")
    elif bucket == "completed":
        stmt = stmt.where(effective == "Visited")
    elif bucket == "cancelled":
        stmt = stmt.where(effective == "Cancelled")
    total = count_query(db, stmt)
    order = (
        (CrmVisit.visit_date.desc(), CrmVisit.visit_time.desc())
        if bucket in ("completed", "cancelled", "missed")
        else (CrmVisit.visit_date.asc(), CrmVisit.visit_time.asc())
    )
    rows = db.scalars(stmt.order_by(*order, CrmVisit.id).offset((page - 1) * page_size).limit(page_size)).all()
    return page_dict(_payloads(db, list(rows)), total, page, page_size)


def _grouped(db: Session, user: User, *extra_columns, date_from, date_to, include_junk=False):
    now = local_now(db)
    effective = _effective_status_expr(now.date(), now.strftime("%H:%M"))
    stmt = (
        select(*extra_columns, effective.label("eff"), func.count(CrmVisit.id))
        .select_from(CrmVisit)
        .outerjoin(CrmVisitStatus, CrmVisitStatus.id == CrmVisit.visit_status_id)
        .where(_visible_visits(db, user, include_junk))
    )
    if date_from:
        stmt = stmt.where(CrmVisit.visit_date >= date_from)
    if date_to:
        stmt = stmt.where(CrmVisit.visit_date <= date_to)
    return stmt, effective


@router.get("/visits/summary")
def visit_summary(
    date_from: date | None = None,
    date_to: date | None = None,
    include_junk: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    """Employee-wise counts, aggregated in the database."""
    stmt, effective = _grouped(
        db, user, CrmVisit.assigned_user_id, date_from=date_from, date_to=date_to, include_junk=include_junk
    )
    rows = db.execute(stmt.group_by(CrmVisit.assigned_user_id, effective)).all()
    names = user_names(db, [row[0] for row in rows])
    summary: dict[str, dict] = {}
    for assigned, status_name, count in rows:
        entry = summary.setdefault(
            assigned or "unassigned",
            {
                "user_id": assigned,
                "user_name": names.get(assigned or "") or "Unassigned",
                "scheduled": 0, "visited": 0, "cancelled": 0, "missed": 0, "total": 0,
            },
        )
        entry["total"] += int(count)
        key = str(status_name).lower()
        if key in entry:
            entry[key] += int(count)
    return sorted(summary.values(), key=lambda item: item["user_name"].lower())


@router.get("/visits/calendar")
def visit_calendar(
    month: str = Query(..., pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    user_id: str | None = None,
    include_junk: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    year, mon = int(month[:4]), int(month[5:])
    first = date(year, mon, 1)
    last = (date(year + (mon == 12), 1 if mon == 12 else mon + 1, 1)) - timedelta(days=1)
    stmt, effective = _grouped(
        db, user, CrmVisit.visit_date, date_from=first, date_to=last, include_junk=include_junk
    )
    if user_id:
        stmt = stmt.where(CrmVisit.assigned_user_id == user_id)
    rows = db.execute(stmt.group_by(CrmVisit.visit_date, effective).order_by(CrmVisit.visit_date)).all()
    days: dict[str, dict] = {}
    for day, status_name, count in rows:
        entry = days.setdefault(
            day.isoformat(),
            {"date": day.isoformat(), "scheduled": 0, "visited": 0, "missed": 0, "cancelled": 0, "total": 0},
        )
        entry["total"] += int(count)
        key = str(status_name).lower()
        if key in entry:
            entry[key] += int(count)
    return list(days.values())


@router.post("/visits", status_code=201)
def create_visit(
    payload: VisitPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    lead = get_lead(db, user, payload.lead_id)
    if lead.status == "junk":
        raise AppError(409, "This lead is in the junk list. Restore the lead first, then schedule a visit.", "lead_is_junk")
    if lead.status == "converted":
        raise AppError(409, "This lead is already a customer, so new visits are closed.", "lead_converted")
    employee = payload.assigned_user_id or lead.assigned_sr_id or user.id
    _validate_refs(db, payload.visit_place_id, payload.task_type_id, employee)
    _check_schedule(db, payload.visit_date, payload.visit_time)
    scheduled = _status_by_name(db, "Scheduled")
    row = CrmVisit(
        lead_id=lead.id,
        visit_place_id=payload.visit_place_id,
        visit_date=payload.visit_date,
        visit_time=payload.visit_time,
        assigned_user_id=employee,
        visit_status_id=scheduled.id if scheduled else None,
        note=payload.note,
        visit_type=payload.visit_type,
        task_type_id=payload.task_type_id if payload.visit_type == "task" else None,
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    lead.next_activity_at = _visit_datetime(row)
    lead.next_activity_type = payload.visit_type
    lead.next_activity_note = payload.note
    lead.next_assignee_id = employee
    lead.updated_by = user.id
    clear_unread_followup_reminders(db, lead.id)
    record_audit(
        db, user.id, "create", "crm_visit", row.id,
        new_values={**payload.model_dump(mode="json"), "assigned_user_id": employee}, request=request,
    )
    db.commit()
    db.refresh(row)
    return _payload(db, row)


def _open_visit(db: Session, user: User, visit_id: str) -> tuple[CrmVisit, CrmLead]:
    row = db.get(CrmVisit, visit_id)
    if row is None:
        raise not_found("Visit")
    lead = get_lead(db, user, row.lead_id)
    return row, lead


def _require_open(db: Session, row: CrmVisit) -> None:
    status = db.get(CrmVisitStatus, row.visit_status_id) if row.visit_status_id else None
    name = status.name if status else "Scheduled"
    if name in ("Visited", "Cancelled"):
        raise AppError(409, f"This visit is already {name.lower()}.", "visit_closed")


@router.put("/visits/{visit_id}")
def update_visit(
    visit_id: str,
    payload: VisitUpdatePayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    row, lead = _open_visit(db, user, visit_id)
    _require_open(db, row)
    changes = payload.model_dump(exclude_unset=True)
    _validate_refs(
        db, changes.get("visit_place_id"), changes.get("task_type_id"), changes.get("assigned_user_id")
    )
    new_date = changes.get("visit_date", row.visit_date)
    new_time = changes["visit_time"] if "visit_time" in changes else row.visit_time
    if "visit_date" in changes or "visit_time" in changes:
        _check_schedule(db, new_date, new_time)
    was_next = _points_at(lead, row)
    for field, value in changes.items():
        setattr(row, field, value)
    if ("visit_date" in changes or "visit_time" in changes) and row.visit_status_id:
        # Rescheduling a missed visit puts it back on the calendar.
        missed = _status_by_name(db, "Missed")
        scheduled = _status_by_name(db, "Scheduled")
        if missed and scheduled and row.visit_status_id == missed.id:
            row.visit_status_id = scheduled.id
    if was_next:
        lead.next_activity_at = _visit_datetime(row)
        if "assigned_user_id" in changes:
            lead.next_assignee_id = row.assigned_user_id
        if any(field in changes for field in ("visit_date", "visit_time", "assigned_user_id")):
            clear_unread_followup_reminders(db, lead.id)
    record_audit(db, user.id, "update", "crm_visit", row.id, new_values=payload.model_dump(exclude_unset=True, mode="json"), request=request)
    db.commit()
    db.refresh(row)
    return _payload(db, row)


@router.post("/visits/{visit_id}/cancel")
def cancel_visit(
    visit_id: str,
    payload: VisitCancelPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    row, lead = _open_visit(db, user, visit_id)
    _require_open(db, row)
    cancelled = _status_by_name(db, "Cancelled")
    row.visit_status_id = cancelled.id if cancelled else row.visit_status_id
    row.cancel_reason = payload.reason
    if _points_at(lead, row):
        lead.next_activity_at = None
        lead.next_activity_type = None
        lead.next_activity_note = None
        lead.next_assignee_id = None
        clear_unread_followup_reminders(db, lead.id)
    record_audit(db, user.id, "cancel", "crm_visit", row.id, new_values={"reason": payload.reason}, request=request)
    db.commit()
    return {"message": "Visit cancelled.", "visit": _payload(db, row)}


@router.post("/visits/{visit_id}/missed")
def mark_visit_missed(
    visit_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    row, _lead = _open_visit(db, user, visit_id)
    _require_open(db, row)
    missed = _status_by_name(db, "Missed")
    if missed is None:
        raise AppError(422, "The Missed visit status is not set up.", "invalid_status")
    row.visit_status_id = missed.id
    record_audit(db, user.id, "missed", "crm_visit", row.id, request=request)
    db.commit()
    return {"message": "Visit marked as missed.", "visit": _payload(db, row)}


@router.post("/visits/{visit_id}/complete")
def complete_visit(
    visit_id: str,
    payload: VisitCompletePayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    row, lead = _open_visit(db, user, visit_id)
    _require_open(db, row)
    status_id = payload.communication_status_id
    if not status_id:
        fallback = db.scalar(select(CrmCommunicationStatus).where(CrmCommunicationStatus.name == "Visit Done"))
        status_id = fallback.id if fallback else None
    if not status_id:
        raise AppError(422, "Please choose a communication status.", "invalid_status")
    follow_up = FollowUpPayload(
        communication_status_id=status_id,
        comment=payload.outcome,
        activity_type="visit",
        next_activity_type=payload.next_activity_type,
        next_activity_at=payload.next_activity_at,
        next_assignee_id=payload.next_assignee_id,
        next_note=payload.next_note,
        visit_place_id=payload.visit_place_id,
    )
    result = apply_follow_up(db, lead, user, follow_up, request=request, visit_id=row.id)
    visited = _status_by_name(db, "Visited")
    row.visit_status_id = visited.id if visited else row.visit_status_id
    row.outcome = payload.outcome
    row.completed_at = now_utc()
    record_audit(
        db, user.id, "complete", "crm_visit", row.id,
        new_values={"outcome": payload.outcome, "activity_id": result["activity"].id}, request=request,
    )
    db.commit()
    return {
        "message": result["message"].replace("Follow-up saved.", "Visit marked as visited."),
        "stage_changed_to": result["stage_changed_to"],
        "visit": _payload(db, row),
    }


@router.delete("/visits/{visit_id}")
def delete_visit(
    visit_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "delete")),
):
    row, lead = _open_visit(db, user, visit_id)
    if _points_at(lead, row):
        lead.next_activity_at = None
        lead.next_activity_type = None
        clear_unread_followup_reminders(db, lead.id)
    db.delete(row)
    record_audit(db, user.id, "delete", "crm_visit", visit_id, request=request)
    db.commit()
    return {"message": "Visit deleted."}
