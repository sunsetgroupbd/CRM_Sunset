"""Performance-based auto-assignment for Facebook leads.

Score over the last 30 days, per eligible user:

* ``conversion``: leads assigned to the user in the window that are now converted or sold,
  divided by all leads assigned to the user in the window.
* ``follow_up``: follow-ups completed on time (within one day of the due time, using the
  activity's ``fulfilled_due_at``) divided by every follow-up that fell due in the window
  (completed late or on time, plus open leads whose next activity is already overdue).
* ``load``: ``1 - open_leads / highest_open_leads_among_eligible`` (fewer open leads is better).

``score = sum(weight * metric) / sum(weights)``. Ties go to the lower open load, then the name.
Everything is grouped SQL, so it does not load every lead into memory.
"""

from datetime import datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.v1.crm.common import employee_phone_for_user
from app.core.clock import company_tz, local_now
from app.core.database import now_utc
from app.core.permissions import get_permissions
from app.models import (
    CrmLead,
    CrmLeadActivity,
    CrmLeadAssignment,
    CrmSetting,
    Notification,
    Role,
    User,
)

DEFAULT_WEIGHTS = {"conversion": 0.5, "follow_up": 0.3, "load": 0.2}
WINDOW_DAYS = 30


def _setting(db: Session, key: str, default):
    row = db.scalar(select(CrmSetting).where(CrmSetting.key == key))
    return row.value if row is not None and row.value is not None else default


def performance_config(db: Session) -> dict:
    weights = _setting(db, "facebook_auto_assign_weights", DEFAULT_WEIGHTS)
    if not isinstance(weights, dict):
        weights = DEFAULT_WEIGHTS
    eligible = _setting(db, "facebook_eligible_user_ids", [])
    if not isinstance(eligible, list):
        eligible = []
    return {
        "enabled": bool(_setting(db, "facebook_auto_assign_enabled", False)),
        "weights": {
            "conversion": float(weights.get("conversion", DEFAULT_WEIGHTS["conversion"])),
            "follow_up": float(weights.get("follow_up", DEFAULT_WEIGHTS["follow_up"])),
            "load": float(weights.get("load", DEFAULT_WEIGHTS["load"])),
        },
        "eligible_user_ids": [str(item) for item in eligible],
        "window_days": WINDOW_DAYS,
    }


def eligible_users(db: Session, config: dict | None = None) -> list[User]:
    """Active users on the eligible list who can also edit CRM leads. An empty list means nobody."""
    config = config or performance_config(db)
    ids = config["eligible_user_ids"]
    if not ids:
        return []
    users = db.scalars(
        select(User)
        .options(selectinload(User.employee))
        .where(User.id.in_(ids), User.status == "active")
    ).all()
    result = []
    for user in users:
        flags = get_permissions(db, user.role_id).get("crm") or {}
        if flags.get("edit") and employee_phone_for_user(user):
            result.append(user)
    return result


def _utc_offset(db: Session) -> timedelta:
    return datetime.now(company_tz(db)).utcoffset() or timedelta(0)


def performance_scores(db: Session) -> list[dict]:
    config = performance_config(db)
    users = eligible_users(db, config)
    if not users:
        return []
    user_ids = [user.id for user in users]
    since_utc = now_utc() - timedelta(days=WINDOW_DAYS)
    now_local = local_now(db)
    since_local = now_local - timedelta(days=WINDOW_DAYS)

    # Leads handed to each user in the window that the user still owns.
    assigned_stmt = (
        select(CrmLeadAssignment.to_user_id, func.count(func.distinct(CrmLeadAssignment.lead_id)))
        .join(CrmLead, CrmLead.id == CrmLeadAssignment.lead_id)
        .where(
            CrmLeadAssignment.to_user_id.in_(user_ids),
            CrmLeadAssignment.assignment_role == "sr",
            CrmLeadAssignment.created_at >= since_utc,
            CrmLead.assigned_sr_id == CrmLeadAssignment.to_user_id,
            CrmLead.is_deleted.is_(False),
        )
        .group_by(CrmLeadAssignment.to_user_id)
    )
    assigned = dict(db.execute(assigned_stmt).all())
    converted = dict(
        db.execute(
            assigned_stmt.where(or_(CrmLead.status == "converted", CrmLead.sold_at.is_not(None)))
        ).all()
    )

    # Follow-ups: completed items in the window, on time or late.
    offset = _utc_offset(db)
    done_rows = db.execute(
        select(CrmLeadActivity.created_by, CrmLeadActivity.created_at, CrmLeadActivity.fulfilled_due_at).where(
            CrmLeadActivity.created_by.in_(user_ids),
            CrmLeadActivity.fulfilled_due_at.is_not(None),
            CrmLeadActivity.fulfilled_due_at >= since_local,
            CrmLeadActivity.fulfilled_due_at <= now_local,
        )
    ).all()
    on_time: dict[str, int] = {}
    completed: dict[str, int] = {}
    for created_by, created_at, due_at in done_rows:
        completed[created_by] = completed.get(created_by, 0) + 1
        if created_at + offset <= due_at + timedelta(days=1):
            on_time[created_by] = on_time.get(created_by, 0) + 1
    overdue_open = dict(
        db.execute(
            select(CrmLead.assigned_sr_id, func.count(CrmLead.id)).where(
                CrmLead.assigned_sr_id.in_(user_ids),
                CrmLead.status == "active",
                CrmLead.is_deleted.is_(False),
                CrmLead.next_activity_at.is_not(None),
                CrmLead.next_activity_at >= since_local,
                CrmLead.next_activity_at < now_local,
            ).group_by(CrmLead.assigned_sr_id)
        ).all()
    )
    open_load = dict(
        db.execute(
            select(CrmLead.assigned_sr_id, func.count(CrmLead.id))
            .where(
                CrmLead.assigned_sr_id.in_(user_ids),
                CrmLead.status == "active",
                CrmLead.is_deleted.is_(False),
            )
            .group_by(CrmLead.assigned_sr_id)
        ).all()
    )
    max_load = max([open_load.get(uid, 0) for uid in user_ids] + [1])
    weights = config["weights"]
    weight_sum = sum(weights.values()) or 1.0
    scores = []
    for user in users:
        total = assigned.get(user.id, 0)
        conv_rate = (converted.get(user.id, 0) / total) if total else 0.0
        due = completed.get(user.id, 0) + overdue_open.get(user.id, 0)
        completion = (on_time.get(user.id, 0) / due) if due else 0.0
        load = open_load.get(user.id, 0)
        load_score = 1 - (load / max_load)
        score = (
            weights["conversion"] * conv_rate
            + weights["follow_up"] * completion
            + weights["load"] * load_score
        ) / weight_sum
        scores.append(
            {
                "user_id": user.id,
                "name": user.name,
                "score": round(score, 4),
                "conversion_rate": round(conv_rate, 4),
                "follow_up_completion": round(completion, 4),
                "load_score": round(load_score, 4),
                "open_leads": load,
                "leads_assigned_30d": total,
                "follow_ups_due_30d": due,
                "reason": (
                    f"score {score:.2f} = conversion {conv_rate:.0%} (weight {weights['conversion']:g}), "
                    f"follow-up completion {completion:.0%} (weight {weights['follow_up']:g}), "
                    f"open leads {load} so load score {load_score:.0%} (weight {weights['load']:g})"
                ),
            }
        )
    scores.sort(key=lambda item: (-item["score"], item["open_leads"], item["name"].lower()))
    return scores


def pick_performance_user(db: Session) -> dict | None:
    scores = performance_scores(db)
    return scores[0] if scores else None


def workload_auto_assign(db: Session) -> bool:
    """When on, Facebook auto-assign picks the person with the fewest upcoming follow-ups."""
    return bool(_setting(db, "workload_auto_assign_enabled", False))


def crm_admin_users(db: Session) -> list[User]:
    return list(
        db.scalars(
            select(User).join(Role, Role.id == User.role_id).where(Role.slug == "crm_admin", User.status == "active")
        ).all()
    )


def notify_crm_admins(
    db: Session, title: str, message: str, entity_type: str | None = None, entity_id: str | None = None
) -> int:
    admins = crm_admin_users(db)
    for admin in admins:
        db.add(
            Notification(
                user_id=admin.id,
                title=title,
                message=message[:500],
                notification_type="crm",
                entity_type=entity_type,
                entity_id=entity_id,
            )
        )
    return len(admins)
