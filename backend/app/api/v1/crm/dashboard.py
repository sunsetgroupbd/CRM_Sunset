"""CRM dashboard. Every number is a scoped, DB-aggregated count in company local time."""

import calendar as month_calendar
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.v1.crm.common import scope_info, scoped_lead_ids, user_names
from app.api.v1.crm.visits import _effective_status_expr
from app.core.clock import local_now, utc_bounds_for_local_dates
from app.core.database import get_db
from app.models import (
    CrmLead,
    CrmLeadActivity,
    CrmLeadCategory,
    CrmLeadSource,
    CrmLeadStage,
    CrmVisit,
    CrmVisitStatus,
    User,
)
from app.services.crm_funnel import build_funnel

router = APIRouter()
GROUP = "crm"


def _int(value) -> int:
    return int(value or 0)


def _follow_type():
    return func.coalesce(CrmLead.next_activity_type, "follow_up")


def _lead_todo(db: Session, scoped, now: datetime, kinds: tuple[str, ...]) -> dict:
    """Today / missed / next counts for leads whose next activity is one of ``kinds``."""
    start = datetime.combine(now.date(), time.min)
    tomorrow = start + timedelta(days=1)
    row = db.execute(
        select(
            func.sum(case((and_(CrmLead.next_activity_at >= start, CrmLead.next_activity_at < tomorrow), 1), else_=0)),
            func.sum(case((CrmLead.next_activity_at < now, 1), else_=0)),
            func.sum(case((CrmLead.next_activity_at >= tomorrow, 1), else_=0)),
        ).where(
            *scoped,
            CrmLead.status == "active",
            CrmLead.next_activity_at.is_not(None),
            _follow_type().in_(kinds),
        )
    ).one()
    return {"today": _int(row[0]), "missed": _int(row[1]), "next": _int(row[2])}


def _visit_todo(db: Session, user: User, now: datetime) -> dict:
    today = now.date()
    effective = _effective_status_expr(today, now.strftime("%H:%M"))
    base_status = func.coalesce(CrmVisitStatus.name, "Scheduled")
    visible = scoped_lead_ids(db, user).where(CrmLead.status != "junk")
    row = db.execute(
        select(
            func.sum(case((and_(base_status == "Scheduled", CrmVisit.visit_date == today), 1), else_=0)),
            func.sum(case((effective == "Missed", 1), else_=0)),
            func.sum(case((and_(base_status == "Scheduled", CrmVisit.visit_date > today), 1), else_=0)),
        )
        .select_from(CrmVisit)
        .outerjoin(CrmVisitStatus, CrmVisitStatus.id == CrmVisit.visit_status_id)
        .where(CrmVisit.lead_id.in_(visible))
    ).one()
    return {"today": _int(row[0]), "missed": _int(row[1]), "next": _int(row[2])}


def _calendar(db: Session, user: User, first: date, last: date, now: datetime) -> list[dict]:
    """Per-day follow-up / call / visit counts between two local dates (inclusive)."""
    visible = scoped_lead_ids(db, user).where(CrmLead.status != "junk")
    days: dict[str, dict] = {}

    def entry(day) -> dict:
        key = str(day)[:10]
        return days.setdefault(key, {"date": key, "follow_up": 0, "call": 0, "visit": 0, "total": 0})

    start = datetime.combine(first, time.min)
    end = datetime.combine(last + timedelta(days=1), time.min)
    kind = _follow_type()
    for day, activity, count in db.execute(
        select(func.date(CrmLead.next_activity_at), kind, func.count(CrmLead.id))
        .where(
            CrmLead.id.in_(visible),
            CrmLead.status == "active",
            CrmLead.next_activity_at >= start,
            CrmLead.next_activity_at < end,
            kind != "visit",
        )
        .group_by(func.date(CrmLead.next_activity_at), kind)
    ).all():
        slot = entry(day)
        key = "call" if activity == "call" else "follow_up"
        slot[key] += _int(count)
        slot["total"] += _int(count)
    status_name = func.coalesce(CrmVisitStatus.name, "Scheduled")
    for day, count in db.execute(
        select(CrmVisit.visit_date, func.count(CrmVisit.id))
        .select_from(CrmVisit)
        .outerjoin(CrmVisitStatus, CrmVisitStatus.id == CrmVisit.visit_status_id)
        .where(
            CrmVisit.lead_id.in_(visible),
            CrmVisit.visit_date >= first,
            CrmVisit.visit_date <= last,
            status_name != "Cancelled",
        )
        .group_by(CrmVisit.visit_date)
    ).all():
        slot = entry(day)
        slot["visit"] += _int(count)
        slot["total"] += _int(count)
    return sorted(days.values(), key=lambda item: item["date"])


def _month_bounds(value: date) -> tuple[date, date]:
    last_day = month_calendar.monthrange(value.year, value.month)[1]
    return value.replace(day=1), value.replace(day=last_day)


@router.get("/dashboard/calendar")
def dashboard_calendar(
    month: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    now = local_now(db)
    anchor = date(int(month[:4]), int(month[5:7]), 1) if month else now.date()
    first, last = _month_bounds(anchor)
    return {"month": first.strftime("%Y-%m"), "days": _calendar(db, user, first, last, now)}


@router.get("/dashboard")
def crm_dashboard(
    date_from: date | None = None,
    date_to: date | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    now = local_now(db)
    today = now.date()
    date_to = date_to or today
    date_from = date_from or (date_to - timedelta(days=29))
    if date_from > date_to:
        date_from, date_to = date_to, date_from

    scope = scope_info(db, user)
    scoped = CrmLead.id.in_(scoped_lead_ids(db, user))
    cohort = [scoped, CrmLead.lead_date >= date_from, CrmLead.lead_date <= date_to]
    open_cohort = [*cohort, CrmLead.status != "junk"]

    stage_rows = db.execute(
        select(CrmLeadStage.id, CrmLeadStage.name, CrmLeadStage.probability, func.count(CrmLead.id))
        .select_from(CrmLeadStage)
        .outerjoin(
            CrmLead,
            and_(
                CrmLead.stage_id == CrmLeadStage.id,
                *open_cohort,
                or_(
                    func.lower(func.trim(CrmLeadStage.name)) != "new assignment",
                    CrmLead.assigned_sr_id.is_not(None),
                    CrmLead.assigned_cr_id.is_not(None),
                ),
            ),
        )
        .where(CrmLeadStage.is_active.is_(True))
        .group_by(CrmLeadStage.id, CrmLeadStage.name, CrmLeadStage.probability, CrmLeadStage.sort_order)
        .order_by(CrmLeadStage.sort_order, CrmLeadStage.name)
    ).all()
    stage_cards = [
        {"stage_id": stage_id, "name": name, "probability": probability, "count": _int(count)}
        for stage_id, name, probability, count in stage_rows
    ]
    no_stage = _int(db.scalar(select(func.count(CrmLead.id)).where(*open_cohort, CrmLead.stage_id.is_(None))))
    if no_stage:
        stage_cards.append({"stage_id": "none", "name": "No stage", "probability": 0, "count": no_stage})

    totals_row = db.execute(
        select(
            func.sum(case((CrmLead.status != "junk", 1), else_=0)),
            func.sum(case((CrmLead.status == "junk", 1), else_=0)),
            func.sum(case((and_(CrmLead.sold_at.is_not(None), CrmLead.status != "junk"), 1), else_=0)),
            func.sum(case((CrmLead.status == "converted", 1), else_=0)),
        ).where(*cohort)
    ).one()
    totals = {
        "total": _int(totals_row[0]),
        "junk": _int(totals_row[1]),
        "sold": _int(totals_row[2]),
        "converted": _int(totals_row[3]),
    }

    live = [scoped, CrmLead.status != "junk"]
    todos = {
        "follow_up": _lead_todo(db, live, now, ("follow_up", "task")),
        "call": _lead_todo(db, live, now, ("call",)),
        "visit": _visit_todo(db, user, now),
        "untouched": _int(
            db.scalar(
                select(func.count(CrmLead.id)).where(
                    *live, CrmLead.status == "active", CrmLead.last_activity_at.is_(None)
                )
            )
        ),
    }

    source_rows = db.execute(
        select(CrmLeadSource.name, func.count(CrmLead.id))
        .select_from(CrmLead)
        .outerjoin(CrmLeadSource, CrmLeadSource.id == CrmLead.lead_source_id)
        .where(*open_cohort)
        .group_by(CrmLeadSource.name)
        .order_by(func.count(CrmLead.id).desc())
    ).all()
    category_rows = db.execute(
        select(CrmLeadCategory.name, func.count(CrmLead.id))
        .select_from(CrmLead)
        .outerjoin(CrmLeadCategory, CrmLeadCategory.id == CrmLead.lead_category_id)
        .where(*open_cohort)
        .group_by(CrmLeadCategory.name)
        .order_by(func.count(CrmLead.id).desc())
    ).all()

    funnel = build_funnel(db, open_cohort)

    # Top performers: sales and conversions that happened in the range, then activity volume.
    start, end = utc_bounds_for_local_dates(db, date_from, date_to)
    performers: dict[str, dict] = {}

    def person(user_id: str | None) -> dict | None:
        if not user_id:
            return None
        return performers.setdefault(user_id, {"user_id": user_id, "leads": 0, "sold": 0, "converted": 0, "activities": 0})

    for user_id, count in db.execute(
        select(CrmLead.assigned_sr_id, func.count(CrmLead.id)).where(*open_cohort).group_by(CrmLead.assigned_sr_id)
    ).all():
        if (slot := person(user_id)) is not None:
            slot["leads"] = _int(count)
    for user_id, count in db.execute(
        select(CrmLead.assigned_sr_id, func.count(CrmLead.id))
        .where(scoped, CrmLead.status != "junk", CrmLead.sold_at.is_not(None), CrmLead.sold_date >= date_from, CrmLead.sold_date <= date_to)
        .group_by(CrmLead.assigned_sr_id)
    ).all():
        if (slot := person(user_id)) is not None:
            slot["sold"] = _int(count)
    for user_id, count in db.execute(
        select(CrmLead.assigned_sr_id, func.count(CrmLead.id))
        .where(scoped, CrmLead.status == "converted", CrmLead.converted_at >= start, CrmLead.converted_at < end)
        .group_by(CrmLead.assigned_sr_id)
    ).all():
        if (slot := person(user_id)) is not None:
            slot["converted"] = _int(count)
    for user_id, count in db.execute(
        select(CrmLeadActivity.created_by, func.count(CrmLeadActivity.id))
        .join(CrmLead, CrmLead.id == CrmLeadActivity.lead_id)
        .where(scoped, CrmLead.status != "junk", CrmLeadActivity.created_at >= start, CrmLeadActivity.created_at < end)
        .group_by(CrmLeadActivity.created_by)
    ).all():
        if (slot := person(user_id)) is not None:
            slot["activities"] = _int(count)
    ranked = sorted(
        performers.values(),
        key=lambda item: (-(item["sold"] + item["converted"]), -item["activities"], -item["leads"]),
    )[:8]
    names = user_names(db, [item["user_id"] for item in ranked])
    top_performers = [{**item, "name": names.get(item["user_id"], "Unknown user")} for item in ranked]

    first, last = _month_bounds(today)
    return {
        "range": {"from": date_from.isoformat(), "to": date_to.isoformat()},
        "today": today.isoformat(),
        "scope": {"code": scope["code"], "label": scope["label"]},
        "totals": totals,
        "stage_cards": stage_cards,
        "todos": todos,
        "sources": [{"name": name or "No source", "count": _int(count)} for name, count in source_rows],
        "categories": [{"name": name or "No category", "count": _int(count)} for name, count in category_rows],
        "funnel": {
            "stages": [
                {
                    "stage": item["stage"],
                    "reached": item["reached"],
                    "step_pct": item["step_pct"],
                    "overall_pct": item["overall_pct"],
                }
                for item in funnel["stages"]
            ],
            "outside": funnel["outside"],
            "never_in_funnel": funnel["never_in_funnel"],
        },
        "calendar": {"month": first.strftime("%Y-%m"), "days": _calendar(db, user, first, last, now)},
        "top_performers": top_performers,
    }
