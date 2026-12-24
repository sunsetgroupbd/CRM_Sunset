"""In-app follow-up reminders and daily follow-up summaries.

Reminders are generated lazily when a signed-in user reads their notifications
(the top bar polls the unread count every minute, so no background worker is
needed). Everything is scoped through the same CRM visibility rules as leads:
a personal reminder can only belong to a user who can see that lead.
"""

from datetime import datetime, time, timedelta

from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.clock import local_now
from app.core.permissions import get_permissions
from app.models import (
    CrmLead,
    CrmLeadStage,
    CrmSetting,
    Notification,
    User,
)

REMINDER_MINUTES = 15
SUMMARY_HOUR = 9
SUMMARY_TOP_OVERDUE = 3
ACTIVATION_KEY = "followup_reminders_started_at"
REMINDER_TYPE = "followup"
SUMMARY_TYPE = "followup_summary"
SUMMARY_ENTITY = "crm_followup_summary"
LEAD_ENTITY = "crm_lead"

ACTIVITY_LABELS = {
    "call": "Call",
    "visit": "Visit",
    "task": "Task",
    "follow_up": "Follow-up",
}


class _OwnerResolver:
    """Find the person responsible for a lead's next activity.

    Order: next assignee, assigned Sales Executive, assigned Customer
    Representative, then the creator of an unassigned lead. A candidate only
    counts when the user is active, has CRM view permission and can see the
    lead through the normal lead scope.
    """

    def __init__(self, db: Session):
        self.db = db
        self._users: dict[str, User | None] = {}
        self._role_permissions: dict[str, dict] = {}
        self._lead_teams: dict[str, list[str]] = {}
        self._team_members: dict[tuple[str, ...], list[str]] = {}

    def user(self, user_id: str | None) -> User | None:
        if not user_id:
            return None
        if user_id not in self._users:
            self._users[user_id] = self.db.get(User, user_id)
        return self._users[user_id]

    def _crm_flags(self, user: User) -> dict:
        if user.role_id not in self._role_permissions:
            self._role_permissions[user.role_id] = get_permissions(self.db, user.role_id)
        return self._role_permissions[user.role_id].get("crm") or {}

    def permissions_for(self, user: User) -> dict:
        return self._crm_flags(user)

    def _valid(self, user: User) -> bool:
        if user.status != "active":
            return False
        flags = self._crm_flags(user)
        return bool(flags.get("view") or flags.get("view_all"))

    def _can_see(self, user: User, lead: CrmLead) -> bool:
        if self._crm_flags(user).get("view_all"):
            return True
        if lead.assigned_sr_id == user.id or lead.assigned_cr_id == user.id:
            return True
        if (
            lead.created_by == user.id
            and lead.assigned_sr_id is None
            and lead.assigned_cr_id is None
        ):
            return True
        from app.api.v1.crm.common import lead_team_ids, team_member_ids

        if user.id not in self._lead_teams:
            self._lead_teams[user.id] = lead_team_ids(self.db, user)
        team_ids = self._lead_teams[user.id]
        if not team_ids:
            return False
        if lead.team_id in team_ids:
            return True
        key = tuple(sorted(team_ids))
        if key not in self._team_members:
            self._team_members[key] = team_member_ids(self.db, list(team_ids))
        members = self._team_members[key]
        return lead.assigned_sr_id in members or lead.assigned_cr_id in members

    def resolve(self, lead: CrmLead) -> str | None:
        candidates: list[str | None] = [
            lead.next_assignee_id,
            lead.assigned_sr_id,
            lead.assigned_cr_id,
        ]
        if lead.assigned_sr_id is None and lead.assigned_cr_id is None:
            candidates.append(lead.created_by)
        seen: set[str] = set()
        for user_id in candidates:
            if not user_id or user_id in seen:
                continue
            seen.add(user_id)
            user = self.user(user_id)
            if user is not None and self._valid(user) and self._can_see(user, lead):
                return user.id
        return None

    def name(self, user_id: str) -> str:
        user = self.user(user_id)
        return user.name if user is not None else "Unknown user"


def _reminder_started_at(db: Session, now: datetime) -> tuple[datetime, bool]:
    """One company-wide activation time so old overdue leads are not reminded in a burst."""
    row = db.scalar(select(CrmSetting).where(CrmSetting.key == ACTIVATION_KEY))
    if row is not None and isinstance(row.value, str):
        try:
            return datetime.fromisoformat(row.value), False
        except ValueError:
            pass
    value = now.isoformat(timespec="seconds")
    if row is None:
        db.add(
            CrmSetting(
                key=ACTIVATION_KEY,
                value=value,
                description="Follow-up reminders start time (company local time)",
            )
        )
    else:
        row.value = value
    return now, True


def _lead_key(lead_id: str, user_id: str, scheduled: datetime) -> str:
    return f"followup:{lead_id}:{user_id}:{scheduled.isoformat(timespec='seconds')}"


def _summary_key(user_id: str, day) -> str:
    return f"followup-summary:{user_id}:{day.isoformat()}"


def _activity_label(activity_type: str | None) -> str:
    return ACTIVITY_LABELS.get(activity_type or "follow_up", "Follow-up")


def _clock(value: datetime) -> str:
    return value.strftime("%I:%M %p").lstrip("0")


def _short_date(value: datetime) -> str:
    return value.strftime("%d %b").lstrip("0")


def _relative_day(due: datetime, now: datetime) -> str:
    if due.date() == now.date():
        return "today"
    if due.date() == now.date() + timedelta(days=1):
        return "tomorrow"
    return f"on {_short_date(due)}"


def _elapsed(delta: timedelta) -> str:
    minutes = max(0, int(delta.total_seconds() // 60))
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes and not days:
        parts.append(f"{minutes}m")
    return " ".join(parts) or "less than a minute"


def _message_part(value: str) -> str:
    cleaned = " ".join(value.split())
    return cleaned


def _cleanup_stale_for_user(
    db: Session,
    user: User,
    resolver: _OwnerResolver,
) -> bool:
    """Remove unread personal reminders whose lead, owner or schedule no longer matches."""
    rows = db.scalars(
        select(Notification).where(
            Notification.user_id == user.id,
            Notification.notification_type == REMINDER_TYPE,
            Notification.is_read.is_(False),
        )
    ).all()
    if not rows:
        return False
    lead_ids = {row.entity_id for row in rows if row.entity_type == LEAD_ENTITY and row.entity_id}
    leads = {
        lead.id: lead
        for lead in db.scalars(select(CrmLead).where(CrmLead.id.in_(lead_ids))).all()
    } if lead_ids else {}
    changed = False
    for row in rows:
        lead = leads.get(row.entity_id or "")
        expected = None
        if (
            lead is not None
            and row.entity_type == LEAD_ENTITY
            and lead.status == "active"
            and not lead.is_deleted
            and lead.next_activity_at is not None
            and (lead.next_activity_type or "follow_up") != "stop"
            and resolver.resolve(lead) == user.id
        ):
            expected = _lead_key(lead.id, user.id, lead.next_activity_at)
        if row.dedupe_key != expected:
            db.delete(row)
            changed = True
    return changed


def _create_personal_reminders(
    db: Session,
    user: User,
    now: datetime,
    started_at: datetime,
    resolver: _OwnerResolver,
) -> bool:
    deadline = now + timedelta(minutes=REMINDER_MINUTES)
    stmt = select(CrmLead).where(
        CrmLead.status == "active",
        CrmLead.is_deleted.is_(False),
        CrmLead.next_activity_at.is_not(None),
        CrmLead.next_activity_at >= started_at,
        CrmLead.next_activity_at <= deadline,
        or_(CrmLead.next_activity_type.is_(None), CrmLead.next_activity_type != "stop"),
        or_(
            CrmLead.next_assignee_id == user.id,
            CrmLead.assigned_sr_id == user.id,
            CrmLead.assigned_cr_id == user.id,
            CrmLead.created_by == user.id,
        ),
    ).order_by(CrmLead.next_activity_at.asc(), CrmLead.id.asc())
    leads = [
        lead for lead in db.scalars(stmt).all() if resolver.resolve(lead) == user.id
    ]
    if not leads:
        return False

    keys = {
        lead.id: _lead_key(lead.id, user.id, lead.next_activity_at)
        for lead in leads
    }
    existing = set(
        db.scalars(
            select(Notification.dedupe_key).where(Notification.dedupe_key.in_(list(keys.values())))
        ).all()
    )
    stage_ids = {lead.stage_id for lead in leads if lead.stage_id}
    stages = {
        stage.id: stage.name
        for stage in db.scalars(select(CrmLeadStage).where(CrmLeadStage.id.in_(stage_ids))).all()
    } if stage_ids else {}

    changed = False
    for lead in leads:
        key = keys[lead.id]
        if key in existing:
            continue
        due = lead.next_activity_at
        assert due is not None
        overdue = now > due
        label = _activity_label(lead.next_activity_type)
        if overdue:
            when = _clock(due) if due.date() == now.date() else f"{_short_date(due)}, {_clock(due)}"
            parts = [f"{label} was due {_elapsed(now - due)} ago ({when})"]
        else:
            parts = [f"{label} · {_clock(due)} {_relative_day(due, now)}"]
        stage_name = stages.get(lead.stage_id or "")
        if stage_name:
            parts.append(f"Stage: {stage_name}")
        note = (lead.next_activity_note or "").strip()
        if note:
            parts.append(f"Note: {_message_part(note)}")
        title = f"Follow-up {'overdue' if overdue else 'due'}: {lead.name} ({lead.lead_code})"
        db.add(
            Notification(
                user_id=user.id,
                title=title[:150],
                message=" · ".join(parts)[:500],
                notification_type=REMINDER_TYPE,
                entity_type=LEAD_ENTITY,
                entity_id=lead.id,
                dedupe_key=key,
            )
        )
        existing.add(key)
        changed = True
    return changed


def _summary_kind(db: Session, user: User, resolver: _OwnerResolver) -> str | None:
    if user.status != "active":
        return None
    flags = resolver.permissions_for(user)
    if not (flags.get("view") or flags.get("view_all")):
        return None
    if flags.get("view_all"):
        return "all"
    from app.api.v1.crm.common import lead_team_ids

    if lead_team_ids(db, user):
        return "team"
    return None


def _create_daily_summary(
    db: Session,
    user: User,
    now: datetime,
    resolver: _OwnerResolver,
) -> bool:
    if now.time() < time(SUMMARY_HOUR, 0):
        return False
    kind = _summary_kind(db, user, resolver)
    if kind is None:
        return False
    key = _summary_key(user.id, now.date())
    if db.scalar(select(Notification.id).where(Notification.dedupe_key == key)) is not None:
        return False

    tomorrow = datetime.combine(now.date() + timedelta(days=1), time.min)
    from app.api.v1.crm.common import lead_scope

    stmt = lead_scope(select(CrmLead), db, user).where(
        CrmLead.status == "active",
        CrmLead.is_deleted.is_(False),
        CrmLead.next_activity_at.is_not(None),
        CrmLead.next_activity_at < tomorrow,
        or_(CrmLead.next_activity_type.is_(None), CrmLead.next_activity_type != "stop"),
    )
    due_today = 0
    overdue = 0
    unassigned = 0
    overdue_by_owner: dict[str, int] = {}
    for lead in db.scalars(stmt).all():
        due = lead.next_activity_at
        if due is None:
            continue
        is_overdue = due < now
        if is_overdue:
            overdue += 1
        else:
            due_today += 1
        owner = resolver.resolve(lead)
        if owner is None:
            unassigned += 1
        elif is_overdue:
            overdue_by_owner[owner] = overdue_by_owner.get(owner, 0) + 1

    if due_today + overdue == 0:
        return False
    parts = [f"{due_today} due today, {overdue} overdue, {unassigned} unassigned."]
    if overdue_by_owner:
        ranked = sorted(
            overdue_by_owner.items(),
            key=lambda item: (-item[1], resolver.name(item[0]).lower()),
        )
        shown = ranked[:SUMMARY_TOP_OVERDUE]
        text = ", ".join(f"{resolver.name(owner_id)} {count}" for owner_id, count in shown)
        if len(ranked) > len(shown):
            text += f", +{len(ranked) - len(shown)} more"
        parts.append(f"Overdue: {text}.")

    day_label = _short_date(now)
    title = (
        f"Follow-up summary — {day_label}"
        if kind == "all"
        else f"Team follow-up summary — {day_label}"
    )
    db.add(
        Notification(
            user_id=user.id,
            title=title,
            message=" ".join(parts)[:500],
            notification_type=SUMMARY_TYPE,
            entity_type=SUMMARY_ENTITY,
            entity_id="overdue" if overdue > 0 else "due_today",
            dedupe_key=key,
        )
    )
    return True


def generate_crm_notifications(db: Session, user: User) -> bool:
    """Create due/overdue reminders and the daily summary for ``user``.

    Safe to call on every notification poll: every notification has a unique
    dedupe key, so repeated calls never create duplicates.
    """
    try:
        now = local_now(db)
        resolver = _OwnerResolver(db)
        started_at, activation_changed = _reminder_started_at(db, now)
        changed = activation_changed
        changed = _cleanup_stale_for_user(db, user, resolver) or changed
        changed = _create_personal_reminders(db, user, now, started_at, resolver) or changed
        changed = _create_daily_summary(db, user, now, resolver) or changed
        if changed:
            db.commit()
        return changed
    except IntegrityError:
        # A parallel poll created the same dedupe key first; the next read shows it.
        db.rollback()
        return False


def clear_unread_followup_reminders(db: Session, lead_id: str) -> int:
    """Clear unread personal reminders when a lead's schedule or owner changes."""
    result = db.execute(
        delete(Notification)
        .where(
            Notification.notification_type == REMINDER_TYPE,
            Notification.entity_type == LEAD_ENTITY,
            Notification.entity_id == lead_id,
            Notification.is_read.is_(False),
        )
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)
