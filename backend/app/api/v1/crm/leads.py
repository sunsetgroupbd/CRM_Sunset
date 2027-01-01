import os
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.api.deps import require_permission
from app.api.utils import count_query, get_or_404, page_dict, sort_statement
from app.api.v1.crm.common import (
    apply_lead_filters,
    assignee_lead_summaries,
    decorate_lead,
    decorate_leads,
    duplicate_mobile_info,
    duplicate_warning_text,
    get_lead,
    is_new_assignment_stage,
    lead_filters_dep,
    lead_in_team,
    lead_scope,
    named_map,
    new_assignment_stage_id,
    record_assignment,
    record_stage_change,
    require_assignable_user,
    require_reassign,
    resolve_target_leads,
    team_for_lead,
    try_clean_mobile,
    user_names,
)
from app.core.audit import record_audit
from app.core.clock import local_now, local_today, utc_bounds_for_local_dates
from app.core.database import get_db, now_utc
from app.core.errors import AppError
from app.core.numbering import next_document_number
from app.models import (
    CrmCallLog,
    CrmCommunicationStatus,
    CrmCustomer,
    CrmLead,
    CrmLeadActivity,
    CrmLeadAssignment,
    CrmLeadNote,
    CrmLeadRequirement,
    CrmLeadSource,
    CrmLeadStage,
    CrmLeadStageHistory,
    CrmVisit,
    CrmVisitStatus,
    MessageLog,
    User,
)
from app.schemas.core import MessageResponse
from app.schemas.crm import (
    AssignPayload,
    BulkConvertPayload,
    BulkStatusPayload,
    ConvertPayload,
    FollowUpPayload,
    JunkPayload,
    LeadFilters,
    LeadPayload,
    NotePayload,
    RequirementPayload,
    ShufflePayload,
    SoldPayload,
    StagePayload,
    TransferPayload,
)
from app.api.v1.crm.call_sync import is_connected
from app.services.crm_bulk import build_shuffle_plan, plan_counts
from app.services.crm_followup import apply_follow_up
from app.services.crm_reminders import clear_unread_followup_reminders

router = APIRouter()
GROUP = "crm"

LEAD_SORT_FIELDS = {"junked_at", "lead_date", "name", "mobile", "last_activity_at", "next_activity_at", "created_at", "lead_code"}


def _lead_stmt(db: Session, user: User, filters: LeadFilters):
    return apply_lead_filters(lead_scope(select(CrmLead), db, user), filters, db)


def _leads_page(db: Session, user: User, filters: LeadFilters, page: int, page_size: int, sort: str | None, order: str) -> dict:
    stmt = _lead_stmt(db, user, filters)
    total = count_query(db, stmt)
    stmt = sort_statement(stmt, CrmLead, sort, order, LEAD_SORT_FIELDS).order_by(CrmLead.id)
    leads = db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    result = page_dict(decorate_leads(db, leads), total, page, page_size)
    if is_new_assignment_stage(db, filters.stage_id):
        result["assignee_leads"] = assignee_lead_summaries(db, user, leads)
    return result


@router.get("/leads")
def list_leads(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    sort: str | None = None,
    order: str = "desc",
    filters: LeadFilters = Depends(lead_filters_dep),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    return _leads_page(db, user, filters, page, page_size, sort, order)


@router.get("/leads/new-assignment")
def new_assignment_leads(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    sort: str | None = None,
    order: str = "desc",
    filters: LeadFilters = Depends(lead_filters_dep),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    """New Assignment stage leads with an assigned employee, plus each employee's visible leads."""
    forced = filters.model_copy(update={"stage_id": new_assignment_stage_id(db)})
    return _leads_page(db, user, forced, page, page_size, sort, order)


def _utc_text(value: datetime) -> str:
    return value.isoformat() + "Z"


@router.get("/leads/assigned")
def assigned_leads(
    page: int = Query(1, ge=1),
    page_size: int = Query(200, ge=1, le=200),
    updated_since: datetime | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    """Every lead that has, or has had, an executive (SE), oldest first. See docs/assigned-leads-api.md.

    Deleted, junked and unassigned leads stay in the list with ``is_active`` false, so a caller can
    drop them. Nothing leaves the list, so paging never skips a row.
    """
    server_time = now_utc()
    once_assigned = exists().where(
        CrmLeadAssignment.lead_id == CrmLead.id,
        CrmLeadAssignment.assignment_role == "sr",
        CrmLeadAssignment.to_user_id.is_not(None),
    )
    stmt = lead_scope(select(CrmLead), db, user).where(or_(CrmLead.assigned_sr_id.is_not(None), once_assigned))
    if updated_since is not None:
        if updated_since.tzinfo is not None:
            updated_since = updated_since.astimezone(timezone.utc).replace(tzinfo=None)
        stmt = stmt.where(CrmLead.updated_at > updated_since)
    total = count_query(db, stmt)
    stmt = stmt.order_by(CrmLead.lead_date, CrmLead.created_at, CrmLead.id)
    leads = db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    items = []
    for lead, row in zip(leads, decorate_leads(db, leads)):
        keys = (
            "id", "lead_code", "name", "mobile", "source_name", "category_name", "stage_name",
            "assigned_sr_job_id", "assigned_sr_name", "lead_date", "campaign_id", "project_name",
            "area_name", "status",
        )
        item = {key: row[key] for key in keys}
        item["updated_at"] = _utc_text(lead.updated_at)
        item["deleted"] = lead.is_deleted
        item["is_active"] = not lead.is_deleted and lead.status != "junk" and lead.assigned_sr_id is not None
        items.append(item)
    names = lambda model: list(db.scalars(select(model.name).order_by(model.sort_order, model.name)).all())
    return {
        **page_dict(items, total, page, page_size),
        "server_time": _utc_text(server_time),
        "source_names": names(CrmLeadSource),
        "stage_names": names(CrmLeadStage),
    }


@router.get("/leads/export")
def export_leads(
    request: Request,
    ids: str | None = Query(default=None, description="Comma separated lead ids (selected rows)."),
    sort: str | None = "lead_date",
    order: str = "desc",
    filters: LeadFilters = Depends(lead_filters_dep),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    from app.api.v1.crm.exports import xlsx_response

    stmt = _lead_stmt(db, user, filters)
    selected = [value for value in (ids or "").split(",") if value.strip()]
    if selected:
        stmt = stmt.where(CrmLead.id.in_(selected))
    stmt = sort_statement(stmt, CrmLead, sort, order, LEAD_SORT_FIELDS).order_by(CrmLead.id)
    leads = decorate_leads(db, db.scalars(stmt.limit(20000)).all())
    columns = [
        ("lead_code", "Lead code"),
        ("lead_date", "Date"),
        ("name", "Name"),
        ("mobile", "Mobile"),
        ("secondary_phone", "Secondary phone"),
        ("email", "Email"),
        ("address", "Address"),
        ("stage_name", "Stage"),
        ("status", "Status"),
        ("source_name", "Source"),
        ("category_name", "Category"),
        ("project_name", "Interested project"),
        ("area_name", "Area"),
        ("assigned_sr_name", "Assigned SE"),
        ("assigned_cr_name", "Assigned CR"),
        ("team_name", "Team"),
        ("created_by_name", "Created by"),
        ("last_activity_at", "Last activity"),
        ("next_activity_at", "Next activity"),
    ]
    record_audit(
        db,
        user.id,
        "export",
        "crm_lead",
        None,
        new_values={
            "rows": len(leads),
            "filters": filters.model_dump(mode="json", exclude_none=True),
            "selected_ids": len(selected),
        },
        request=request,
    )
    db.commit()
    return xlsx_response("crm-leads.xlsx", columns, leads)


@router.get("/leads/check-mobile")
def check_mobile(
    mobile: str,
    exclude_id: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    cleaned = try_clean_mobile(mobile)
    if cleaned is None:
        raise AppError(422, "Mobile number must be 11 digits and start with 01.", "invalid_mobile")
    return duplicate_mobile_info(db, user, cleaned, exclude_id)


def _validate_refs(db: Session, payload: LeadPayload, current: CrmLead | None = None) -> None:
    from app.models import CrmArea, CrmCampaign, CrmLeadCategory, CrmLeadSource, CrmProfession, CrmProjectLookup

    fields = payload.model_fields_set if current is not None else None
    checks = [
        (CrmProfession, "profession_id", "profession"),
        (CrmLeadSource, "lead_source_id", "lead source"),
        (CrmCampaign, "campaign_id", "campaign"),
        (CrmLeadCategory, "lead_category_id", "lead category"),
        (CrmArea, "area_id", "area"),
        (CrmProjectLookup, "project_id", "interested project"),
        (CrmLeadStage, "stage_id", "lead stage"),
    ]
    for model, field, label in checks:
        value = getattr(payload, field)
        if fields is not None and field not in fields:
            continue
        if value and db.get(model, value) is None:
            raise AppError(422, f"Please choose a valid {label}.", "invalid_reference")
    for field, label in (("assigned_sr_id", "sales executive"), ("assigned_cr_id", "customer representative")):
        if fields is not None and field not in fields:
            continue
        value = getattr(payload, field)
        # Keep an existing assignee as-is; only newly chosen people must be active CRM users.
        if value and (current is None or value != getattr(current, field)):
            require_assignable_user(db, value, label)


def _default_stage(db: Session) -> str | None:
    stage = db.scalar(select(CrmLeadStage).where(CrmLeadStage.name == "New Lead"))
    if stage:
        return stage.id
    stage = db.scalar(select(CrmLeadStage).order_by(CrmLeadStage.sort_order))
    return stage.id if stage else None


@router.post("/leads", status_code=201)
def create_lead(
    payload: LeadPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    _validate_refs(db, payload)
    # Without manager rights a new lead can only be assigned to the creator.
    if any(value and value != user.id for value in (payload.assigned_sr_id, payload.assigned_cr_id)):
        require_reassign(db, user)
    duplicates = duplicate_mobile_info(db, user, payload.mobile)
    code = next_document_number("lead")
    lead = CrmLead(
        lead_code=code,
        lead_date=payload.lead_date or local_today(db),
        name=payload.name,
        mobile=payload.mobile,
        secondary_phone=payload.secondary_phone,
        email=str(payload.email) if payload.email else None,
        address=payload.address,
        organization=payload.organization,
        designation=payload.designation,
        profession_id=payload.profession_id,
        birth_date=payload.birth_date,
        anniversary_date=payload.anniversary_date,
        lead_source_id=payload.lead_source_id,
        campaign_id=payload.campaign_id,
        lead_category_id=payload.lead_category_id,
        area_id=payload.area_id,
        project_id=payload.project_id,
        assigned_sr_id=payload.assigned_sr_id,
        assigned_cr_id=payload.assigned_cr_id,
        stage_id=payload.stage_id or _default_stage(db),
        status="active",
        created_by=user.id,
        updated_by=user.id,
    )
    lead.team_id = team_for_lead(db, lead)
    db.add(lead)
    db.flush()
    db.add(
        CrmLeadStageHistory(
            lead_id=lead.id,
            to_stage_id=lead.stage_id,
            changed_by=user.id,
            reason="manual",
            note="Lead created",
        )
    )
    if payload.assigned_sr_id:
        record_assignment(db, lead, None, payload.assigned_sr_id, "assign", user.id, "Initial assignment", "sr")
    if payload.assigned_cr_id:
        record_assignment(db, lead, None, payload.assigned_cr_id, "assign", user.id, "Initial assignment", "cr")
    if payload.note:
        db.add(CrmLeadNote(lead_id=lead.id, note=payload.note, created_by=user.id))
    record_audit(
        db, user.id, "create", "crm_lead", lead.id,
        new_values={"lead_code": lead.lead_code, "name": lead.name, "mobile": lead.mobile},
        request=request,
    )
    db.commit()
    db.refresh(lead)
    result = decorate_lead(db, lead)
    warning = duplicate_warning_text(duplicates)
    if warning:
        result["duplicate_warning"] = warning
        result["duplicates"] = duplicates
    return result


@router.get("/leads/{lead_id}")
def lead_detail(
    lead_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    lead = get_lead(db, user, lead_id, include_deleted=True)
    data = decorate_lead(db, lead)
    journey_rows = db.scalars(
        select(CrmLeadStageHistory)
        .where(CrmLeadStageHistory.lead_id == lead.id)
        .order_by(CrmLeadStageHistory.created_at.desc())
    ).all()
    users = user_names(db, [row.changed_by for row in journey_rows] + [lead.created_by])
    stages = {row.id: row.name for row in db.scalars(select(CrmLeadStage)).all()}
    data["stage_journey"] = [
        {
            "id": row.id,
            "from_stage_id": row.from_stage_id,
            "from_stage_name": stages.get(row.from_stage_id or ""),
            "to_stage_id": row.to_stage_id,
            "to_stage_name": stages.get(row.to_stage_id or ""),
            "changed_by": row.changed_by,
            "changed_by_name": users.get(row.changed_by or ""),
            "reason": row.reason,
            "note": row.note,
            "created_at": row.created_at.isoformat(),
        }
        for row in journey_rows
    ]
    data["activities"] = _activities(db, lead.id)
    from app.api.v1.crm.visits import _payloads as _visit_payloads

    data["visits"] = _visit_payloads(
        db,
        list(
            db.scalars(
                select(CrmVisit)
                .where(CrmVisit.lead_id == lead.id)
                .order_by(CrmVisit.visit_date.desc(), CrmVisit.visit_time.desc())
            ).all()
        ),
    )
    data["requirements"] = _requirements(db, lead.id)
    notes = db.scalars(
        select(CrmLeadNote).where(CrmLeadNote.lead_id == lead.id).order_by(CrmLeadNote.created_at.desc())
    ).all()
    note_users = user_names(db, [row.created_by for row in notes])
    data["notes"] = [
        {
            "id": row.id,
            "note": row.note,
            "created_by": row.created_by,
            "created_by_name": note_users.get(row.created_by or ""),
            "created_at": row.created_at.isoformat(),
        }
        for row in notes
    ]
    data["assignments"] = _assignment_rows(db, lead_id=lead.id)
    calls = db.scalars(
        select(CrmCallLog).where(CrmCallLog.lead_id == lead.id).order_by(CrmCallLog.call_time.desc())
    ).all()
    call_users = user_names(db, [row.user_id for row in calls])
    data["call_logs"] = [_call_payload(row, call_users) for row in calls]
    data["messages"] = [
        {
            "id": row.id,
            "channel": row.channel,
            "recipient": row.recipient,
            "body": row.body,
            "status": row.status,
            "created_at": row.created_at.isoformat(),
            "sent_at": row.sent_at.isoformat() if row.sent_at else None,
        }
        for row in db.scalars(
            select(MessageLog)
            .where(MessageLog.entity_type == "crm_lead", MessageLog.entity_id == lead.id)
            .order_by(MessageLog.created_at.desc())
        ).all()
    ]
    customer = db.scalar(select(CrmCustomer).where(CrmCustomer.source_lead_id == lead.id))
    data["customer_id"] = customer.id if customer else None
    return data


_UPDATE_FIELDS = (
    "name", "mobile", "secondary_phone", "address", "organization", "designation",
    "profession_id", "birth_date", "anniversary_date", "lead_source_id", "campaign_id",
    "lead_category_id", "area_id", "project_id",
)


@router.put("/leads/{lead_id}")
def update_lead(
    lead_id: str,
    payload: LeadPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    lead = get_lead(db, user, lead_id)
    sent = payload.model_fields_set
    _validate_refs(db, payload, current=lead)
    old = decorate_lead(db, lead)
    mobile_changed = "mobile" in sent and payload.mobile != lead.mobile
    assignment_changed = False
    if any(
        field in sent and getattr(payload, field) != getattr(lead, field)
        for field in ("assigned_sr_id", "assigned_cr_id")
    ):
        require_reassign(db, user)

    for role, field in (("sr", "assigned_sr_id"), ("cr", "assigned_cr_id")):
        if field in sent and getattr(payload, field) != getattr(lead, field):
            record_assignment(
                db, lead, getattr(lead, field), getattr(payload, field), "transfer", user.id,
                "Changed on lead edit", role,
            )
            setattr(lead, field, getattr(payload, field))
            assignment_changed = True
    if assignment_changed:
        clear_unread_followup_reminders(db, lead.id)
    if "stage_id" in sent and payload.stage_id and payload.stage_id != lead.stage_id:
        record_stage_change(db, lead, payload.stage_id, user.id, "manual", "Changed on lead edit")
    for field in _UPDATE_FIELDS:
        if field in sent:
            setattr(lead, field, getattr(payload, field))
    if "email" in sent:
        lead.email = str(payload.email) if payload.email else None
    if payload.lead_date:
        lead.lead_date = payload.lead_date
    lead.team_id = team_for_lead(db, lead)
    lead.updated_by = user.id
    db.flush()
    record_audit(
        db, user.id, "update", "crm_lead", lead.id,
        old_values=old, new_values=payload.model_dump(mode="json", exclude_unset=True), request=request,
    )
    db.commit()
    db.refresh(lead)
    result = decorate_lead(db, lead)
    if mobile_changed:
        duplicates = duplicate_mobile_info(db, user, lead.mobile, exclude_id=lead.id)
        warning = duplicate_warning_text(duplicates)
        if warning:
            result["duplicate_warning"] = warning
            result["duplicates"] = duplicates
    return result


@router.delete("/leads/{lead_id}", response_model=MessageResponse)
def delete_lead(
    lead_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "delete")),
):
    lead = get_lead(db, user, lead_id)
    lead.is_deleted = True
    lead.updated_by = user.id
    clear_unread_followup_reminders(db, lead.id)
    db.flush()
    record_audit(
        db, user.id, "delete", "crm_lead", lead.id,
        old_values={"lead_code": lead.lead_code, "name": lead.name}, new_values={"soft_deleted": True},
        request=request,
    )
    db.commit()
    return MessageResponse(message="Lead moved to the deleted list.")


@router.post("/leads/{lead_id}/stage")
def change_stage(
    lead_id: str,
    payload: StagePayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    lead = get_lead(db, user, lead_id)
    stage = get_or_404(db, CrmLeadStage, payload.stage_id, "Lead stage")
    changed = record_stage_change(db, lead, stage.id, user.id, payload.reason or "manual", payload.note)
    record_audit(db, user.id, "stage_change", "crm_lead", lead.id, new_values={"stage": stage.name, "changed": changed}, request=request)
    db.commit()
    return {"changed": changed, "stage_id": stage.id, "stage_name": stage.name}


# --------------------------------------------------------------------------- #
# Follow-ups
# --------------------------------------------------------------------------- #
@router.post("/leads/{lead_id}/follow-ups")
def create_follow_up(
    lead_id: str,
    payload: FollowUpPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    lead = get_lead(db, user, lead_id)
    result = apply_follow_up(db, lead, user, payload, request=request)
    db.commit()
    db.refresh(lead)
    visit = result["visit"]
    return {
        "message": result["message"],
        "stage_changed_to": result["stage_changed_to"],
        "stage_id": lead.stage_id,
        "next_activity_at": lead.next_activity_at.isoformat() if lead.next_activity_at else None,
        "visit_id": visit.id if visit else None,
        "activity": _activity_payload(db, result["activity"]),
    }


def _untouched_clause():
    """Active, assigned leads where nobody has logged anything since the latest assignment."""
    last_assigned = (
        select(func.max(CrmLeadAssignment.created_at))
        .where(CrmLeadAssignment.lead_id == CrmLead.id)
        .correlate(CrmLead)
        .scalar_subquery()
    )
    since = func.coalesce(last_assigned, CrmLead.created_at)
    touched = exists().where(CrmLeadActivity.lead_id == CrmLead.id, CrmLeadActivity.created_at >= since)
    return and_(
        CrmLead.status == "active",
        or_(CrmLead.assigned_sr_id.is_not(None), CrmLead.assigned_cr_id.is_not(None)),
        ~touched,
    )


def _queue_common_filters(
    stmt,
    *,
    user_id: str | None,
    team_id: str | None,
    project_id: str | None,
    stage_id: str | None,
    status_id: str | None,
    activity_type: str | None,
    search: str | None,
):
    if user_id:
        stmt = stmt.where(or_(CrmLead.assigned_sr_id == user_id, CrmLead.next_assignee_id == user_id))
    if team_id:
        stmt = stmt.where(lead_in_team(team_id))
    if project_id:
        stmt = stmt.where(CrmLead.project_id == project_id)
    if stage_id:
        stmt = stmt.where(CrmLead.stage_id == stage_id)
    if activity_type:
        stmt = stmt.where(CrmLead.next_activity_type == activity_type)
    if status_id:
        # "Status" = the communication status of the lead's latest follow-up.
        other = aliased(CrmLeadActivity)
        latest_time = (
            select(func.max(other.created_at)).where(other.lead_id == CrmLeadActivity.lead_id).scalar_subquery()
        )
        stmt = stmt.where(
            CrmLead.id.in_(
                select(CrmLeadActivity.lead_id).where(
                    CrmLeadActivity.communication_status_id == status_id,
                    CrmLeadActivity.created_at == latest_time,
                )
            )
        )
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(or_(CrmLead.name.ilike(term), CrmLead.mobile.ilike(term), CrmLead.lead_code.ilike(term)))
    return stmt


def _bucket_clause(bucket: str, now: datetime, tomorrow: datetime):
    if bucket == "due_today":
        return and_(CrmLead.next_activity_at >= now, CrmLead.next_activity_at < tomorrow)
    if bucket == "overdue":
        return and_(CrmLead.next_activity_at.is_not(None), CrmLead.next_activity_at < now)
    if bucket == "upcoming":
        return CrmLead.next_activity_at >= tomorrow
    return _untouched_clause()


@router.get("/follow-ups/queue")
def follow_up_queue(
    bucket: str = Query("due_today", pattern="^(due_today|overdue|upcoming|completed|untouched)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    user_id: str | None = None,
    team_id: str | None = None,
    project_id: str | None = None,
    stage_id: str | None = None,
    status_id: str | None = None,
    activity_type: str | None = Query(default=None, pattern="^(follow_up|call|task|visit)$"),
    date_from: date | None = None,
    date_to: date | None = None,
    search: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    """Follow-up queue. All buckets use company local time.

    * due_today: scheduled from now until midnight tonight.
    * overdue: scheduled before now.
    * upcoming: tomorrow or later.
    * untouched: assigned leads with no activity since they were assigned.
    * completed: follow-ups saved in the date range (default today).
    """
    now = local_now(db)
    today = now.date()
    tomorrow = datetime.combine(today + timedelta(days=1), datetime.min.time())
    common = dict(
        user_id=user_id, team_id=team_id, project_id=project_id, stage_id=stage_id,
        status_id=status_id, activity_type=activity_type, search=search,
    )

    def lead_stmt(name: str):
        stmt = lead_scope(select(CrmLead), db, user).where(
            CrmLead.is_deleted.is_(False), CrmLead.status == "active", _bucket_clause(name, now, tomorrow)
        )
        return _queue_common_filters(stmt, **common)

    def completed_stmt():
        start, end = utc_bounds_for_local_dates(db, date_from or today, date_to or date_from or today)
        stmt = (
            select(CrmLeadActivity, CrmLead)
            .join(CrmLead, CrmLead.id == CrmLeadActivity.lead_id)
            .where(
                CrmLead.id.in_(lead_scope(select(CrmLead.id), db, user)),
                CrmLead.is_deleted.is_(False),
                CrmLeadActivity.created_at >= start,
                CrmLeadActivity.created_at < end,
            )
        )
        if user_id:
            stmt = stmt.where(CrmLeadActivity.created_by == user_id)
        if team_id:
            stmt = stmt.where(lead_in_team(team_id))
        if project_id:
            stmt = stmt.where(CrmLead.project_id == project_id)
        if stage_id:
            stmt = stmt.where(CrmLead.stage_id == stage_id)
        if status_id:
            stmt = stmt.where(CrmLeadActivity.communication_status_id == status_id)
        if activity_type:
            stmt = stmt.where(CrmLeadActivity.activity_type == activity_type)
        if search and search.strip():
            term = f"%{search.strip()}%"
            stmt = stmt.where(or_(CrmLead.name.ilike(term), CrmLead.mobile.ilike(term), CrmLead.lead_code.ilike(term)))
        return stmt

    counts = {name: count_query(db, lead_stmt(name)) for name in ("due_today", "overdue", "upcoming", "untouched")}
    counts["completed"] = count_query(db, completed_stmt())

    offset = (page - 1) * page_size
    if bucket == "completed":
        rows = db.execute(
            completed_stmt().order_by(CrmLeadActivity.created_at.desc()).offset(offset).limit(page_size)
        ).all()
        statuses = named_map(db, CrmCommunicationStatus, [a.communication_status_id for a, _ in rows])
        stages = named_map(db, CrmLeadStage, [lead.stage_id for _, lead in rows])
        users = user_names(db, [a.created_by for a, _ in rows])
        items = [
            {
                "id": activity.id,
                "lead_id": lead.id,
                "lead_code": lead.lead_code,
                "name": lead.name,
                "mobile": lead.mobile,
                "stage_name": stages.get(lead.stage_id or ""),
                "communication_status_name": statuses.get(activity.communication_status_id or ""),
                "activity_type": activity.activity_type,
                "comment": activity.comment,
                "done_by_name": users.get(activity.created_by or ""),
                "done_at": activity.created_at.isoformat(),
                "fulfilled_due_at": activity.fulfilled_due_at.isoformat() if activity.fulfilled_due_at else None,
                "next_activity_at": activity.next_activity_at.isoformat() if activity.next_activity_at else None,
                "next_activity_type": activity.next_activity_type,
            }
            for activity, lead in rows
        ]
        total = counts["completed"]
    else:
        stmt = lead_stmt(bucket)
        if bucket != "untouched":
            if date_from:
                stmt = stmt.where(CrmLead.next_activity_at >= datetime.combine(date_from, datetime.min.time()))
            if date_to:
                stmt = stmt.where(CrmLead.next_activity_at < datetime.combine(date_to + timedelta(days=1), datetime.min.time()))
        total = count_query(db, stmt)
        order = CrmLead.created_at.asc() if bucket == "untouched" else CrmLead.next_activity_at.asc()
        leads = db.scalars(stmt.order_by(order, CrmLead.id).offset(offset).limit(page_size)).all()
        items = decorate_leads(db, leads)
        untouched_ids = set(
            db.scalars(
                select(CrmLead.id).where(CrmLead.id.in_([lead.id for lead in leads]), _untouched_clause())
            ).all()
        ) if leads else set()
        for item in items:
            item["is_untouched"] = item["id"] in untouched_ids
    return {
        **page_dict(items, total, page, page_size),
        "counts": counts,
        "bucket": bucket,
        "as_of": now.isoformat(),
    }


# --------------------------------------------------------------------------- #
# Bulk operations
# --------------------------------------------------------------------------- #
def _bulk_audit(db, user, request, action, payload, **values):
    record_audit(
        db, user.id, action, "crm_lead", (payload.lead_ids[0] if payload.lead_ids else None),
        new_values={
            **values,
            "requested": len(payload.lead_ids) or "all filtered",
            "filters": payload.filters.model_dump(mode="json", exclude_none=True) if payload.filters else None,
        },
        request=request,
    )


def _set_assignee(db: Session, lead: CrmLead, role: str, target_id: str, kind: str, actor_id: str, note: str | None) -> bool:
    """Move one lead's SR or CR to ``target_id``. Returns False when nothing changes."""
    field = "assigned_sr_id" if role == "sr" else "assigned_cr_id"
    previous = getattr(lead, field)
    if previous == target_id:
        return False
    setattr(lead, field, target_id)
    lead.team_id = team_for_lead(db, lead)
    lead.updated_by = actor_id
    record_assignment(db, lead, previous, target_id, kind, actor_id, note, role)
    clear_unread_followup_reminders(db, lead.id)
    return True


@router.post("/leads/bulk/assign")
def bulk_assign(
    payload: AssignPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    require_reassign(db, user)
    target = require_assignable_user(db, payload.user_id)
    leads, missing = resolve_target_leads(db, user, payload.lead_ids, payload.filters)
    updated = 0
    for lead in leads:
        if _set_assignee(db, lead, payload.role, target.id, "assign", user.id, payload.note or f"Bulk assign ({payload.role.upper()})"):
            updated += 1
    skipped = missing + (len(leads) - updated)
    _bulk_audit(db, user, request, "bulk_assign", payload, updated=updated, skipped=skipped, user_id=target.id, role=payload.role)
    db.commit()
    return {
        "updated": updated,
        "skipped": skipped,
        "message": f"{updated} lead(s) assigned to {target.name}." + (f" {skipped} skipped." if skipped else ""),
    }


@router.post("/leads/bulk/transfer")
def bulk_transfer(
    payload: TransferPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    require_reassign(db, user)
    target = require_assignable_user(db, payload.to_user_id)
    leads, missing = resolve_target_leads(db, user, payload.lead_ids, payload.filters)
    updated = 0
    for lead in leads:
        if _set_assignee(db, lead, payload.role, target.id, "transfer", user.id, payload.note or "Bulk transfer"):
            updated += 1
    skipped = missing + (len(leads) - updated)
    _bulk_audit(db, user, request, "bulk_transfer", payload, updated=updated, skipped=skipped, to=target.id, role=payload.role, note=payload.note)
    db.commit()
    return {
        "updated": updated,
        "skipped": skipped,
        "message": f"{updated} lead(s) transferred to {target.name}." + (f" {skipped} skipped." if skipped else ""),
    }


@router.post("/leads/bulk/shuffle")
def bulk_shuffle(
    payload: ShufflePayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    """Spread the selected leads evenly over the chosen people.

    ``dry_run`` returns the exact plan counts and a ``seed``. Sending the same seed
    with ``dry_run=false`` reproduces the very same plan.
    """
    require_reassign(db, user)
    user_ids = list(dict.fromkeys(payload.user_ids))
    targets = {uid: require_assignable_user(db, uid) for uid in user_ids}
    leads, missing = resolve_target_leads(db, user, payload.lead_ids, payload.filters)
    seed = payload.seed if payload.seed is not None else int.from_bytes(os.urandom(3), "big")
    plan = build_shuffle_plan([lead.id for lead in leads], list(targets), seed)
    counts = plan_counts(plan)
    preview = [
        {"user_id": uid, "name": targets[uid].name, "count": counts.get(uid, 0)}
        for uid in sorted(targets, key=lambda value: targets[value].name)
    ]
    if payload.dry_run:
        return {
            "dry_run": True,
            "total": len(leads),
            "skipped": missing,
            "seed": seed,
            "preview": preview,
            "message": f"{len(leads)} lead(s) will be shuffled across {len(targets)} user(s). Nothing has been changed yet.",
        }
    changed = 0
    for lead in leads:
        if _set_assignee(db, lead, payload.role, plan[lead.id], "shuffle", user.id, payload.note or "Random shuffle"):
            changed += 1
    _bulk_audit(db, user, request, "bulk_shuffle", payload, updated=len(leads), changed=changed, distribution=counts, seed=seed, role=payload.role)
    db.commit()
    return {
        "dry_run": False,
        "updated": len(leads),
        "changed": changed,
        "unchanged": len(leads) - changed,
        "skipped": missing,
        "seed": seed,
        "distribution": counts,
        "preview": preview,
        "message": f"{len(leads)} lead(s) shuffled.",
    }


@router.post("/leads/bulk/junk")
def bulk_junk(
    payload: BulkStatusPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    leads, missing = resolve_target_leads(db, user, payload.lead_ids, payload.filters)
    updated = 0
    for lead in leads:
        if lead.status != "active":
            continue
        _move_to_junk(db, lead, user, (payload.reason or "").strip() or "Moved to junk in bulk")
        updated += 1
    skipped = missing + (len(leads) - updated)
    _bulk_audit(db, user, request, "bulk_junk", payload, updated=updated, reason=payload.reason)
    db.commit()
    return {"updated": updated, "skipped": skipped, "message": f"{updated} lead(s) moved to junk."}


@router.post("/leads/bulk/delete")
def bulk_delete(
    payload: BulkStatusPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "delete")),
):
    leads, missing = resolve_target_leads(db, user, payload.lead_ids, payload.filters)
    for lead in leads:
        lead.is_deleted = True
        lead.updated_by = user.id
        clear_unread_followup_reminders(db, lead.id)
    _bulk_audit(db, user, request, "bulk_delete", payload, updated=len(leads))
    db.commit()
    return {"updated": len(leads), "skipped": missing, "message": f"{len(leads)} lead(s) deleted."}


@router.post("/leads/bulk/convert")
def bulk_convert(
    payload: BulkConvertPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    leads, missing = resolve_target_leads(db, user, payload.lead_ids, payload.filters)
    converted = 0
    skipped_duplicates: list[str] = []
    skipped_other: list[str] = []
    for lead in leads:
        if lead.status != "active":
            skipped_other.append(lead.lead_code)
            continue
        try:
            customer = _convert_lead(db, lead, user, allow_duplicate=payload.allow_duplicate)
        except AppError as exc:
            if exc.code == "duplicate_customer_mobile":
                skipped_duplicates.append(lead.lead_code)
            else:
                skipped_other.append(lead.lead_code)
            continue
        if customer is not None:
            converted += 1
    _bulk_audit(db, user, request, "bulk_convert", payload, converted=converted, skipped_duplicates=skipped_duplicates)
    db.commit()
    parts = [f"{converted} lead(s) converted to customers."]
    if skipped_duplicates:
        parts.append(f"{len(skipped_duplicates)} skipped because a customer with the same mobile exists.")
    return {
        "converted": converted,
        "updated": converted,
        "skipped": missing + len(skipped_other) + len(skipped_duplicates),
        "skipped_duplicates": skipped_duplicates,
        "skipped_other": skipped_other,
        "message": " ".join(parts),
    }


# --------------------------------------------------------------------------- #
# Junk / restore / sold / convert
# --------------------------------------------------------------------------- #
def _move_to_junk(db: Session, lead: CrmLead, user: User, reason: str) -> None:
    """Junk a lead (caller commits): reason, who/when, journey row, no more scheduled activity."""
    lead.status = "junk"
    lead.junk_reason = reason
    lead.junked_at = local_now(db)
    lead.junked_by = user.id
    lead.next_activity_at = None
    lead.next_activity_type = None
    lead.next_activity_note = None
    lead.next_assignee_id = None
    lead.updated_by = user.id
    clear_unread_followup_reminders(db, lead.id)
    db.add(
        CrmLeadStageHistory(
            lead_id=lead.id,
            from_stage_id=lead.stage_id,
            to_stage_id=lead.stage_id,
            changed_by=user.id,
            reason="junk",
            note=reason,
        )
    )


@router.post("/leads/{lead_id}/junk")
def junk_lead(
    lead_id: str,
    payload: JunkPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    lead = get_lead(db, user, lead_id)
    if lead.status == "junk":
        raise AppError(409, "This lead is already in the junk list.", "lead_is_junk")
    if lead.status == "converted":
        raise AppError(409, "This lead is already a customer, so it cannot be moved to junk.", "lead_converted")
    _move_to_junk(db, lead, user, payload.reason.strip())
    record_audit(db, user.id, "junk", "crm_lead", lead.id, new_values={"reason": payload.reason}, request=request)
    db.commit()
    return {"message": "Lead moved to junk. You can restore it from the Junk Leads screen."}


@router.post("/leads/{lead_id}/restore")
def restore_lead(
    lead_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    # Deleted leads are not found here on purpose: restoring junk never undeletes anything.
    lead = get_lead(db, user, lead_id)
    if lead.status != "junk":
        raise AppError(409, "Only leads in the junk list can be restored.", "lead_not_junk")
    previous_reason = lead.junk_reason
    lead.status = "active"
    lead.junk_reason = None
    lead.junked_at = None
    lead.junked_by = None
    lead.updated_by = user.id
    db.add(
        CrmLeadStageHistory(
            lead_id=lead.id,
            from_stage_id=lead.stage_id,
            to_stage_id=lead.stage_id,
            changed_by=user.id,
            reason="restore",
            note=f"Restored from junk (was: {previous_reason})" if previous_reason else "Restored from junk",
        )
    )
    record_audit(db, user.id, "restore", "crm_lead", lead.id, old_values={"junk_reason": previous_reason}, request=request)
    db.commit()
    return {"message": "Lead restored to the active list."}


@router.post("/leads/{lead_id}/undelete")
def undelete_lead(
    lead_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "delete")),
):
    lead = get_lead(db, user, lead_id, include_deleted=True)
    if not lead.is_deleted:
        raise AppError(409, "This lead has not been deleted.", "lead_not_deleted")
    lead.is_deleted = False
    lead.updated_by = user.id
    record_audit(db, user.id, "undelete", "crm_lead", lead.id, request=request)
    db.commit()
    return {"message": "Lead brought back from the deleted list."}


@router.post("/leads/{lead_id}/sold")
def mark_sold(
    lead_id: str,
    payload: SoldPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission("crm_sold", "edit")),
):
    lead = get_lead(db, user, lead_id)
    if lead.status == "junk":
        raise AppError(409, "This lead is in the junk list. Restore the lead before marking it as sold.", "lead_is_junk")
    if lead.sold_at is not None:
        raise AppError(409, "This lead is already marked as sold.", "already_sold")
    today = local_today(db)
    sold_date = payload.sold_date or today
    if sold_date > today:
        raise AppError(422, "The sold date cannot be in the future.", "sold_date_in_future")
    lead.sold_at = now_utc()
    lead.sold_date = sold_date
    lead.sold_amount = payload.sold_amount
    lead.sold_by = user.id
    lead.updated_by = user.id
    lead.next_activity_at = None
    lead.next_activity_type = None
    clear_unread_followup_reminders(db, lead.id)
    sold_stage = db.scalar(select(CrmLeadStage).where(CrmLeadStage.name == "Sold"))
    if sold_stage:
        record_stage_change(db, lead, sold_stage.id, user.id, "manual", payload.note or "Marked as sold")
    record_audit(
        db, user.id, "sold", "crm_lead", lead.id,
        new_values={"sold_amount": payload.sold_amount, "sold_date": sold_date.isoformat(), "note": payload.note},
        request=request,
    )
    db.commit()
    return {
        "message": "Lead marked as sold.",
        "sold_at": lead.sold_at.isoformat(),
        "sold_date": sold_date.isoformat(),
        "sold_amount": float(lead.sold_amount or 0),
    }


def _convert_lead(
    db: Session,
    lead: CrmLead,
    user: User,
    *,
    allow_duplicate: bool = False,
    name: str | None = None,
    email: str | None = None,
    address: str | None = None,
) -> CrmCustomer:
    """Turn a lead into a customer (caller commits). Shared by single and bulk convert."""
    if lead.status == "junk":
        raise AppError(409, "This lead is in the junk list. Restore the lead before converting it.", "lead_is_junk")
    if lead.status == "converted":
        existing = db.scalar(select(CrmCustomer).where(CrmCustomer.source_lead_id == lead.id))
        if existing:
            return existing
    duplicate = db.scalar(select(CrmCustomer).where(CrmCustomer.mobile == lead.mobile))
    if duplicate and not allow_duplicate:
        raise AppError(
            409,
            f"A customer with this mobile number already exists ({duplicate.name}). Choose 'Convert anyway' to continue.",
            "duplicate_customer_mobile",
        )
    customer = CrmCustomer(
        customer_code=next_document_number("customer", session=db),
        name=name or lead.name,
        mobile=lead.mobile,
        email=email or lead.email,
        address=address or lead.address,
        profession_id=lead.profession_id,
        source_lead_id=lead.id,
        converted_at=now_utc(),
        converted_by=user.id,
    )
    db.add(customer)
    lead.status = "converted"
    lead.converted_at = now_utc()
    lead.updated_by = user.id
    lead.next_activity_at = None
    lead.next_activity_type = None
    lead.next_activity_note = None
    lead.next_assignee_id = None
    clear_unread_followup_reminders(db, lead.id)

    # Open visits (Scheduled or Missed) cannot be completed once the lead is a customer.
    visit_statuses = db.scalars(select(CrmVisitStatus)).all()
    status_names = {row.id: row.name for row in visit_statuses}
    cancelled = next((row for row in visit_statuses if row.name == "Cancelled"), None)
    for visit in db.scalars(select(CrmVisit).where(CrmVisit.lead_id == lead.id)).all():
        current = status_names.get(visit.visit_status_id or "", "Scheduled")
        if visit.visit_status_id is None or current in ("Scheduled", "Missed"):
            if cancelled is not None:
                visit.visit_status_id = cancelled.id
            visit.cancel_reason = "Lead converted to customer"
            record_audit(
                db, user.id, "cancel", "crm_visit", visit.id,
                new_values={"reason": "Lead converted to customer", "source": "conversion"},
            )
    db.add(
        CrmLeadStageHistory(
            lead_id=lead.id,
            from_stage_id=lead.stage_id,
            to_stage_id=lead.stage_id,
            changed_by=user.id,
            reason="conversion",
            note=f"Converted to customer {customer.customer_code}",
        )
    )
    db.flush()
    record_audit(
        db, user.id, "convert", "crm_lead", lead.id,
        new_values={"customer_id": customer.id, "customer_code": customer.customer_code},
    )
    return customer


@router.post("/leads/{lead_id}/convert")
def convert_to_customer(
    lead_id: str,
    payload: ConvertPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    lead = get_lead(db, user, lead_id)
    already = lead.status == "converted"
    customer = _convert_lead(
        db, lead, user,
        allow_duplicate=payload.allow_duplicate,
        name=payload.name,
        email=str(payload.email) if payload.email else None,
        address=payload.address,
    )
    db.commit()
    if already:
        return {"customer_id": customer.id, "message": "This lead is already a customer."}
    return {"customer_id": customer.id, "message": "Lead converted to a customer. The full lead history stays linked."}


# --------------------------------------------------------------------------- #
# Requirements, notes, messages and history
# --------------------------------------------------------------------------- #
@router.post("/leads/{lead_id}/requirements", status_code=201)
def add_requirement(
    lead_id: str,
    payload: RequirementPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    from app.models import CrmArea, CrmPriceRange, CrmProjectLookup, CrmRequirementType

    lead = get_lead(db, user, lead_id)
    for model, value, label in (
        (CrmPriceRange, payload.price_range_id, "price range"),
        (CrmRequirementType, payload.requirement_type_id, "requirement type"),
        (CrmArea, payload.area_id, "area"),
        (CrmProjectLookup, payload.project_id, "interested project"),
    ):
        if value and db.get(model, value) is None:
            raise AppError(422, f"Please choose a valid {label}.", "invalid_reference")
    values = payload.model_dump()
    if not any(value for value in values.values()):
        raise AppError(422, "Please fill in at least one requirement detail.", "empty_requirement")
    row = CrmLeadRequirement(lead_id=lead.id, created_by=user.id, **values)
    db.add(row)
    db.flush()
    record_audit(db, user.id, "create", "crm_requirement", row.id, new_values={**values, "lead_id": lead.id}, request=request)
    db.commit()
    return _requirements(db, lead.id, only=row.id)[0]


@router.get("/leads/{lead_id}/requirements")
def list_requirements(
    lead_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    get_lead(db, user, lead_id)
    return _requirements(db, lead_id)


@router.post("/leads/{lead_id}/notes", status_code=201)
def add_note(
    lead_id: str,
    payload: NotePayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    lead = get_lead(db, user, lead_id)
    row = CrmLeadNote(lead_id=lead.id, note=payload.note, created_by=user.id)
    db.add(row)
    db.flush()
    record_audit(db, user.id, "create", "crm_note", row.id, new_values={"note": payload.note, "lead_id": lead.id}, request=request)
    db.commit()
    return {"id": row.id, "note": row.note, "created_at": row.created_at.isoformat()}


@router.get("/leads/{lead_id}/messages")
def lead_messages(
    lead_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    get_lead(db, user, lead_id)
    rows = db.scalars(
        select(MessageLog).where(MessageLog.entity_type == "crm_lead", MessageLog.entity_id == lead_id).order_by(MessageLog.created_at.desc())
    ).all()
    return [
        {
            "id": row.id,
            "channel": row.channel,
            "recipient": row.recipient,
            "body": row.body,
            "status": row.status,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


@router.get("/transfers")
def transfer_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    type: str | None = Query(default=None, description="assign, transfer, shuffle, import, facebook or auto_performance"),
    role: str | None = Query(default=None, pattern="^(sr|cr)$"),
    lead_id: str | None = None,
    user_id: str | None = Query(default=None, description="Matches the from user, the to user or the person who did it."),
    date_from: date | None = None,
    date_to: date | None = None,
    search: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    stmt = select(CrmLeadAssignment).where(
        CrmLeadAssignment.lead_id.in_(lead_scope(select(CrmLead.id), db, user))
    )
    if type:
        stmt = stmt.where(CrmLeadAssignment.assignment_type == type)
    if role:
        stmt = stmt.where(CrmLeadAssignment.assignment_role == role)
    if lead_id:
        stmt = stmt.where(CrmLeadAssignment.lead_id == lead_id)
    if user_id:
        stmt = stmt.where(
            or_(
                CrmLeadAssignment.from_user_id == user_id,
                CrmLeadAssignment.to_user_id == user_id,
                CrmLeadAssignment.created_by == user_id,
            )
        )
    start, end = utc_bounds_for_local_dates(db, date_from, date_to)
    if start:
        stmt = stmt.where(CrmLeadAssignment.created_at >= start)
    if end:
        stmt = stmt.where(CrmLeadAssignment.created_at < end)
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            CrmLeadAssignment.lead_id.in_(
                select(CrmLead.id).where(or_(CrmLead.lead_code.ilike(term), CrmLead.name.ilike(term), CrmLead.mobile.ilike(term)))
            )
        )
    total = count_query(db, stmt)
    rows = db.scalars(
        stmt.order_by(CrmLeadAssignment.created_at.desc(), CrmLeadAssignment.id).offset((page - 1) * page_size).limit(page_size)
    ).all()
    lead_map = {
        row.id: row
        for row in db.scalars(select(CrmLead).where(CrmLead.id.in_([item.lead_id for item in rows]))).all()
    } if rows else {}
    user_map = user_names(db, [value for item in rows for value in (item.from_user_id, item.to_user_id, item.created_by)])
    items = []
    for row in rows:
        lead = lead_map.get(row.lead_id)
        items.append(
            {
                "id": row.id,
                "lead_id": row.lead_id,
                "lead_code": lead.lead_code if lead else None,
                "lead_name": lead.name if lead else None,
                "from_user_id": row.from_user_id,
                "from_user_name": user_map.get(row.from_user_id or ""),
                "to_user_id": row.to_user_id,
                "to_user_name": user_map.get(row.to_user_id or ""),
                "assignment_type": row.assignment_type,
                "assignment_role": row.assignment_role,
                "note": row.note,
                "created_by": row.created_by,
                "created_by_name": user_map.get(row.created_by or ""),
                "created_at": row.created_at.isoformat(),
            }
        )
    return page_dict(items, total, page, page_size)


@router.get("/call-logs")
def call_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    lead_id: str | None = None,
    user_id: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    stmt = select(CrmCallLog).where(CrmCallLog.lead_id.in_(lead_scope(select(CrmLead.id), db, user)))
    if lead_id:
        stmt = stmt.where(CrmCallLog.lead_id == lead_id)
    if user_id:
        stmt = stmt.where(CrmCallLog.user_id == user_id)
    # call_time is UTC; the filter dates are company-local days.
    start, end = utc_bounds_for_local_dates(db, date_from, date_to)
    if start is not None:
        stmt = stmt.where(CrmCallLog.call_time >= start)
    if end is not None:
        stmt = stmt.where(CrmCallLog.call_time < end)
    total = count_query(db, stmt)
    rows = db.scalars(stmt.order_by(CrmCallLog.call_time.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    users = user_names(db, [row.user_id for row in rows])
    leads = {row.id: row for row in db.scalars(select(CrmLead).where(CrmLead.id.in_([row.lead_id for row in rows if row.lead_id]))).all()} if rows else {}
    items = []
    for row in rows:
        lead = leads.get(row.lead_id or "")
        items.append(
            {
                "id": row.id,
                "lead_id": row.lead_id,
                "lead_code": lead.lead_code if lead else None,
                "lead_name": lead.name if lead else None,
                "user_id": row.user_id,
                "user_name": users.get(row.user_id or ""),
                "phone": row.phone,
                "call_type": row.call_type,
                "duration_seconds": row.duration_seconds,
                "connected": is_connected(row.call_type, row.duration_seconds),
                "call_time": row.call_time.isoformat(),
                "notes": row.notes,
                "source": row.source,
            }
        )
    return page_dict(items, total, page, page_size)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _activities(db: Session, lead_id: str) -> list[dict]:
    rows = db.scalars(
        select(CrmLeadActivity).where(CrmLeadActivity.lead_id == lead_id).order_by(CrmLeadActivity.created_at.desc())
    ).all()
    return _activity_payloads(db, list(rows))


def _activity_payload(db: Session, row: CrmLeadActivity) -> dict:
    return _activity_payloads(db, [row])[0]


def _activity_payloads(db: Session, rows: list[CrmLeadActivity]) -> list[dict]:
    from app.models import CrmProjectLookup

    statuses = named_map(db, CrmCommunicationStatus, [row.communication_status_id for row in rows])
    projects = named_map(db, CrmProjectLookup, [row.property_project_id for row in rows])
    users = user_names(db, [value for row in rows for value in (row.created_by, row.next_assignee_id)])
    return [
        {
            "id": row.id,
            "communication_status_id": row.communication_status_id,
            "communication_status_name": statuses.get(row.communication_status_id or ""),
            "activity_type": row.activity_type,
            "comment": row.comment,
            "sales_possibility": row.sales_possibility,
            "property_project_id": row.property_project_id,
            "property_project_name": projects.get(row.property_project_id or ""),
            "property_type": row.property_type,
            "property_description": row.property_description,
            "listed_price": float(row.listed_price) if row.listed_price is not None else None,
            "offered_price": float(row.offered_price) if row.offered_price is not None else None,
            "pricing_notes": row.pricing_notes,
            "next_activity_type": row.next_activity_type,
            "next_activity_at": row.next_activity_at.isoformat() if row.next_activity_at else None,
            "next_assignee_id": row.next_assignee_id,
            "next_assignee_name": users.get(row.next_assignee_id or ""),
            "next_note": row.next_note,
            "fulfilled_due_at": row.fulfilled_due_at.isoformat() if row.fulfilled_due_at else None,
            "visit_id": row.visit_id,
            "created_by": row.created_by,
            "created_by_name": users.get(row.created_by or ""),
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


def _requirements(db: Session, lead_id: str, only: str | None = None) -> list[dict]:
    from app.models import CrmArea, CrmPriceRange, CrmProjectLookup, CrmRequirementType

    stmt = select(CrmLeadRequirement).where(CrmLeadRequirement.lead_id == lead_id)
    if only:
        stmt = stmt.where(CrmLeadRequirement.id == only)
    rows = db.scalars(stmt.order_by(CrmLeadRequirement.created_at.desc())).all()
    prices = named_map(db, CrmPriceRange, [row.price_range_id for row in rows])
    kinds = named_map(db, CrmRequirementType, [row.requirement_type_id for row in rows])
    areas = named_map(db, CrmArea, [row.area_id for row in rows])
    projects = named_map(db, CrmProjectLookup, [row.project_id for row in rows])
    users = user_names(db, [row.created_by for row in rows])
    return [
        {
            "id": row.id,
            "price_range_id": row.price_range_id,
            "price_range_name": prices.get(row.price_range_id or ""),
            "requirement_type_id": row.requirement_type_id,
            "requirement_type_name": kinds.get(row.requirement_type_id or ""),
            "size": row.size,
            "area_id": row.area_id,
            "area_name": areas.get(row.area_id or ""),
            "property_type": row.property_type,
            "project_id": row.project_id,
            "project_name": projects.get(row.project_id or ""),
            "pricing_notes": row.pricing_notes,
            "description": row.description,
            "created_by_name": users.get(row.created_by or ""),
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


def _assignment_rows(db: Session, lead_id: str) -> list[dict]:
    rows = db.scalars(select(CrmLeadAssignment).where(CrmLeadAssignment.lead_id == lead_id).order_by(CrmLeadAssignment.created_at.desc())).all()
    users = user_names(db, [value for row in rows for value in (row.from_user_id, row.to_user_id, row.created_by)])
    return [
        {
            "id": row.id,
            "from_user_id": row.from_user_id,
            "from_user_name": users.get(row.from_user_id or ""),
            "to_user_id": row.to_user_id,
            "to_user_name": users.get(row.to_user_id or ""),
            "assignment_type": row.assignment_type,
            "assignment_role": row.assignment_role,
            "note": row.note,
            "created_by_name": users.get(row.created_by or ""),
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]


def _call_payload(row: CrmCallLog, users: dict[str, str]) -> dict:
    return {
        "id": row.id,
        "lead_id": row.lead_id,
        "user_id": row.user_id,
        "user_name": users.get(row.user_id or ""),
        "phone": row.phone,
        "call_type": row.call_type,
        "duration_seconds": row.duration_seconds,
        "connected": is_connected(row.call_type, row.duration_seconds),
        "call_time": row.call_time.isoformat(),
        "notes": row.notes,
        "source": row.source,
    }
