"""Save Call Dashboard meetings onto CRM leads.

Called from ``upsert_meetings`` for every new or changed meeting (pushed or pulled).
Only indoor and outdoor meetings with a customer touch leads:

* no matching lead -> a new lead (source "Call Dashboard", SE = the employee who held
  the meeting), unless the mobile belongs to a deleted lead;
* a "meeting" activity on the lead, updated (not repeated) when the meeting changes and
  removed when the Dashboard deletes the meeting; it also moves Last activity;
* the meeting's customer stage (hp / p / fup / ni / nr) becomes the lead stage, unless the
  meeting was cancelled or the lead's stage changed after the meeting was last edited.

Junk, sold (converted) and deleted leads are never changed; the meeting is only linked.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import TYPE_CHECKING

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.v1.crm.common import record_assignment, record_stage_change, team_for_user, try_clean_mobile
from app.core.clock import local_now, local_today
from app.core.database import now_utc
from app.models import CrmLead, CrmLeadActivity, CrmLeadSource, CrmLeadStage, CrmLeadStageHistory, CrmMeeting, User
from app.core.numbering import next_document_number

if TYPE_CHECKING:
    from app.api.v1.crm.meetings import MeetingIn

LEAD_TYPES = {"indoor", "outdoor"}
SOURCE_NAME = "Call Dashboard"
REASON = "call_dashboard"
STAGE_NAMES = {
    "hp": "High Potential",
    "p": "Potential",
    "fup": "Follow Up",
    "ni": "Not Interested",
    "nr": "Not Received",
}
STATUS_TEXT = {"in_progress": "in progress", "done": "done", "cancelled": "cancelled"}
PURPOSE_TEXT = {
    "emi": "EMI",
    "tb": "TB",
    "new_share": "New share",
    "visit": "Visit",
    "payment_collection": "Payment collection",
}
DHAKA = timezone(timedelta(hours=6))


class MeetingLeads:
    """Per-batch helper; caches stage and source lookups."""

    def __init__(self, db: Session):
        self.db = db
        self._stages: dict[str, str | None] = {}
        self._source_id: str | None = None
        self._default_stage: str | None | bool = False

    def forget(self) -> None:
        self._source_id = None

    # ------------------------------------------------------------------ lookups
    def stage_id(self, code: str | None) -> str | None:
        name = STAGE_NAMES.get(code or "")
        if not name:
            return None
        if name not in self._stages:
            self._stages[name] = self.db.scalar(
                select(CrmLeadStage.id)
                .where(func.lower(func.trim(CrmLeadStage.name)) == name.lower())
                .order_by(CrmLeadStage.is_active.desc(), CrmLeadStage.sort_order)
                .limit(1)
            )
        return self._stages[name]

    def default_stage_id(self) -> str | None:
        if self._default_stage is False:
            self._default_stage = self.db.scalar(
                select(CrmLeadStage.id).where(CrmLeadStage.name == "New Lead").limit(1)
            ) or self.db.scalar(select(CrmLeadStage.id).order_by(CrmLeadStage.sort_order).limit(1))
        return self._default_stage or None

    def source_id(self) -> str:
        if self._source_id is None:
            source = self.db.scalar(select(CrmLeadSource).where(func.lower(CrmLeadSource.name) == SOURCE_NAME.lower()))
            if source is None:
                source = CrmLeadSource(name=SOURCE_NAME, is_active=True, sort_order=100)
                self.db.add(source)
                self.db.flush()
            self._source_id = source.id
        return self._source_id

    # ------------------------------------------------------------------ create
    @staticmethod
    def wants_lead(item: MeetingIn) -> bool:
        return item.type in LEAD_TYPES and item.customer is not None and not item.deleted

    def create_lead(self, item: MeetingIn, user: User) -> CrmLead | None:
        """A new lead for an unknown customer, or None when it cannot or must not be made."""
        customer = item.customer
        mobile = try_clean_mobile(customer.mobile if customer else None)
        if not self.wants_lead(item) or not mobile:
            return None
        # A deleted lead keeps its number: do not bring the customer back as a new lead.
        if self.db.scalar(
            select(CrmLead.id).where(or_(CrmLead.mobile == mobile, CrmLead.secondary_phone == mobile)).limit(1)
        ):
            return None
        stage_id = self.stage_id(customer.stage) or self.default_stage_id()
        owner_id = user.id if user.status == "active" else None
        lead = CrmLead(
            lead_code=next_document_number("lead", session=self.db),
            lead_date=min(item.meeting_date, local_today(self.db)),
            name=(customer.name or item.title or mobile)[:150],
            mobile=mobile,
            lead_source_id=self.source_id(),
            assigned_sr_id=owner_id,
            team_id=team_for_user(self.db, owner_id),
            stage_id=stage_id,
            status="active",
            created_by=user.id,
            updated_by=user.id,
        )
        self.db.add(lead)
        self.db.flush()
        self.db.add(
            CrmLeadStageHistory(
                lead_id=lead.id, to_stage_id=stage_id, changed_by=user.id, reason=REASON,
                note="Lead created from a Call Dashboard meeting",
            )
        )
        if owner_id:
            record_assignment(self.db, lead, None, owner_id, "assign", user.id, "Call Dashboard meeting", "sr")
        return lead

    # ------------------------------------------------------------------ update
    def sync(self, row: CrmMeeting, item: MeetingIn, user: User, lead: CrmLead | None) -> bool:
        """Write the meeting onto its lead. True when an existing lead changed."""
        activity = self.db.get(CrmLeadActivity, row.lead_activity_id) if row.lead_activity_id else None
        editable = (
            lead is not None
            and item.type in LEAD_TYPES
            and lead.status == "active"
            and not lead.is_deleted
        )
        # Meeting deleted, moved to another lead, or no longer a customer meeting: drop its activity.
        if activity is not None and (
            item.deleted or lead is None or activity.lead_id != lead.id or item.type not in LEAD_TYPES
        ):
            self.db.delete(activity)
            row.lead_activity_id = None
            activity = None
        if item.deleted or not editable:
            return False

        changed = False
        held_at = _meeting_time(item)
        comment = _comment(item)
        if activity is None:
            activity = CrmLeadActivity(
                lead_id=lead.id,
                activity_type="meeting",
                comment=comment,
                created_by=user.id,
                created_at=min(held_at.astimezone(timezone.utc).replace(tzinfo=None), now_utc()),
            )
            self.db.add(activity)
            self.db.flush()
            row.lead_activity_id = activity.id
            changed = True
        elif activity.comment != comment:
            activity.comment = comment
            changed = True

        held_local = min(held_at.replace(tzinfo=None), local_now(self.db))
        if lead.last_activity_at is None or lead.last_activity_at < held_local:
            lead.last_activity_at = held_local
            changed = True

        target = self.stage_id(item.customer.stage if item.customer else None)
        if item.status != "cancelled" and target and target != lead.stage_id:
            last_change = self.db.scalar(
                select(func.max(CrmLeadStageHistory.created_at)).where(CrmLeadStageHistory.lead_id == lead.id)
            )
            # Do not undo a stage set in the CRM after the meeting was last edited.
            if last_change is None or row.source_updated_at > last_change:
                note = f"Meeting {item.meeting_date.strftime('%d %b %Y')}"
                changed = record_stage_change(self.db, lead, target, user.id, REASON, note) or changed
        return changed


def _meeting_time(item: MeetingIn) -> datetime:
    """When the meeting was held, as an aware Dhaka time (noon when no start time is given)."""
    if item.start_time:
        hour, minute = (int(part) for part in item.start_time.split(":"))
        clock = time(hour, minute)
    else:
        clock = time(12, 0)
    return datetime.combine(item.meeting_date, clock, tzinfo=DHAKA)


def _comment(item: MeetingIn) -> str:
    kind = "Indoor" if item.type == "indoor" else "Outdoor"
    when = item.meeting_date.strftime("%d %b %Y")
    if item.start_time:
        when += f" {item.start_time}" + (f"-{item.end_time}" if item.end_time else "")
    parts = [f"{kind} meeting {STATUS_TEXT.get(item.status, item.status)}", when]
    if item.duration_min:
        parts.append(f"{item.duration_min} min")
    if item.purpose:
        parts.append(PURPOSE_TEXT.get(item.purpose, item.purpose))
    clients = (item.clients or 0) + (item.extra_clients or 0)
    guests = (item.guests or 0) + (item.extra_guests or 0)
    if clients or guests:
        parts.append(f"Clients {clients}, guests {guests}")
    if item.employee_name:
        parts.append(f"by {item.employee_name}")
    text = " · ".join(parts)
    if item.status == "cancelled" and item.cancel_reason:
        text += f"\nCancelled: {item.cancel_reason}"
    if item.note:
        text += f"\n{item.note}"
    return text
