"""Follow-up workspace logic shared by the lead follow-up endpoint and visit completion."""

from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.crm.common import record_stage_change
from app.core.audit import record_audit
from app.core.clock import local_now
from app.core.database import now_utc
from app.core.errors import AppError
from app.models import (
    CrmCallLog,
    CrmCommunicationStatus,
    CrmLead,
    CrmLeadActivity,
    CrmLeadStage,
    CrmProjectLookup,
    CrmVisit,
    CrmVisitPlace,
    CrmVisitStatus,
    User,
)
from app.schemas.crm import FollowUpPayload
from app.services.crm_reminders import clear_unread_followup_reminders

NEXT_DATE_GRACE = timedelta(minutes=5)


def apply_follow_up(
    db: Session,
    lead: CrmLead,
    user: User,
    data: FollowUpPayload,
    *,
    request=None,
    visit_id: str | None = None,
) -> dict:
    """Save one follow-up on a lead (caller commits).

    * adds the activity to the history and updates the lead's last activity;
    * records which scheduled item it fulfilled (``fulfilled_due_at``);
    * schedules the next activity (a next *visit* also creates a visit record);
    * changes the stage when the communication status is mapped to one
      (journey reason ``automation``).
    """
    if lead.status == "junk":
        raise AppError(409, "This lead is in the junk list. Restore the lead first, then add a follow-up.", "lead_is_junk")
    if lead.status == "converted":
        raise AppError(409, "This lead is already a customer, so new follow-ups are closed.", "lead_converted")

    status = db.get(CrmCommunicationStatus, data.communication_status_id)
    if status is None or not status.is_active:
        raise AppError(422, "Please choose a valid communication status.", "invalid_status")
    if data.property_project_id and db.get(CrmProjectLookup, data.property_project_id) is None:
        raise AppError(422, "Please choose a valid interested project.", "invalid_reference")
    if data.visit_place_id and db.get(CrmVisitPlace, data.visit_place_id) is None:
        raise AppError(422, "Please choose a valid visit place.", "invalid_visit_place")
    if data.next_assignee_id:
        assignee = db.get(User, data.next_assignee_id)
        if assignee is None or assignee.status != "active":
            raise AppError(422, "Please choose an active person for the next activity.", "invalid_user")

    now_local = local_now(db)
    if data.next_activity_type != "stop":
        if data.next_activity_at is None:
            raise AppError(422, "Please choose the next date and time, or choose Stop.", "next_activity_required")
        if data.next_activity_at < now_local - NEXT_DATE_GRACE:
            raise AppError(422, "The next date and time cannot be in the past.", "next_activity_in_past")

    previous_due = lead.next_activity_at
    activity = CrmLeadActivity(
        lead_id=lead.id,
        communication_status_id=status.id,
        activity_type=data.activity_type,
        comment=data.comment,
        sales_possibility=data.sales_possibility,
        property_project_id=data.property_project_id,
        property_type=data.property_type,
        property_description=data.property_description,
        listed_price=data.listed_price,
        offered_price=data.offered_price,
        pricing_notes=data.pricing_notes,
        next_activity_type=data.next_activity_type,
        next_activity_at=None if data.next_activity_type == "stop" else data.next_activity_at,
        next_assignee_id=data.next_assignee_id,
        next_note=data.next_note,
        fulfilled_due_at=previous_due,
        visit_id=visit_id,
        created_by=user.id,
    )
    db.add(activity)
    lead.last_activity_at = now_local
    lead.updated_by = user.id
    if data.property_project_id and not lead.project_id:
        lead.project_id = data.property_project_id

    created_visit: CrmVisit | None = None
    if data.next_activity_type == "stop":
        lead.next_activity_at = None
        lead.next_activity_type = None
        lead.next_activity_note = None
        lead.next_assignee_id = None
    else:
        lead.next_activity_at = data.next_activity_at
        lead.next_activity_type = data.next_activity_type
        lead.next_activity_note = data.next_note
        lead.next_assignee_id = data.next_assignee_id or lead.assigned_sr_id
        if data.next_activity_type == "visit":
            scheduled = db.scalar(select(CrmVisitStatus).where(CrmVisitStatus.name == "Scheduled"))
            created_visit = CrmVisit(
                lead_id=lead.id,
                visit_place_id=data.visit_place_id,
                visit_date=data.next_activity_at.date(),
                visit_time=data.next_activity_at.strftime("%H:%M"),
                assigned_user_id=lead.next_assignee_id,
                visit_status_id=scheduled.id if scheduled else None,
                note=data.next_note,
                visit_type="visit",
                created_by=user.id,
            )
            db.add(created_visit)

    stage_changed: CrmLeadStage | None = None
    if status.mapped_stage_id:
        if record_stage_change(
            db, lead, status.mapped_stage_id, user.id, "automation",
            f"Communication status: {status.name}",
        ):
            stage_changed = db.get(CrmLeadStage, status.mapped_stage_id)

    if data.activity_type == "call":
        db.add(
            CrmCallLog(
                lead_id=lead.id,
                user_id=user.id,
                phone=lead.mobile,
                call_type=data.call_type or "outgoing",
                duration_seconds=data.duration_seconds or 0,
                call_time=now_utc(),
                notes=data.comment,
                source="manual",
                communication_status_id=status.id,
            )
        )

    clear_unread_followup_reminders(db, lead.id)
    db.flush()
    if created_visit is not None:
        activity.visit_id = created_visit.id
        record_audit(
            db, user.id, "create", "crm_visit", created_visit.id,
            new_values={"lead_id": lead.id, "from": "follow_up"}, request=request,
        )
    record_audit(
        db, user.id, "follow_up", "crm_lead", lead.id,
        new_values={
            "activity_id": activity.id,
            "status": status.name,
            "comment": data.comment,
            "next": data.next_activity_type,
            "stage_changed_to": stage_changed.name if stage_changed else None,
        },
        request=request,
    )

    if stage_changed:
        message = f"Follow-up saved. Lead stage changed to {stage_changed.name} automatically."
    elif data.next_activity_type == "stop":
        message = "Follow-up saved. No further activity is scheduled."
    else:
        message = "Follow-up saved. The next activity has been scheduled."
    return {
        "message": message,
        "stage_changed_to": stage_changed.name if stage_changed else None,
        "activity": activity,
        "visit": created_visit,
    }
