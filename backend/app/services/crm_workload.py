"""Employee workload, lead-pattern analysis and guarded rebalancing.

Visibility follows the rest of the CRM: a user sees their own workload, an active
team leader sees the team's, and ``view_all`` sees everyone. Rebalancing is
deliberately conservative. Only stale or untouched leads move, never a lead with
an imminent follow-up, a scheduled visit, a pending negotiation, or a recent
assignment. Every move writes assignment history, one audit row and a short
notification to the people involved.

All counting and grouping happens in SQL; only the small aggregated result sets
are handled in Python.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import and_, case, exists, func, not_, or_, select
from sqlalchemy.orm import Session, selectinload

from app.api.v1.crm.common import (
    GROUP,
    employee_phone_for_user,
    lead_team_ids,
    record_assignment,
    scoped_lead_ids,
    team_for_lead,
    team_member_ids,
)
from app.core.audit import record_audit
from app.core.clock import company_tz, local_now, local_today
from app.core.database import now_utc
from app.core.errors import AppError, permission_denied
from app.core.permissions import can_view_all, get_permissions
from app.models import (
    CrmArea,
    CrmDealNegotiation,
    CrmLead,
    CrmLeadActivity,
    CrmLeadAssignment,
    CrmLeadCategory,
    CrmLeadSource,
    CrmSetting,
    CrmTeam,
    CrmTeamMember,
    CrmVisit,
    CrmVisitStatus,
    Notification,
    Role,
    User,
)

DEFAULT_THRESHOLDS = {"amber": 15, "red": 25}
DEFAULT_UPCOMING_DAYS = 7
DEFAULT_REBALANCE_RULES = {
    "upcoming_guard_hours": 48,
    "min_age_days": 7,
    "recent_move_days": 14,
}
CONVERSION_WINDOW_DAYS = 90
FOLLOW_UP_WINDOW_DAYS = 30
MIN_CONVERSION_SAMPLE = 20
MAX_PLAN_LEADS = 5000
MAX_PREVIEW_MOVES = 200


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def _setting(db: Session, key: str, default: Any) -> Any:
    row = db.scalar(select(CrmSetting).where(CrmSetting.key == key))
    value = row.value if row is not None else None
    return value if value is not None else default


def _as_int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def workload_config(db: Session) -> dict:
    raw_thresholds = _setting(db, "workload_thresholds", DEFAULT_THRESHOLDS)
    if not isinstance(raw_thresholds, dict):
        raw_thresholds = DEFAULT_THRESHOLDS
    amber = max(1, _as_int(raw_thresholds.get("amber"), DEFAULT_THRESHOLDS["amber"]))
    red = max(amber + 1, _as_int(raw_thresholds.get("red"), DEFAULT_THRESHOLDS["red"]))

    days = _as_int(_setting(db, "workload_upcoming_days", DEFAULT_UPCOMING_DAYS), DEFAULT_UPCOMING_DAYS)
    days = min(max(days, 1), 90)

    raw_rules = _setting(db, "workload_rebalance_rules", DEFAULT_REBALANCE_RULES)
    if not isinstance(raw_rules, dict):
        raw_rules = DEFAULT_REBALANCE_RULES
    rules = {
        "upcoming_guard_hours": min(
            max(_as_int(raw_rules.get("upcoming_guard_hours"), 48), 0), 720
        ),
        "min_age_days": min(max(_as_int(raw_rules.get("min_age_days"), 7), 0), 365),
        "recent_move_days": min(max(_as_int(raw_rules.get("recent_move_days"), 14), 0), 365),
    }
    return {
        "thresholds": {"amber": amber, "red": red},
        "upcoming_days": days,
        "rebalance": rules,
        "auto_assign": bool(_setting(db, "workload_auto_assign_enabled", False)),
    }


# --------------------------------------------------------------------------- #
# People in scope
# --------------------------------------------------------------------------- #
def _crm_flags(db: Session, role_id: str, cache: dict[str, dict]) -> dict:
    if role_id not in cache:
        cache[role_id] = get_permissions(db, role_id).get(GROUP) or {}
    return cache[role_id]


def visible_users(db: Session, actor: User) -> list[User]:
    """Active CRM users the actor may look at, honouring own / team / all scope."""
    stmt = select(User).options(selectinload(User.employee)).where(User.status == "active")
    if not can_view_all(db, actor, GROUP):
        team_ids = lead_team_ids(db, actor)
        if team_ids:
            ids = set(team_member_ids(db, team_ids)) | {actor.id}
            stmt = stmt.where(User.id.in_(ids))
        else:
            stmt = stmt.where(User.id == actor.id)
    users = list(db.scalars(stmt.order_by(User.name)).all())
    cache: dict[str, dict] = {}
    return [
        user
        for user in users
        if _crm_flags(db, user.role_id, cache).get("view")
        or _crm_flags(db, user.role_id, cache).get("view_all")
    ]


def _team_names(db: Session, user_ids: list[str]) -> dict[str, str]:
    if not user_ids:
        return {}
    rows = db.execute(
        select(CrmTeamMember.user_id, CrmTeam.name)
        .join(CrmTeam, CrmTeam.id == CrmTeamMember.team_id)
        .where(CrmTeamMember.user_id.in_(user_ids), CrmTeam.is_active.is_(True))
    ).all()
    return {user_id: name for user_id, name in rows}


def _can_edit_crm(db: Session, user: User) -> bool:
    flags = get_permissions(db, user.role_id).get(GROUP) or {}
    return bool(flags.get("edit"))


def can_rebalance(db: Session, actor: User) -> bool:
    """CRM Admins (view all) and active team leaders, if they may edit leads."""
    if not _can_edit_crm(db, actor):
        return False
    return can_view_all(db, actor, GROUP) or bool(lead_team_ids(db, actor))


def _ensure_rebalance_allowed(db: Session, actor: User) -> None:
    if not can_rebalance(db, actor):
        raise permission_denied()


# --------------------------------------------------------------------------- #
# Workload counts
# --------------------------------------------------------------------------- #
def _pairs(user_ids: list[str]):
    """One row per (lead, user) for SR and CR assignment, so a lead counts once."""
    sr = select(CrmLead.id.label("lead_id"), CrmLead.assigned_sr_id.label("user_id")).where(
        CrmLead.assigned_sr_id.in_(user_ids)
    )
    cr = select(CrmLead.id.label("lead_id"), CrmLead.assigned_cr_id.label("user_id")).where(
        CrmLead.assigned_cr_id.in_(user_ids)
    )
    return sr.union_all(cr).subquery()


def _empty_counts() -> dict:
    return {"open_leads": 0, "upcoming": 0, "overdue": 0, "due_today": 0, "untouched": 0}


def _lead_counts(db: Session, user_ids: list[str], now: datetime, days: int) -> dict[str, dict]:
    if not user_ids:
        return {}
    pairs = _pairs(user_ids)
    end = now + timedelta(days=days)
    day_start = datetime.combine(now.date(), time.min)
    day_end = day_start + timedelta(days=1)
    rows = db.execute(
        select(
            pairs.c.user_id,
            func.count(func.distinct(pairs.c.lead_id)),
            func.count(
                func.distinct(
                    case(
                        (
                            and_(CrmLead.next_activity_at >= now, CrmLead.next_activity_at < end),
                            pairs.c.lead_id,
                        )
                    )
                )
            ),
            func.count(
                func.distinct(
                    case((CrmLead.next_activity_at < now, pairs.c.lead_id))
                )
            ),
            func.count(
                func.distinct(
                    case(
                        (
                            and_(
                                CrmLead.next_activity_at >= day_start,
                                CrmLead.next_activity_at < day_end,
                            ),
                            pairs.c.lead_id,
                        )
                    )
                )
            ),
            func.count(
                func.distinct(
                    case((CrmLead.last_activity_at.is_(None), pairs.c.lead_id))
                )
            ),
        )
        .select_from(pairs)
        .join(CrmLead, CrmLead.id == pairs.c.lead_id)
        .where(CrmLead.status == "active", CrmLead.is_deleted.is_(False))
        .group_by(pairs.c.user_id)
    ).all()
    result: dict[str, dict] = {}
    for user_id, open_leads, upcoming, overdue, due_today, untouched in rows:
        result[user_id] = {
            "open_leads": int(open_leads or 0),
            "upcoming": int(upcoming or 0),
            "overdue": int(overdue or 0),
            "due_today": int(due_today or 0),
            "untouched": int(untouched or 0),
        }
    return result


def _visit_counts(db: Session, user_ids: list[str], today: date, days: int) -> dict[str, int]:
    if not user_ids:
        return {}
    status_name = func.coalesce(CrmVisitStatus.name, "Scheduled")
    rows = db.execute(
        select(CrmVisit.assigned_user_id, func.count(CrmVisit.id))
        .select_from(CrmVisit)
        .outerjoin(CrmVisitStatus, CrmVisitStatus.id == CrmVisit.visit_status_id)
        .join(CrmLead, CrmLead.id == CrmVisit.lead_id)
        .where(
            CrmVisit.assigned_user_id.in_(user_ids),
            CrmVisit.visit_date >= today,
            CrmVisit.visit_date <= today + timedelta(days=days),
            status_name.notin_(["Cancelled", "Completed", "Missed"]),
            CrmLead.is_deleted.is_(False),
            CrmLead.status != "junk",
        )
        .group_by(CrmVisit.assigned_user_id)
    ).all()
    return {user_id: int(count or 0) for user_id, count in rows}


def _won_clause():
    return or_(CrmLead.status == "converted", CrmLead.sold_at.is_not(None))


def _conversion(db: Session, user_ids: list[str], today: date) -> dict[str, dict]:
    """Conversion over the last 90 days, compared with the expected rate for the lead mix."""
    if not user_ids:
        return {}
    since = today - timedelta(days=CONVERSION_WINDOW_DAYS)
    won = _won_clause()

    source_rows = db.execute(
        select(
            CrmLead.lead_source_id,
            func.count(CrmLead.id),
            func.sum(case((won, 1), else_=0)),
        )
        .where(
            CrmLead.lead_date >= since,
            CrmLead.is_deleted.is_(False),
            CrmLead.status != "junk",
        )
        .group_by(CrmLead.lead_source_id)
    ).all()
    overall_total = sum(int(total or 0) for _, total, _ in source_rows) or 0
    overall_won = sum(int(won_count or 0) for _, _, won_count in source_rows)
    overall_rate = (overall_won / overall_total) if overall_total else 0.0
    source_rate: dict[str | None, float] = {}
    for source_id, total, won_count in source_rows:
        total = int(total or 0)
        source_rate[source_id] = (
            int(won_count or 0) / total if total >= 10 else overall_rate
        )

    pairs = _pairs(user_ids)
    rows = db.execute(
        select(
            pairs.c.user_id,
            CrmLead.lead_source_id,
            func.count(CrmLead.id),
            func.sum(case((won, 1), else_=0)),
        )
        .select_from(pairs)
        .join(CrmLead, CrmLead.id == pairs.c.lead_id)
        .where(
            CrmLead.lead_date >= since,
            CrmLead.is_deleted.is_(False),
            CrmLead.status != "junk",
        )
        .group_by(pairs.c.user_id, CrmLead.lead_source_id)
    ).all()

    stats: dict[str, dict] = {}
    for user_id, source_id, total, won_count in rows:
        slot = stats.setdefault(user_id, {"total": 0, "won": 0, "expected": 0.0})
        total = int(total or 0)
        slot["total"] += total
        slot["won"] += int(won_count or 0)
        slot["expected"] += total * source_rate.get(source_id, overall_rate)
    for slot in stats.values():
        slot["expected_rate"] = (
            slot["expected"] / slot["total"] if slot["total"] else None
        )
    return stats


def _utc_offset(db: Session) -> timedelta:
    return datetime.now(company_tz(db)).utcoffset() or timedelta(0)


def _follow_up_stats(db: Session, user_ids: list[str], overdue: dict[str, int]) -> dict[str, dict]:
    if not user_ids:
        return {}
    now_local = local_now(db)
    since = now_local - timedelta(days=FOLLOW_UP_WINDOW_DAYS)
    rows = db.execute(
        select(
            CrmLeadActivity.created_by,
            CrmLeadActivity.created_at,
            CrmLeadActivity.fulfilled_due_at,
        ).where(
            CrmLeadActivity.created_by.in_(user_ids),
            CrmLeadActivity.fulfilled_due_at.is_not(None),
            CrmLeadActivity.fulfilled_due_at >= since,
            CrmLeadActivity.fulfilled_due_at <= now_local,
        )
    ).all()
    offset = _utc_offset(db)
    completed: dict[str, int] = {}
    on_time: dict[str, int] = {}
    for user_id, created_at, due_at in rows:
        completed[user_id] = completed.get(user_id, 0) + 1
        if created_at + offset <= due_at + timedelta(days=1):
            on_time[user_id] = on_time.get(user_id, 0) + 1
    stats: dict[str, dict] = {}
    for user_id in user_ids:
        due = completed.get(user_id, 0) + overdue.get(user_id, 0)
        stats[user_id] = {
            "completed": completed.get(user_id, 0),
            "due": due,
            "on_time": on_time.get(user_id, 0),
            "rate": (on_time.get(user_id, 0) / due) if due else None,
        }
    return stats


def _band(load: int, thresholds: dict) -> str:
    if load >= thresholds["red"]:
        return "red"
    if load >= thresholds["amber"]:
        return "amber"
    return "green"


def build_workload(db: Session, actor: User, days: int | None = None) -> dict:
    config = workload_config(db)
    days = min(max(int(days or config["upcoming_days"]), 1), 90)
    thresholds = config["thresholds"]
    users = visible_users(db, actor)
    user_ids = [user.id for user in users]
    now = local_now(db)
    today = now.date()

    counts = _lead_counts(db, user_ids, now, days)
    visits = _visit_counts(db, user_ids, today, days)
    conversion = _conversion(db, user_ids, today)
    overdue = {user_id: slot["overdue"] for user_id, slot in counts.items()}
    follow_up = _follow_up_stats(db, user_ids, overdue)
    teams = _team_names(db, user_ids)
    max_load = max(
        (slot["upcoming"] + slot["overdue"] for slot in counts.values()), default=0
    ) or 1

    rows = []
    for user in users:
        count = counts.get(user.id, _empty_counts())
        load = count["upcoming"] + count["overdue"]
        conv = conversion.get(user.id, {"total": 0, "won": 0, "expected_rate": None})
        sample = conv["total"] >= MIN_CONVERSION_SAMPLE
        actual = (conv["won"] / conv["total"]) if sample and conv["total"] else None
        expected = conv.get("expected_rate") if sample else None
        follow = follow_up.get(user.id, {"due": 0, "on_time": 0, "rate": None})
        rows.append(
            {
                "user_id": user.id,
                "name": user.name,
                "team_id": None,
                "team_name": teams.get(user.id),
                "open_leads": count["open_leads"],
                "upcoming": count["upcoming"],
                "overdue": count["overdue"],
                "due_today": count["due_today"],
                "untouched": count["untouched"],
                "visits_upcoming": visits.get(user.id, 0),
                "load": load,
                "load_score": round(1 - (load / max_load), 4),
                "band": _band(load, thresholds),
                "leads_90d": conv["total"],
                "won_90d": conv["won"],
                "conversion_rate": round(actual, 4) if actual is not None else None,
                "expected_rate": round(expected, 4) if expected is not None else None,
                "vs_expected": (
                    round((actual - expected) * 100, 1)
                    if actual is not None and expected is not None
                    else None
                ),
                "follow_ups_due_30d": follow["due"],
                "follow_up_on_time": follow["on_time"],
                "on_time_rate": round(follow["rate"], 4) if follow["rate"] is not None else None,
            }
        )

    order = {"red": 0, "amber": 1, "green": 2}
    rows.sort(key=lambda row: (order[row["band"]], -row["load"], row["name"].lower()))
    team_rows = db.execute(
        select(CrmTeamMember.user_id, CrmTeamMember.team_id).where(
            CrmTeamMember.user_id.in_(user_ids)
        )
    ).all()
    team_by_user = {user_id: team_id for user_id, team_id in team_rows}
    for row in rows:
        row["team_id"] = team_by_user.get(row["user_id"])

    summary = {
        "people": len(rows),
        "red": sum(1 for row in rows if row["band"] == "red"),
        "amber": sum(1 for row in rows if row["band"] == "amber"),
        "green": sum(1 for row in rows if row["band"] == "green"),
        "upcoming": sum(row["upcoming"] for row in rows),
        "overdue": sum(row["overdue"] for row in rows),
        "untouched": sum(row["untouched"] for row in rows),
    }
    return {
        "generated_at": now.isoformat(),
        "upcoming_days": days,
        "thresholds": thresholds,
        "scope": _scope_payload(db, actor),
        "can_rebalance": can_rebalance(db, actor),
        "summary": summary,
        "users": rows,
    }


def _scope_payload(db: Session, actor: User) -> dict:
    if can_view_all(db, actor, GROUP):
        return {"code": "all", "label": "All leads"}
    if lead_team_ids(db, actor):
        return {"code": "team", "label": "Your team's leads and your own"}
    return {"code": "own", "label": "Your own workload"}


# --------------------------------------------------------------------------- #
# Lead patterns
# --------------------------------------------------------------------------- #
def _local_date(value: datetime | None, tz) -> date | None:
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc).astimezone(tz).date()


def _pattern_groups(db: Session, base: list, model: Any, column: Any, tz) -> list[dict]:
    won = _won_clause()
    rows = db.execute(
        select(
            model.id,
            model.name,
            func.count(CrmLead.id),
            func.sum(case((won, 1), else_=0)),
        )
        .select_from(CrmLead)
        .outerjoin(model, model.id == column)
        .where(*base)
        .group_by(model.id, model.name)
    ).all()
    won_rows = db.execute(
        select(
            column,
            CrmLead.lead_date,
            CrmLead.converted_at,
            CrmLead.sold_at,
            CrmLead.sold_date,
        ).where(*base, won)
    ).all()
    days_by_group: dict[Any, list[int]] = {}
    for group_id, lead_date, converted_at, sold_at, sold_date in won_rows:
        end = sold_date or _local_date(converted_at, tz) or _local_date(sold_at, tz)
        if end is not None and lead_date is not None:
            days_by_group.setdefault(group_id, []).append((end - lead_date).days)

    result = []
    for group_id, name, total, won_count in rows:
        total = int(total or 0)
        won_count = int(won_count or 0)
        samples = days_by_group.get(group_id, [])
        result.append(
            {
                "name": name or "Not set",
                "total": total,
                "won": won_count,
                "conversion_rate": round(won_count / total, 4) if total else None,
                "avg_days_to_convert": (
                    round(sum(samples) / len(samples), 1) if samples else None
                ),
            }
        )
    result.sort(key=lambda item: (-item["total"], item["name"].lower()))
    return result[:15]


def build_patterns(
    db: Session,
    actor: User,
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict:
    today = local_today(db)
    date_to = date_to or today
    date_from = date_from or (date_to - timedelta(days=90))
    if date_from > date_to:
        date_from, date_to = date_to, date_from
    tz = company_tz(db)

    base = [
        CrmLead.id.in_(scoped_lead_ids(db, actor)),
        CrmLead.is_deleted.is_(False),
        CrmLead.status != "junk",
        CrmLead.lead_date >= date_from,
        CrmLead.lead_date <= date_to,
    ]
    won = _won_clause()

    totals_row = db.execute(
        select(
            func.count(CrmLead.id),
            func.sum(case((won, 1), else_=0)),
        ).where(*base)
    ).one()
    total = int(totals_row[0] or 0)
    won_total = int(totals_row[1] or 0)

    touches = (
        select(CrmLeadActivity.lead_id, func.count(CrmLeadActivity.id).label("n"))
        .group_by(CrmLeadActivity.lead_id)
        .subquery()
    )
    bucket = case((won, 1), else_=0)
    touch_rows = db.execute(
        select(bucket, func.avg(func.coalesce(touches.c.n, 0)))
        .select_from(CrmLead)
        .outerjoin(touches, touches.c.lead_id == CrmLead.id)
        .where(*base)
        .group_by(bucket)
    ).all()
    touch_map = {int(key): round(float(value), 1) for key, value in touch_rows}

    active = [
        CrmLead.id.in_(scoped_lead_ids(db, actor)),
        CrmLead.is_deleted.is_(False),
        CrmLead.status == "active",
        CrmLead.lead_date <= today,
    ]
    aging_row = db.execute(
        select(
            func.sum(case((CrmLead.lead_date >= today - timedelta(days=3), 1), else_=0)),
            func.sum(
                case(
                    (
                        and_(
                            CrmLead.lead_date < today - timedelta(days=3),
                            CrmLead.lead_date >= today - timedelta(days=7),
                        ),
                        1,
                    ),
                    else_=0,
                )
            ),
            func.sum(
                case(
                    (
                        and_(
                            CrmLead.lead_date < today - timedelta(days=7),
                            CrmLead.lead_date >= today - timedelta(days=14),
                        ),
                        1,
                    ),
                    else_=0,
                )
            ),
            func.sum(
                case((CrmLead.lead_date < today - timedelta(days=14), 1), else_=0)
            ),
            func.sum(case((CrmLead.last_activity_at.is_(None), 1), else_=0)),
        ).where(*active)
    ).one()

    return {
        "range": {"from": date_from.isoformat(), "to": date_to.isoformat()},
        "scope": _scope_payload(db, actor),
        "totals": {
            "leads": total,
            "won": won_total,
            "conversion_rate": round(won_total / total, 4) if total else None,
        },
        "by_source": _pattern_groups(db, base, CrmLeadSource, CrmLead.lead_source_id, tz),
        "by_category": _pattern_groups(
            db, base, CrmLeadCategory, CrmLead.lead_category_id, tz
        ),
        "by_area": _pattern_groups(db, base, CrmArea, CrmLead.area_id, tz),
        "aging": [
            {"label": "0-3 days", "count": int(aging_row[0] or 0)},
            {"label": "4-7 days", "count": int(aging_row[1] or 0)},
            {"label": "8-14 days", "count": int(aging_row[2] or 0)},
            {"label": "15+ days", "count": int(aging_row[3] or 0)},
        ],
        "untouched": int(aging_row[4] or 0),
        "touches": {
            "won": touch_map.get(1),
            "open": touch_map.get(0),
        },
    }


# --------------------------------------------------------------------------- #
# Rebalancing
# --------------------------------------------------------------------------- #
def _candidates(
    db: Session,
    source_id: str,
    role: str,
    rules: dict,
    now: datetime,
    today: date,
    days: int,
    include_upcoming: bool,
) -> list[CrmLead]:
    field = CrmLead.assigned_sr_id if role == "sr" else CrmLead.assigned_cr_id
    recent_cutoff = now_utc() - timedelta(days=rules["recent_move_days"])
    guard = now + timedelta(hours=rules["upcoming_guard_hours"])
    pending_negotiation = exists(
        select(1).where(
            CrmDealNegotiation.lead_id == CrmLead.id,
            CrmDealNegotiation.status == "pending",
        )
    )
    recent_move = exists(
        select(1).where(
            CrmLeadAssignment.lead_id == CrmLead.id,
            CrmLeadAssignment.created_at >= recent_cutoff,
        )
    )
    visit_soon = exists(
        select(1).where(
            CrmVisit.lead_id == CrmLead.id,
            CrmVisit.visit_date >= today,
            CrmVisit.visit_date <= today + timedelta(days=days),
        )
    )
    stmt = select(CrmLead).where(
        field == source_id,
        CrmLead.status == "active",
        CrmLead.is_deleted.is_(False),
        CrmLead.lead_date <= today - timedelta(days=rules["min_age_days"]),
        not_(pending_negotiation),
        not_(recent_move),
        not_(visit_soon),
    )
    if not include_upcoming:
        stmt = stmt.where(
            or_(
                CrmLead.next_activity_at.is_(None),
                CrmLead.next_activity_at >= guard,
            )
        )
    return list(
        db.scalars(
            stmt.order_by(
                case((CrmLead.last_activity_at.is_(None), 0), else_=1),
                CrmLead.lead_date,
                CrmLead.id,
            ).limit(MAX_PLAN_LEADS)
        ).all()
    )


def _plan_rebalance(db: Session, actor: User, payload) -> dict:
    _ensure_rebalance_allowed(db, actor)
    config = workload_config(db)
    rules = config["rebalance"]
    thresholds = config["thresholds"]
    days = config["upcoming_days"]
    now = local_now(db)
    today = now.date()

    users = visible_users(db, actor)
    by_id = {user.id: user for user in users}
    if payload.user_ids:
        source_ids = list(dict.fromkeys(payload.user_ids))
        missing = [user_id for user_id in source_ids if user_id not in by_id]
        if missing:
            raise permission_denied()
    else:
        workload = build_workload(db, actor, days)
        source_ids = [
            row["user_id"] for row in workload["users"] if row["band"] == "red"
        ]
    if not source_ids:
        return {"moves": [], "candidates": 0, "by_source": {}, "by_target": {}, "message": "Nobody is over the red workload limit."}

    recipients = [
        user
        for user in users
        if user.id not in source_ids
        and _can_edit_crm(db, user)
        and employee_phone_for_user(user)
        and (not payload.team_id or _team_of(db, user.id) == payload.team_id)
    ]
    if not recipients:
        return {"moves": [], "candidates": 0, "by_source": {}, "by_target": {}, "message": "No other CRM user is available to take these leads."}

    current = _lead_counts(db, [user.id for user in users], now, days)
    capacity = {}
    for user in recipients:
        load = current.get(user.id, _empty_counts())["upcoming"] + current.get(
            user.id, _empty_counts()
        )["overdue"]
        room = max(0, thresholds["red"] - load)
        if payload.max_per_user is not None:
            room = min(room, payload.max_per_user)
        capacity[user.id] = room
    recipients.sort(key=lambda user: (current.get(user.id, _empty_counts())["upcoming"] + current.get(user.id, _empty_counts())["overdue"], user.name.lower()))

    candidates: list[tuple[str, CrmLead]] = []
    for source_id in source_ids:
        for lead in _candidates(
            db, source_id, payload.role, rules, now, today, days, payload.include_upcoming
        ):
            candidates.append((source_id, lead))
            if len(candidates) >= MAX_PLAN_LEADS:
                break

    used: dict[str, int] = {user.id: 0 for user in recipients}
    projected = {
        user.id: current.get(user.id, _empty_counts())["upcoming"]
        + current.get(user.id, _empty_counts())["overdue"]
        for user in recipients
    }
    moves: list[dict] = []
    for source_id, lead in candidates:
        target = min(
            (
                user
                for user in recipients
                if used[user.id] < capacity[user.id]
            ),
            key=lambda user: (projected[user.id], user.name.lower()),
            default=None,
        )
        if target is None:
            break
        used[target.id] += 1
        projected[target.id] += 1
        moves.append(
            {
                "lead_id": lead.id,
                "lead_code": lead.lead_code,
                "name": lead.name,
                "from_user_id": source_id,
                "from_name": by_id[source_id].name,
                "to_user_id": target.id,
                "to_name": target.name,
                "next_activity_at": lead.next_activity_at.isoformat()
                if lead.next_activity_at
                else None,
                "last_activity_at": lead.last_activity_at.isoformat()
                if lead.last_activity_at
                else None,
                "reason": "Never contacted"
                if lead.last_activity_at is None
                else f"No follow-up in {rules['upcoming_guard_hours']} hours",
            }
        )

    by_source: dict[str, int] = {}
    by_target: dict[str, int] = {}
    for move in moves:
        by_source[move["from_user_id"]] = by_source.get(move["from_user_id"], 0) + 1
        by_target[move["to_user_id"]] = by_target.get(move["to_user_id"], 0) + 1
    return {
        "moves": moves,
        "candidates": len(candidates),
        "by_source": by_source,
        "by_target": by_target,
        "message": "",
    }


def _team_of(db: Session, user_id: str) -> str | None:
    return db.scalar(
        select(CrmTeamMember.team_id).where(CrmTeamMember.user_id == user_id).limit(1)
    )


def _people_counts(db: Session, counts: dict[str, int]) -> list[dict]:
    names = {
        user.id: user.name
        for user in db.scalars(select(User).where(User.id.in_(list(counts)))).all()
    }
    return [
        {"user_id": user_id, "name": names.get(user_id, "Unknown user"), "count": count}
        for user_id, count in sorted(counts.items(), key=lambda item: (-item[1], names.get(item[0], "")))
    ]


def rebalance_preview(db: Session, actor: User, payload) -> dict:
    plan = _plan_rebalance(db, actor, payload)
    moves = plan["moves"]
    message = plan["message"] or (
        f"{len(moves)} lead(s) can move from {len(plan['by_source'])} user(s) to "
        f"{len(plan['by_target'])} user(s). Nothing has been changed yet."
    )
    return {
        "dry_run": True,
        "candidates": plan["candidates"],
        "moved": len(moves),
        "moves": moves[:MAX_PREVIEW_MOVES],
        "truncated": len(moves) > MAX_PREVIEW_MOVES,
        "by_source": _people_counts(db, plan["by_source"]),
        "by_target": _people_counts(db, plan["by_target"]),
        "message": message,
    }


def _move_lead(
    db: Session, lead: CrmLead, role: str, target_id: str, actor_id: str, note: str
) -> None:
    field = "assigned_sr_id" if role == "sr" else "assigned_cr_id"
    previous = getattr(lead, field)
    setattr(lead, field, target_id)
    lead.team_id = team_for_lead(db, lead)
    lead.updated_by = actor_id
    record_assignment(db, lead, previous, target_id, "rebalance", actor_id, note, role)


def _notify(db: Session, user_id: str, message: str) -> None:
    db.add(
        Notification(
            user_id=user_id,
            title="Workload rebalance",
            message=message[:500],
            notification_type="crm",
        )
    )


def rebalance_apply(db: Session, actor: User, payload, request) -> dict:
    plan = _plan_rebalance(db, actor, payload)
    if not plan["moves"]:
        return {
            "applied": 0,
            "skipped": 0,
            "message": plan["message"] or "There are no leads to move.",
        }

    ids = [move["lead_id"] for move in plan["moves"]]
    leads = {
        lead.id: lead
        for lead in db.scalars(select(CrmLead).where(CrmLead.id.in_(ids))).all()
    }
    field = "assigned_sr_id" if payload.role == "sr" else "assigned_cr_id"
    applied: list[dict] = []
    for move in plan["moves"]:
        lead = leads.get(move["lead_id"])
        if lead is None or getattr(lead, field) != move["from_user_id"]:
            continue
        _move_lead(
            db,
            lead,
            payload.role,
            move["to_user_id"],
            actor.id,
            "Workload rebalance",
        )
        applied.append(move)

    if not applied:
        return {"applied": 0, "skipped": len(plan["moves"]), "message": "The leads changed while planning. Nothing was moved."}

    source_counts: dict[str, int] = {}
    target_counts: dict[str, int] = {}
    for move in applied:
        source_counts[move["from_user_id"]] = source_counts.get(move["from_user_id"], 0) + 1
        target_counts[move["to_user_id"]] = target_counts.get(move["to_user_id"], 0) + 1
    for user_id, count in source_counts.items():
        _notify(db, user_id, f"{count} lead(s) moved from your list to balance workload.")
    for user_id, count in target_counts.items():
        _notify(db, user_id, f"{count} lead(s) moved to you to balance workload.")

    record_audit(
        db,
        actor.id,
        "rebalance",
        "crm_lead",
        None,
        new_values={
            "applied": len(applied),
            "role": payload.role,
            "include_upcoming": payload.include_upcoming,
            "by_source": source_counts,
            "by_target": target_counts,
        },
        request=request,
    )
    db.commit()
    return {
        "applied": len(applied),
        "skipped": len(plan["moves"]) - len(applied),
        "message": f"{len(applied)} lead(s) moved to balance workload.",
    }


def pick_least_loaded_user(db: Session) -> dict | None:
    """The eligible sales user with the fewest upcoming follow-ups and overdue leads."""
    from app.services.crm_assignment import eligible_users, performance_config

    users = eligible_users(db, performance_config(db))
    if not users:
        return None
    now = local_now(db)
    end = now + timedelta(days=workload_config(db)["upcoming_days"])
    rows = db.execute(
        select(CrmLead.assigned_sr_id, func.count(CrmLead.id))
        .where(
            CrmLead.assigned_sr_id.in_([user.id for user in users]),
            CrmLead.status == "active",
            CrmLead.is_deleted.is_(False),
            CrmLead.next_activity_at.is_not(None),
            CrmLead.next_activity_at < end,
        )
        .group_by(CrmLead.assigned_sr_id)
    ).all()
    loads = {user_id: int(count or 0) for user_id, count in rows}
    pick = min(users, key=lambda user: (loads.get(user.id, 0), user.name.lower()))
    return {
        "user_id": pick.id,
        "name": pick.name,
        "upcoming": loads.get(pick.id, 0),
        "reason": f"fewest upcoming follow-ups in {workload_config(db)['upcoming_days']} days ({loads.get(pick.id, 0)})",
    }
