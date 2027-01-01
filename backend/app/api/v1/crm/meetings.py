"""Meetings from the Sunset Call Dashboard.

* ``POST /crm/meetings/sync``: the Dashboard sends 1-200 meetings at a time. Each one is
  upserted by ``external_id``; older copies (by ``updated_at``) are skipped and a bad
  meeting is reported in ``errors`` without stopping the rest. API guide:
  ``docs/meeting-sync-api.md``.
* ``GET /crm/meetings``: the list, scoped like leads: your own meetings, your team's
  when you lead an active team, meetings with leads you can see, or all with View All.
"""

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.utils import count_query, page_dict
from app.api.v1.crm.common import lead_team_ids, scoped_lead_ids, team_member_ids, try_clean_mobile
from app.core.audit import record_audit
from app.core.database import get_db, now_utc
from app.core.errors import AppError, not_found
from app.core.permissions import can_view_all
from app.models import CrmCampaign, CrmLead, CrmLeadActivity, CrmMeeting, Employee, User
from app.services.meeting_leads import MeetingLeads

router = APIRouter()
log = logging.getLogger("app.meetings")
GROUP = "crm"
MAX_BATCH = 200
DHAKA = timezone(timedelta(hours=6))

MeetingType = Literal["indoor", "outdoor", "team", "mg", "fair"]
MeetingStatus = Literal["in_progress", "done", "cancelled"]
MeetingPurpose = Literal["emi", "tb", "new_share", "visit", "payment_collection"]
CustomerStage = Literal["hp", "p", "fup", "ni", "nr"]
HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


def _blank_to_none(value: Any) -> Any:
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)  # ids such as 4512 may arrive as numbers
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


class MeetingCustomer(BaseModel):
    model_config = ConfigDict(extra="ignore")

    crm_lead_id: str | None = Field(default=None, max_length=36)
    lead_code: str | None = Field(default=None, max_length=30)
    name: str | None = Field(default=None, max_length=150)
    mobile: str | None = Field(default=None, max_length=30)
    stage: CustomerStage | None = None

    _clean = field_validator("crm_lead_id", "lead_code", "name", "mobile", "stage", mode="before")(_blank_to_none)

    @field_validator("stage", mode="before")
    @classmethod
    def _lower_stage(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value


class MeetingIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    external_id: str = Field(min_length=1, max_length=64)
    job_id: str = Field(min_length=1, max_length=30)
    employee_name: str | None = Field(default=None, max_length=150)
    meeting_date: date
    type: MeetingType
    title: str | None = Field(default=None, max_length=200)
    start_time: str | None = Field(default=None, pattern=HHMM)
    end_time: str | None = Field(default=None, pattern=HHMM)
    duration_min: int | None = Field(default=0, ge=0, le=10_080)
    status: MeetingStatus
    cancel_reason: str | None = Field(default=None, max_length=255)
    purpose: MeetingPurpose | None = None
    customer: MeetingCustomer | None = None
    clients: int | None = Field(default=0, ge=0, le=10_000)
    guests: int | None = Field(default=0, ge=0, le=10_000)
    extra_clients: int | None = Field(default=0, ge=0, le=10_000)
    extra_guests: int | None = Field(default=0, ge=0, le=10_000)
    fair_crm_id: str | None = Field(default=None, max_length=36)
    note: str | None = Field(default=None, max_length=5000)
    deleted: bool | None = False
    updated_at: datetime

    _clean = field_validator(
        "external_id", "job_id", "employee_name", "title", "start_time", "end_time",
        "cancel_reason", "purpose", "fair_crm_id", "note", mode="before",
    )(_blank_to_none)

    @field_validator("type", "status", "purpose", mode="before")
    @classmethod
    def _lower(cls, value: Any) -> Any:
        return value.strip().lower() if isinstance(value, str) else value


class MeetingSyncRequest(BaseModel):
    # Each meeting is checked on its own so one bad meeting does not reject the batch.
    meetings: list[dict[str, Any]] = Field(min_length=1, max_length=MAX_BATCH)


def _utc_naive(value: datetime) -> datetime:
    """Dashboard times carry an offset; a time without one is read as Dhaka time."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=DHAKA)
    return value.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0)


def _validation_message(error: ValidationError) -> str:
    parts = []
    for item in error.errors()[:3]:
        field = ".".join(str(part) for part in item.get("loc", ()))
        parts.append(f"{field}: {item.get('msg', 'invalid')}" if field else str(item.get("msg", "invalid")))
    return "; ".join(parts) or "invalid meeting"


class _Resolver:
    """Per-batch caches for users, leads and campaigns."""

    def __init__(self, db: Session):
        self.db = db
        self.users: dict[str, User | None] = {}
        self.campaigns: dict[str, bool] = {}

    def user(self, job_id: str) -> User | None:
        key = job_id.strip().upper()
        if key not in self.users:
            self.users[key] = self.db.scalar(
                select(User).join(Employee, User.employee_id == Employee.id).where(func.upper(Employee.employee_code) == key)
            )
        return self.users[key]

    def lead(self, customer: MeetingCustomer | None) -> CrmLead | None:
        if customer is None:
            return None
        live = CrmLead.is_deleted.is_(False)
        if customer.crm_lead_id:
            found = self.db.scalar(select(CrmLead).where(CrmLead.id == customer.crm_lead_id, live))
            if found:
                return found
        if customer.lead_code:
            found = self.db.scalar(
                select(CrmLead).where(func.upper(CrmLead.lead_code) == customer.lead_code.upper(), live)
            )
            if found:
                return found
        mobile = try_clean_mobile(customer.mobile)
        if mobile:
            return self.db.scalar(
                select(CrmLead)
                .where(or_(CrmLead.mobile == mobile, CrmLead.secondary_phone == mobile), live)
                .order_by(CrmLead.created_at.desc())
                .limit(1)
            )
        return None

    def campaign_id(self, value: str | None) -> str | None:
        if not value:
            return None
        if value not in self.campaigns:
            self.campaigns[value] = self.db.get(CrmCampaign, value) is not None
        return value if self.campaigns[value] else None


def _apply(row: CrmMeeting, item: MeetingIn, user: User, lead: CrmLead | None, campaign_id: str | None) -> None:
    customer = item.customer
    row.user_id = user.id
    # Store the employee's own Job ID, not however the Dashboard spelled it.
    row.job_id = user.employee.employee_code if user.employee else item.job_id
    row.employee_name = item.employee_name or user.name
    row.meeting_date = item.meeting_date
    row.meeting_type = item.type
    row.title = item.title
    row.start_time = item.start_time
    row.end_time = item.end_time
    row.duration_min = item.duration_min or 0
    row.status = item.status
    row.cancel_reason = item.cancel_reason if item.status == "cancelled" else None
    row.purpose = item.purpose
    row.lead_id = lead.id if lead else None
    row.customer_name = customer.name if customer else None
    row.customer_mobile = (try_clean_mobile(customer.mobile) or customer.mobile) if customer and customer.mobile else None
    row.customer_lead_code = (lead.lead_code if lead else customer.lead_code) if customer else None
    row.customer_stage = customer.stage if customer else None
    row.clients = item.clients or 0
    row.guests = item.guests or 0
    row.extra_clients = item.extra_clients or 0
    row.extra_guests = item.extra_guests or 0
    row.campaign_id = campaign_id
    row.note = item.note
    row.is_deleted = bool(item.deleted)
    row.source_updated_at = _utc_naive(item.updated_at)


@router.post("/meetings/sync")
def sync_meetings(
    payload: MeetingSyncRequest,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission(GROUP, "edit")),
):
    # The Dashboard writes every employee's meetings, so the token needs CRM View All.
    if not can_view_all(db, actor, GROUP):
        raise AppError(403, "This account may not sync meetings. It needs CRM View All and Edit.", "meeting_sync_not_allowed")

    result = upsert_meetings(db, payload.meetings, actor.id)
    if result["created"] or result["updated"]:
        record_audit(
            db, actor.id, "meeting_sync", "crm_meeting", None,
            new_values={
                **{k: result[k] for k in ("received", "created", "updated", "skipped", "leads_created", "leads_updated")},
                "errors": len(result["errors"]),
            },
            request=request,
        )
    db.commit()
    return result


def upsert_meetings(db: Session, raws: list[Any], actor_id: str | None) -> dict[str, Any]:
    """Save Dashboard meetings (pushed or pulled). Flushes but does not commit."""
    resolver = _Resolver(db)
    leads = MeetingLeads(db)
    counts = {"created": 0, "updated": 0, "skipped": 0, "leads_created": 0, "leads_updated": 0}
    errors: list[dict[str, Any]] = []

    for raw in raws:
        raw_id = raw.get("external_id") if isinstance(raw, dict) else None
        external_ref = str(raw_id).strip() if raw_id not in (None, "") else None
        try:
            item = MeetingIn.model_validate(raw)
        except ValidationError as exc:
            errors.append({"external_id": external_ref, "error": _validation_message(exc)})
            continue

        user = resolver.user(item.job_id)
        if user is None:
            errors.append({"external_id": item.external_id, "error": "job_id not found"})
            continue

        incoming_at = _utc_naive(item.updated_at)
        row = db.scalar(select(CrmMeeting).where(CrmMeeting.external_id == item.external_id))
        if row is not None and (row.removed_at or row.source_updated_at >= incoming_at):
            counts["skipped"] += 1
            continue

        try:
            with db.begin_nested():
                lead = resolver.lead(item.customer)
                new_lead = leads.create_lead(item, user) if lead is None else None
                lead = lead or new_lead
                campaign_id = resolver.campaign_id(item.fair_crm_id)
                created = row is None
                if row is None:
                    row = CrmMeeting(external_id=item.external_id, synced_by=actor_id)
                    db.add(row)
                _apply(row, item, user, lead, campaign_id)
                row.synced_by = actor_id
                db.flush()
                lead_changed = leads.sync(row, item, user, lead)
                db.flush()
            counts["created" if created else "updated"] += 1
            if new_lead is not None:
                counts["leads_created"] += 1
            elif lead_changed:
                counts["leads_updated"] += 1
        except Exception:  # one broken row must not lose the rest of the batch
            log.exception("Meeting %s could not be saved", item.external_id)
            leads.forget()  # the savepoint may have dropped a lead source made for this row
            errors.append({"external_id": item.external_id, "error": "could not be saved"})

    return {"received": len(raws), **counts, "errors": errors}


# --------------------------------------------------------------------------- #
# Pull from the Call Dashboard (also runs on a timer; see app/services/meeting_fetch.py)
# --------------------------------------------------------------------------- #
@router.get("/meetings/fetch-status")
def meeting_fetch_status(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission(GROUP, "view")),
):
    from app.services import meeting_fetch

    return meeting_fetch.status(db)


@router.post("/meetings/fetch")
def fetch_meetings_now(
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    """Pull new and changed meetings from the Call Dashboard now (the Refresh button)."""
    from app.services import meeting_fetch

    return meeting_fetch.fetch_meetings(db, trigger="manual", actor_id=user.id)


# --------------------------------------------------------------------------- #
# List
# --------------------------------------------------------------------------- #
def meeting_scope(stmt: Any, db: Session, user: User) -> Any:
    if can_view_all(db, user, GROUP):
        return stmt
    conditions = [CrmMeeting.user_id == user.id, CrmMeeting.lead_id.in_(scoped_lead_ids(db, user))]
    member_ids = team_member_ids(db, lead_team_ids(db, user))
    if member_ids:
        conditions.append(CrmMeeting.user_id.in_(member_ids))
    return stmt.where(or_(*conditions))


def _payloads(db: Session, rows: list[CrmMeeting]) -> list[dict]:
    lead_ids = {row.lead_id for row in rows if row.lead_id}
    leads = (
        {lead.id: lead for lead in db.scalars(select(CrmLead).where(CrmLead.id.in_(lead_ids))).all()} if lead_ids else {}
    )
    campaign_ids = {row.campaign_id for row in rows if row.campaign_id}
    campaigns = (
        dict(db.execute(select(CrmCampaign.id, CrmCampaign.name).where(CrmCampaign.id.in_(campaign_ids))).all())
        if campaign_ids
        else {}
    )
    user_ids = {row.user_id for row in rows if row.user_id}
    names = dict(db.execute(select(User.id, User.name).where(User.id.in_(user_ids))).all()) if user_ids else {}
    result = []
    for row in rows:
        lead = leads.get(row.lead_id or "")
        result.append(
            {
                "id": row.id,
                "external_id": row.external_id,
                "meeting_date": row.meeting_date.isoformat(),
                "start_time": row.start_time,
                "end_time": row.end_time,
                "duration_min": row.duration_min,
                "user_id": row.user_id,
                "employee_name": names.get(row.user_id or "") or row.employee_name,
                "job_id": row.job_id,
                "type": row.meeting_type,
                "title": row.title,
                "status": row.status,
                "cancel_reason": row.cancel_reason,
                "purpose": row.purpose,
                "lead_id": row.lead_id,
                "lead_code": lead.lead_code if lead else row.customer_lead_code,
                "lead_name": lead.name if lead else None,
                "customer_name": row.customer_name or (lead.name if lead else None),
                "customer_mobile": row.customer_mobile,
                "customer_stage": row.customer_stage,
                "clients": row.clients,
                "guests": row.guests,
                "extra_clients": row.extra_clients,
                "extra_guests": row.extra_guests,
                "campaign_id": row.campaign_id,
                "campaign_name": campaigns.get(row.campaign_id or ""),
                "note": row.note,
                "updated_at": row.source_updated_at.isoformat(),
            }
        )
    return result


@router.get("/meetings")
def list_meetings(
    page: int = Query(1, ge=1, le=100_000),
    page_size: int = Query(20, ge=1, le=200),
    date_from: date | None = None,
    date_to: date | None = None,
    job_id: str | None = Query(default=None, max_length=30, description="Employee Job ID (not case-sensitive)."),
    user_id: str | None = Query(default=None, max_length=36),
    meeting_type: MeetingType | None = Query(default=None, alias="type"),
    status: MeetingStatus | None = None,
    purpose: MeetingPurpose | None = None,
    lead_id: str | None = Query(default=None, max_length=36),
    search: str | None = Query(default=None, max_length=100),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    stmt = meeting_scope(select(CrmMeeting).where(CrmMeeting.is_deleted.is_(False)), db, user)
    if date_from:
        stmt = stmt.where(CrmMeeting.meeting_date >= date_from)
    if date_to:
        stmt = stmt.where(CrmMeeting.meeting_date <= date_to)
    if job_id and job_id.strip():
        stmt = stmt.where(func.upper(CrmMeeting.job_id) == job_id.strip().upper())
    if user_id:
        stmt = stmt.where(CrmMeeting.user_id == user_id)
    if meeting_type:
        stmt = stmt.where(CrmMeeting.meeting_type == meeting_type)
    if purpose:
        stmt = stmt.where(CrmMeeting.purpose == purpose)
    if lead_id:
        stmt = stmt.where(CrmMeeting.lead_id == lead_id)
    if search and search.strip():
        term = f"%{search.strip()}%"
        stmt = stmt.where(
            or_(
                CrmMeeting.title.ilike(term),
                CrmMeeting.customer_name.ilike(term),
                CrmMeeting.customer_mobile.ilike(term),
                CrmMeeting.customer_lead_code.ilike(term),
                CrmMeeting.employee_name.ilike(term),
                CrmMeeting.job_id.ilike(term),
            )
        )

    # Summary counts ignore the status filter so the chips always show every status.
    summary_rows = db.execute(
        select(
            CrmMeeting.status,
            func.count(CrmMeeting.id),
            func.coalesce(func.sum(CrmMeeting.duration_min), 0),
            func.coalesce(func.sum(CrmMeeting.clients + CrmMeeting.extra_clients), 0),
            func.coalesce(func.sum(CrmMeeting.guests + CrmMeeting.extra_guests), 0),
        )
        .where(CrmMeeting.id.in_(stmt.with_only_columns(CrmMeeting.id)))
        .group_by(CrmMeeting.status)
    ).all()
    summary = {"total": 0, "in_progress": 0, "done": 0, "cancelled": 0, "duration_min": 0, "clients": 0, "guests": 0}
    for state, count, minutes, clients, guests in summary_rows:
        summary[state] = int(count)
        summary["total"] += int(count)
        if state != "cancelled":
            summary["duration_min"] += int(minutes)
            summary["clients"] += int(clients)
            summary["guests"] += int(guests)

    if status:
        stmt = stmt.where(CrmMeeting.status == status)
    total = count_query(db, stmt)
    rows = db.scalars(
        stmt.order_by(
            CrmMeeting.meeting_date.desc(),
            func.coalesce(CrmMeeting.start_time, "").desc(),
            CrmMeeting.created_at.desc(),
        )
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return {
        **page_dict(_payloads(db, list(rows)), total, page, page_size),
        "summary": summary,
        "can_delete": _is_super_admin(user),
    }


def _is_super_admin(user: User) -> bool:
    return bool(user.role and user.role.slug == "super_admin")


@router.delete("/meetings/{meeting_id}")
def delete_meeting(
    meeting_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    """Super Admin only. The meeting and its activity on the lead go; the lead stays."""
    if not _is_super_admin(user):
        raise AppError(403, "Only a Super Admin can delete meetings.", "super_admin_only")
    row = db.get(CrmMeeting, meeting_id)
    if row is None or row.is_deleted:
        raise not_found("Meeting")
    if row.lead_activity_id:
        activity = db.get(CrmLeadActivity, row.lead_activity_id)
        if activity is not None:
            db.delete(activity)
        row.lead_activity_id = None
    row.is_deleted = True
    row.removed_at = now_utc()
    record_audit(
        db, user.id, "delete", "crm_meeting", row.id,
        old_values={"external_id": row.external_id, "meeting_date": row.meeting_date.isoformat(), "job_id": row.job_id},
        request=request,
    )
    db.commit()
    return {"message": "Meeting deleted."}
