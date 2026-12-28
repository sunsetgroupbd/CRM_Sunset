"""Data analytics: trends, conversion, speed, pipeline health, people, activity patterns and demand.

``GET /crm/analytics?date_from&date_to&team_id&user_id``. Every number is scoped like leads:
lead numbers use the leads you may see; people numbers (calls, visits, meetings) use yourself,
your team when you lead one, or everyone with CRM View All. Dates are company local dates;
``created_at`` / ``call_time`` are UTC and converted for hour-of-day patterns.

Insights are short sentences built from the same numbers (see ``_insights``).
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from statistics import median
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.api.v1.crm.common import lead_in_team, lead_team_ids, scope_info, scoped_lead_ids, team_member_ids, user_names
from app.core.clock import company_tz, local_now, utc_bounds_for_local_dates
from app.core.database import get_db
from app.core.permissions import can_view_all
from app.models import (
    CrmArea,
    CrmCallLog,
    CrmLead,
    CrmLeadActivity,
    CrmLeadCategory,
    CrmLeadSource,
    CrmLeadStage,
    CrmLeadStageHistory,
    CrmMeeting,
    CrmProfession,
    CrmProjectLookup,
    CrmTeam,
    CrmTeamMember,
    CrmVisit,
    CrmVisitStatus,
    Employee,
    EmployeeSalesTarget,
    User,
)

router = APIRouter()
GROUP = "crm_reports"
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
STALE_DAYS = 14


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def _num(value: Any) -> float:
    if value is None:
        return 0.0
    return float(value) if isinstance(value, (Decimal, int, float)) else 0.0


def _pct(part: float, whole: float) -> float | None:
    return round(part * 100 / whole, 1) if whole else None


def _change(now: float, before: float) -> float | None:
    return round((now - before) * 100 / before, 1) if before else None


def _group_in(value: float) -> str:
    """Indian digit grouping: 1234567 -> 12,34,567."""
    text = f"{int(round(value))}"
    sign, text = ("-", text[1:]) if text.startswith("-") else ("", text)
    if len(text) <= 3:
        return sign + text
    head, tail = text[:-3], text[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return sign + ",".join(parts) + "," + tail


def _money(value: float) -> str:
    if value >= 10_000_000:
        return f"Tk {value / 10_000_000:.2f} crore"
    if value >= 100_000:
        return f"Tk {value / 100_000:.1f} lakh"
    return f"Tk {_group_in(value)}"


def _hours(value: float | None) -> str:
    if value is None:
        return "—"
    if value < 1:
        return f"{round(value * 60)} min"
    if value < 48:
        return f"{value:.1f} h"
    return f"{value / 24:.1f} days"


class Scope:
    """Which leads and which people this request covers."""

    def __init__(self, db: Session, user: User, team_id: str | None, user_id: str | None):
        self.db = db
        self.view_all = can_view_all(db, user, "crm")
        self.lead_clauses: list[Any] = [CrmLead.id.in_(scoped_lead_ids(db, user))]
        people: set[str] | None = None if self.view_all else {user.id, *team_member_ids(db, lead_team_ids(db, user))}
        if team_id:
            self.lead_clauses.append(lead_in_team(team_id))
            members = set(db.scalars(select(CrmTeamMember.user_id).where(CrmTeamMember.team_id == team_id)).all())
            people = members if people is None else people & members
        if user_id:
            self.lead_clauses.append(CrmLead.assigned_sr_id == user_id)
            people = {user_id} if people is None else people & {user_id}
        self.people = people  # None = everyone

    def person_filter(self, column: Any) -> list[Any]:
        if self.people is None:
            return []
        return [column.in_(list(self.people) or [""])]


def _buckets(date_from: date, date_to: date) -> tuple[str, list[tuple[date, date, str]]]:
    days = (date_to - date_from).days + 1
    spans: list[tuple[date, date, str]] = []
    if days <= 45:
        current = date_from
        while current <= date_to:
            spans.append((current, current, current.strftime("%d %b")))
            current += timedelta(days=1)
        return "day", spans
    if days <= 200:
        current = date_from - timedelta(days=date_from.weekday())
        while current <= date_to:
            end = current + timedelta(days=6)
            spans.append((max(current, date_from), min(end, date_to), current.strftime("%d %b")))
            current = end + timedelta(days=1)
        return "week", spans
    current = date_from.replace(day=1)
    while current <= date_to:
        following = (current.replace(day=28) + timedelta(days=4)).replace(day=1)
        spans.append((max(current, date_from), min(following - timedelta(days=1), date_to), current.strftime("%b %y")))
        current = following
    return "month", spans


def _bucket_counts(spans: list[tuple[date, date, str]], values: list[tuple[date, float]]) -> list[float]:
    out = [0.0] * len(spans)
    for day, amount in values:
        for index, (start, end, _label) in enumerate(spans):
            if start <= day <= end:
                out[index] += amount
                break
    return out


# --------------------------------------------------------------------------- #
# Sections
# --------------------------------------------------------------------------- #
def _cohort(db: Session, scope: Scope, date_from: date, date_to: date) -> list[Any]:
    """Leads added in the period (all statuses), with the columns the sections need."""
    return db.execute(
        select(
            CrmLead.id, CrmLead.lead_date, CrmLead.created_at, CrmLead.status, CrmLead.sold_at, CrmLead.sold_date,
            CrmLead.sold_amount, CrmLead.lead_source_id, CrmLead.lead_category_id, CrmLead.area_id, CrmLead.project_id,
            CrmLead.profession_id, CrmLead.assigned_sr_id, CrmLead.junk_reason,
        ).where(*scope.lead_clauses, CrmLead.lead_date >= date_from, CrmLead.lead_date <= date_to)
    ).all()


def _sales(db: Session, scope: Scope, date_from: date, date_to: date) -> list[Any]:
    """Sales made in the period (by sale date), whenever the lead was added."""
    return db.execute(
        select(CrmLead.id, CrmLead.lead_date, CrmLead.sold_date, CrmLead.sold_amount, CrmLead.assigned_sr_id, CrmLead.lead_source_id)
        .where(
            *scope.lead_clauses, CrmLead.status != "junk", CrmLead.sold_at.is_not(None),
            CrmLead.sold_date >= date_from, CrmLead.sold_date <= date_to,
        )
    ).all()


def _first_touch(db: Session, scope: Scope, date_from: date, date_to: date) -> dict[str, datetime]:
    """First follow-up, activity or call on each lead added in the period (UTC)."""
    cohort_ids = select(CrmLead.id).where(*scope.lead_clauses, CrmLead.lead_date >= date_from, CrmLead.lead_date <= date_to)
    first: dict[str, datetime] = {}
    for lead_id, when in db.execute(
        select(CrmLeadActivity.lead_id, func.min(CrmLeadActivity.created_at))
        .where(CrmLeadActivity.lead_id.in_(cohort_ids))
        .group_by(CrmLeadActivity.lead_id)
    ).all():
        first[lead_id] = when
    for lead_id, when in db.execute(
        select(CrmCallLog.lead_id, func.min(CrmCallLog.call_time))
        .where(CrmCallLog.lead_id.in_(cohort_ids))
        .group_by(CrmCallLog.lead_id)
    ).all():
        if lead_id and (lead_id not in first or when < first[lead_id]):
            first[lead_id] = when
    return first


def _response_hours(cohort: list[Any], touches: dict[str, datetime]) -> dict[str, float | None]:
    """Hours from a lead being added to its first touch."""
    out: dict[str, float | None] = {}
    for row in cohort:
        when = touches.get(row.id)
        out[row.id] = max(0.0, (when - row.created_at).total_seconds() / 3600) if when and row.created_at else None
    return out


def _calls(db: Session, scope: Scope, start: datetime | None, end: datetime | None) -> list[Any]:
    return db.execute(
        select(CrmCallLog.user_id, CrmCallLog.call_time, CrmCallLog.call_type, CrmCallLog.duration_seconds).where(
            CrmCallLog.call_time >= start, CrmCallLog.call_time < end, *scope.person_filter(CrmCallLog.user_id)
        )
    ).all()


def _connected(call_type: str, seconds: int) -> bool:
    return call_type != "missed" and (seconds or 0) > 0


def _visits(db: Session, scope: Scope, date_from: date, date_to: date) -> list[Any]:
    return db.execute(
        select(CrmVisit.lead_id, CrmVisit.assigned_user_id, CrmVisit.visit_date, func.coalesce(CrmVisitStatus.name, "Scheduled"))
        .select_from(CrmVisit)
        .outerjoin(CrmVisitStatus, CrmVisitStatus.id == CrmVisit.visit_status_id)
        .where(
            CrmVisit.lead_id.in_(select(CrmLead.id).where(*scope.lead_clauses)),
            CrmVisit.visit_date >= date_from,
            CrmVisit.visit_date <= date_to,
        )
    ).all()


def _kpis(db: Session, scope: Scope, date_from: date, date_to: date) -> dict[str, Any]:
    cohort = _cohort(db, scope, date_from, date_to)
    sales = _sales(db, scope, date_from, date_to)
    start, end = utc_bounds_for_local_dates(db, date_from, date_to)
    calls = _calls(db, scope, start, end)
    visits = _visits(db, scope, date_from, date_to)
    hours = [value for value in _response_hours(cohort, _first_touch(db, scope, date_from, date_to)).values() if value is not None]
    live = [row for row in cohort if row.status != "junk"]
    sold_from_cohort = sum(1 for row in live if row.sold_at is not None)
    days_to_sale = [(row.sold_date - row.lead_date).days for row in sales if row.sold_date and row.lead_date]
    connected = sum(1 for call in calls if _connected(call.call_type, call.duration_seconds))
    return {
        "new_leads": len(cohort),
        "junk": len(cohort) - len(live),
        "sold": len(sales),
        "sales_value": sum(_num(row.sold_amount) for row in sales),
        "conversion_pct": _pct(sold_from_cohort, len(live)),
        "avg_days_to_sale": round(sum(days_to_sale) / len(days_to_sale), 1) if days_to_sale else None,
        "median_response_hours": round(median(hours), 2) if hours else None,
        "touched_pct": _pct(len(hours), len(live)),
        "calls": len(calls),
        "connect_pct": _pct(connected, len(calls)),
        "visits_done": sum(1 for visit in visits if visit[3] == "Visited"),
    }


def _named(db: Session, model: Any, ids: set[str]) -> dict[str, str]:
    ids = {value for value in ids if value}
    return dict(db.execute(select(model.id, model.name).where(model.id.in_(ids))).all()) if ids else {}


def _top(counter: Counter, names: dict[str, str], missing: str, limit: int = 8) -> list[dict[str, Any]]:
    return [
        {"label": names.get(key, missing) if key else missing, "value": count}
        for key, count in counter.most_common(limit)
    ]


@router.get("/analytics")
def crm_analytics(
    date_from: date | None = None,
    date_to: date | None = None,
    team_id: str | None = Query(default=None, max_length=36),
    user_id: str | None = Query(default=None, max_length=36),
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    now = local_now(db)
    today = now.date()
    date_to = date_to or today
    date_from = date_from or (date_to - timedelta(days=89))
    if date_from > date_to:
        date_from, date_to = date_to, date_from
    if (date_to - date_from).days > 3 * 366:
        date_from = date_to - timedelta(days=3 * 366)
    length = (date_to - date_from).days + 1
    prev_to = date_from - timedelta(days=1)
    prev_from = prev_to - timedelta(days=length - 1)
    scope = Scope(db, user, team_id, user_id)
    tz = company_tz(db)

    def local(value: datetime) -> datetime:
        return value.replace(tzinfo=timezone.utc).astimezone(tz)

    kpis = _kpis(db, scope, date_from, date_to)
    previous = _kpis(db, scope, prev_from, prev_to)

    cohort = _cohort(db, scope, date_from, date_to)
    sales = _sales(db, scope, date_from, date_to)
    start, end = utc_bounds_for_local_dates(db, date_from, date_to)
    calls = _calls(db, scope, start, end)
    visits = _visits(db, scope, date_from, date_to)
    response = _response_hours(cohort, _first_touch(db, scope, date_from, date_to))

    # ---- Trend ------------------------------------------------------------------
    unit, spans = _buckets(date_from, date_to)
    trend = {
        "unit": unit,
        "labels": [label for _s, _e, label in spans],
        "leads": _bucket_counts(spans, [(row.lead_date, 1) for row in cohort]),
        "sold": _bucket_counts(spans, [(row.sold_date, 1) for row in sales]),
        "sales_value": _bucket_counts(spans, [(row.sold_date, _num(row.sold_amount)) for row in sales]),
        "calls": _bucket_counts(spans, [(local(call.call_time).date(), 1) for call in calls]),
    }

    # ---- Sources -------------------------------------------------------------------
    source_names = _named(db, CrmLeadSource, {row.lead_source_id for row in cohort} | {row.lead_source_id for row in sales})
    per_source: dict[str | None, dict[str, Any]] = defaultdict(lambda: {"leads": 0, "junk": 0, "sold": 0, "value": 0.0})
    for row in cohort:
        slot = per_source[row.lead_source_id]
        slot["leads"] += 1
        if row.status == "junk":
            slot["junk"] += 1
        elif row.sold_at is not None:
            slot["sold"] += 1
            slot["value"] += _num(row.sold_amount)
    sources = sorted(
        (
            {
                "source": source_names.get(key or "", "No source"),
                **values,
                "conversion_pct": _pct(values["sold"], values["leads"] - values["junk"]),
                "junk_pct": _pct(values["junk"], values["leads"]),
                "share_pct": _pct(values["leads"], len(cohort)),
            }
            for key, values in per_source.items()
        ),
        key=lambda item: -item["leads"],
    )

    # ---- Pipeline health (open leads now) --------------------------------------------
    open_rows = db.execute(
        select(CrmLead.stage_id, CrmLead.lead_date, CrmLead.last_activity_at, CrmLead.next_activity_at).where(
            *scope.lead_clauses, CrmLead.status == "active"
        )
    ).all()
    stages = db.execute(
        select(CrmLeadStage.id, CrmLeadStage.name, CrmLeadStage.probability).order_by(CrmLeadStage.sort_order)
    ).all()
    stage_count = Counter(row.stage_id for row in open_rows)
    stage_mix = [
        {"label": name, "value": stage_count.get(stage_id, 0), "probability": probability}
        for stage_id, name, probability in stages
        if stage_count.get(stage_id, 0)
    ]
    if stage_count.get(None):
        stage_mix.append({"label": "No stage", "value": stage_count[None], "probability": 0})
    weighted = sum(item["value"] * (item["probability"] or 0) / 100 for item in stage_mix)
    age_edges = [(7, "0-7 days"), (30, "8-30 days"), (90, "31-90 days"), (180, "91-180 days"), (None, "Over 180 days")]
    stale_edges = [(7, "0-7 days"), (14, "8-14 days"), (30, "15-30 days"), (None, "Over 30 days")]
    ages: Counter = Counter()
    stale: Counter = Counter()
    overdue = 0
    for row in open_rows:
        age = (today - row.lead_date).days if row.lead_date else 0
        ages[next(label for edge, label in age_edges if edge is None or age <= edge)] += 1
        if row.last_activity_at is None:
            stale["Never touched"] += 1
        else:
            idle = (now.replace(tzinfo=None) - row.last_activity_at).days
            stale[next(label for edge, label in stale_edges if edge is None or idle <= edge)] += 1
        if row.next_activity_at and row.next_activity_at < now.replace(tzinfo=None):
            overdue += 1
    stale_count = sum(
        1 for row in open_rows
        if (row.last_activity_at is None and row.lead_date and (today - row.lead_date).days > 3)
        or (row.last_activity_at is not None and (now.replace(tzinfo=None) - row.last_activity_at).days > STALE_DAYS)
    )
    stage_moves: Counter = Counter(
        dict(
            db.execute(
                select(CrmLeadStageHistory.to_stage_id, func.count(CrmLeadStageHistory.id))
                .where(
                    CrmLeadStageHistory.lead_id.in_(select(CrmLead.id).where(*scope.lead_clauses)),
                    CrmLeadStageHistory.from_stage_id.is_not(None),
                    CrmLeadStageHistory.created_at >= start,
                    CrmLeadStageHistory.created_at < end,
                )
                .group_by(CrmLeadStageHistory.to_stage_id)
            ).all()
        )
    )
    stage_names = {stage_id: name for stage_id, name, _p in stages}
    pipeline = {
        "open": len(open_rows),
        "weighted": round(weighted, 1),
        "overdue": overdue,
        "stale": stale_count,
        "stage_mix": stage_mix,
        "age": [{"label": label, "value": ages.get(label, 0)} for _e, label in age_edges],
        "idle": [{"label": "Never touched", "value": stale.get("Never touched", 0)}]
        + [{"label": label, "value": stale.get(label, 0)} for _e, label in stale_edges],
        "stage_moves": _top(stage_moves, stage_names, "No stage", 10),
    }

    # ---- People ---------------------------------------------------------------------
    people: dict[str, dict[str, Any]] = {}

    # Leads are already scoped and calls / visits / meetings are filtered to the people in scope.
    def person(uid: str | None) -> dict[str, Any] | None:
        return people.setdefault(uid, _blank_person(uid)) if uid else None

    for row in cohort:
        if (slot := person(row.assigned_sr_id)) is not None:
            slot["leads"] += 1
            if row.status != "junk":
                slot["_live"] += 1
                if row.sold_at is not None:
                    slot["_cohort_sold"] += 1
            if response.get(row.id) is not None:
                slot["_response"].append(response[row.id])
    for row in sales:
        if (slot := person(row.assigned_sr_id)) is not None:
            slot["sold"] += 1
            slot["sales_value"] += _num(row.sold_amount)
    for call in calls:
        if (slot := person(call.user_id)) is not None:
            slot["calls"] += 1
            if _connected(call.call_type, call.duration_seconds):
                slot["_connected"] += 1
    for _lead, assignee, _day, state in visits:
        if state == "Visited" and (slot := person(assignee)) is not None:
            slot["visits"] += 1
    meeting_rows = db.execute(
        select(CrmMeeting.user_id, CrmMeeting.meeting_type, CrmMeeting.status).where(
            CrmMeeting.is_deleted.is_(False),
            CrmMeeting.meeting_date >= date_from,
            CrmMeeting.meeting_date <= date_to,
            *scope.person_filter(CrmMeeting.user_id),
        )
    ).all()
    for uid, _kind, state in meeting_rows:
        if state == "done" and (slot := person(uid)) is not None:
            slot["meetings"] += 1
    names = user_names(db, list(people))
    people_rows = []
    for uid, slot in people.items():
        responses = slot.pop("_response")
        live, cohort_sold, connected = slot.pop("_live"), slot.pop("_cohort_sold"), slot.pop("_connected")
        people_rows.append(
            {
                **slot,
                "name": names.get(uid, "Unknown user"),
                "conversion_pct": _pct(cohort_sold, live),
                "connect_pct": _pct(connected, slot["calls"]),
                "median_response_hours": round(median(responses), 2) if responses else None,
            }
        )
    people_rows = [row for row in people_rows if any(row[key] for key in ("leads", "sold", "calls", "visits", "meetings"))]
    people_rows.sort(key=lambda item: (-item["sales_value"], -item["sold"], -item["leads"], -item["calls"]))

    # ---- Targets (year of the end date) ---------------------------------------------------
    year = date_to.year
    target_rows = db.execute(
        select(User.id, User.name, EmployeeSalesTarget.target_amount, EmployeeSalesTarget.collection_amount)
        .join(Employee, Employee.id == User.employee_id)
        .join(EmployeeSalesTarget, EmployeeSalesTarget.employee_id == Employee.id)
        .where(EmployeeSalesTarget.year == year, EmployeeSalesTarget.target_amount > 0, *scope.person_filter(User.id))
    ).all()
    year_sales = defaultdict(float)
    for uid, amount in db.execute(
        select(CrmLead.assigned_sr_id, CrmLead.sold_amount).where(
            *scope.lead_clauses, CrmLead.status != "junk", CrmLead.sold_at.is_not(None),
            CrmLead.sold_date >= date(year, 1, 1), CrmLead.sold_date <= date(year, 12, 31),
        )
    ).all():
        year_sales[uid] += _num(amount)
    targets = sorted(
        (
            {
                "user_id": uid,
                "name": name,
                "target": _num(target),
                "achieved": year_sales.get(uid, 0.0),
                "collection": _num(collection),
                "achieved_pct": _pct(year_sales.get(uid, 0.0), _num(target)),
            }
            for uid, name, target, collection in target_rows
        ),
        key=lambda item: -(item["achieved_pct"] or 0),
    )
    year_start, year_end = date(year, 1, 1), date(year, 12, 31)
    year_elapsed_pct = _pct(
        (min(max(today, year_start), year_end) - year_start).days + 1, (year_end - year_start).days + 1
    )

    # ---- Activity patterns --------------------------------------------------------------
    heat = [[0] * 24 for _ in range(7)]
    heat_connected = [[0] * 24 for _ in range(7)]
    for call in calls:
        when = local(call.call_time)
        heat[when.weekday()][when.hour] += 1
        if _connected(call.call_type, call.duration_seconds):
            heat_connected[when.weekday()][when.hour] += 1
    hour_totals = [sum(heat[d][h] for d in range(7)) for h in range(24)]
    hour_connected = [sum(heat_connected[d][h] for d in range(7)) for h in range(24)]
    visit_status: Counter = Counter()
    for _lead, _assignee, day, state in visits:
        visit_status["Missed" if state == "Scheduled" and day < today else state] += 1
    meeting_types: Counter = Counter(kind for _u, kind, _s in meeting_rows)
    meeting_status: Counter = Counter(state for _u, _k, state in meeting_rows)
    leads_by_weekday = Counter(row.lead_date.weekday() for row in cohort if row.lead_date)
    activity = {
        "heatmap": {"days": WEEKDAYS, "counts": heat, "connected": heat_connected},
        "hours": [
            {"hour": hour, "calls": hour_totals[hour], "connect_pct": _pct(hour_connected[hour], hour_totals[hour])}
            for hour in range(24)
        ],
        "visit_status": [{"label": key, "value": value} for key, value in visit_status.most_common()],
        "meeting_types": [{"label": key, "value": value} for key, value in meeting_types.most_common()],
        "meeting_status": [{"label": key, "value": value} for key, value in meeting_status.most_common()],
        "leads_by_weekday": [{"label": WEEKDAYS[i], "value": leads_by_weekday.get(i, 0)} for i in range(7)],
    }

    # ---- Demand -----------------------------------------------------------------------
    live_cohort = [row for row in cohort if row.status != "junk"]
    demand = {
        "areas": _top(Counter(r.area_id for r in live_cohort), _named(db, CrmArea, {r.area_id for r in live_cohort}), "No area"),
        "projects": _top(
            Counter(r.project_id for r in live_cohort), _named(db, CrmProjectLookup, {r.project_id for r in live_cohort}), "No project"
        ),
        "categories": _top(
            Counter(r.lead_category_id for r in live_cohort),
            _named(db, CrmLeadCategory, {r.lead_category_id for r in live_cohort}),
            "No category",
        ),
        "professions": _top(
            Counter(r.profession_id for r in live_cohort), _named(db, CrmProfession, {r.profession_id for r in live_cohort}), "No profession"
        ),
        "junk_reasons": [
            {"label": reason, "value": count}
            for reason, count in Counter(
                (r.junk_reason or "No reason").strip() for r in cohort if r.status == "junk"
            ).most_common(8)
        ],
    }

    # Visit effect: conversion of leads that had a done visit vs those that did not.
    visited_ids = set(
        db.scalars(
            select(CrmVisit.lead_id)
            .join(CrmVisitStatus, CrmVisitStatus.id == CrmVisit.visit_status_id)
            .where(
                CrmVisitStatus.name == "Visited",
                CrmVisit.lead_id.in_(
                    select(CrmLead.id).where(
                        *scope.lead_clauses, CrmLead.lead_date >= date_from, CrmLead.lead_date <= date_to
                    )
                ),
            )
        ).all()
    )
    with_visit = [r for r in live_cohort if r.id in visited_ids]
    without_visit = [r for r in live_cohort if r.id not in visited_ids]
    visit_effect = {
        "with_visit": len(with_visit),
        "with_visit_pct": _pct(sum(1 for r in with_visit if r.sold_at), len(with_visit)),
        "without_visit": len(without_visit),
        "without_visit_pct": _pct(sum(1 for r in without_visit if r.sold_at), len(without_visit)),
    }

    response_values = [value for value in response.values() if value is not None]
    speed = {
        "median_hours": round(median(response_values), 2) if response_values else None,
        "buckets": [
            {"label": label, "value": sum(1 for v in response_values if low <= v < high)}
            for low, high, label in ((0, 1, "Under 1 h"), (1, 4, "1-4 h"), (4, 24, "4-24 h"), (24, 72, "1-3 days"), (72, 1e9, "Over 3 days"))
        ]
        + [{"label": "Not touched yet", "value": sum(1 for r in live_cohort if response.get(r.id) is None)}],
    }

    teams = db.execute(select(CrmTeam.id, CrmTeam.name).where(CrmTeam.is_active.is_(True)).order_by(CrmTeam.name)).all()
    if not scope.view_all:
        mine = set(lead_team_ids(db, user)) | set(
            db.scalars(select(CrmTeamMember.team_id).where(CrmTeamMember.user_id == user.id)).all()
        )
        teams = [team for team in teams if team.id in mine]

    result = {
        "range": {"from": date_from.isoformat(), "to": date_to.isoformat(), "days": length},
        "previous": {"from": prev_from.isoformat(), "to": prev_to.isoformat()},
        "scope": {k: v for k, v in scope_info(db, user).items() if k in ("code", "label")},
        "teams": [{"id": team.id, "name": team.name} for team in teams],
        "kpis": kpis,
        "previous_kpis": previous,
        "trend": trend,
        "sources": sources,
        "pipeline": pipeline,
        "people": people_rows[:30],
        "targets": {"year": year, "year_elapsed_pct": year_elapsed_pct, "rows": targets[:30]},
        "speed": speed,
        "visit_effect": visit_effect,
        "activity": activity,
        "demand": demand,
    }
    result["insights"] = _insights(result)
    return result


def _blank_person(uid: str) -> dict[str, Any]:
    return {
        "user_id": uid, "leads": 0, "sold": 0, "sales_value": 0.0, "calls": 0, "visits": 0, "meetings": 0,
        "_live": 0, "_cohort_sold": 0, "_connected": 0, "_response": [],
    }


# --------------------------------------------------------------------------- #
# Insights
# --------------------------------------------------------------------------- #
def _insights(data: dict[str, Any]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    k, p = data["kpis"], data["previous_kpis"]
    days = data["range"]["days"]

    def add(tone: str, text: str) -> None:
        out.append({"tone": tone, "text": text})

    change = _change(k["new_leads"], p["new_leads"])
    if change is not None and abs(change) >= 10:
        add("good" if change > 0 else "bad", f"New leads {'up' if change > 0 else 'down'} {abs(change):.0f}% on the previous {days} days ({_group_in(k['new_leads'])} vs {_group_in(p['new_leads'])}).")
    change = _change(k["sales_value"], p["sales_value"])
    if change is not None and abs(change) >= 10:
        add("good" if change > 0 else "bad", f"Sales value {'up' if change > 0 else 'down'} {abs(change):.0f}%: {_money(k['sales_value'])} vs {_money(p['sales_value'])}.")
    elif k["sold"] and not p["sold"]:
        add("good", f"{k['sold']} sales worth {_money(k['sales_value'])}, none in the previous {days} days.")

    sources = [s for s in data["sources"] if s["leads"] - s["junk"] >= max(10, 0.05 * k["new_leads"])]
    if sources:
        best = max(sources, key=lambda s: s["conversion_pct"] or 0)
        if best["conversion_pct"]:
            add("good", f"{best['source']} converts best: {best['conversion_pct']}% ({best['sold']} of {best['leads'] - best['junk']} leads).")
        biggest = data["sources"][0]
        if biggest is not best and (biggest["share_pct"] or 0) >= 30 and (biggest["conversion_pct"] or 0) < (best["conversion_pct"] or 0) / 2:
            add("info", f"{biggest['source']} brings {biggest['share_pct']:.0f}% of leads but converts at {biggest['conversion_pct'] or 0}%.")
        junky = max(sources, key=lambda s: s["junk_pct"] or 0)
        if (junky["junk_pct"] or 0) >= 25:
            add("bad", f"{junky['junk_pct']:.0f}% of {junky['source']} leads end up junk.")

    speed = data["speed"]
    if speed["median_hours"] is not None:
        slow = sum(b["value"] for b in speed["buckets"] if b["label"] in ("1-3 days", "Over 3 days"))
        total = sum(b["value"] for b in speed["buckets"] if b["label"] != "Not touched yet")
        tone = "good" if speed["median_hours"] <= 4 else "bad" if speed["median_hours"] > 24 else "info"
        text = f"Half of new leads get a first touch within {_hours(speed['median_hours'])}."
        if total and slow * 100 / total >= 20:
            text += f" {slow * 100 / total:.0f}% waited over a day."
        add(tone, text)
    untouched = next((b["value"] for b in speed["buckets"] if b["label"] == "Not touched yet"), 0)
    if untouched and k["new_leads"] and untouched * 100 / k["new_leads"] >= 10:
        add("bad", f"{_group_in(untouched)} new leads from this period have no call or follow-up yet.")

    pipe = data["pipeline"]
    if pipe["stale"]:
        add("bad" if pipe["open"] and pipe["stale"] * 100 / pipe["open"] >= 20 else "info",
            f"{_group_in(pipe['stale'])} open leads ({_pct(pipe['stale'], pipe['open'])}%) have had no activity for {STALE_DAYS}+ days.")
    if pipe["overdue"]:
        add("bad", f"{_group_in(pipe['overdue'])} open leads are past their next follow-up time.")

    if k["calls"] >= 20 and k["connect_pct"] is not None:
        hours = [h for h in data["activity"]["hours"] if h["calls"] >= max(10, k["calls"] * 0.03) and h["connect_pct"] is not None]
        text = f"{k['connect_pct']}% of {_group_in(k['calls'])} calls connected."
        if len(hours) >= 3:
            best = max(hours, key=lambda h: h["connect_pct"])
            worst = min(hours, key=lambda h: h["connect_pct"])
            if best["connect_pct"] - worst["connect_pct"] >= 10:
                text += f" Best hour {best['hour']:02d}:00 ({best['connect_pct']}%), weakest {worst['hour']:02d}:00 ({worst['connect_pct']}%)."
        add("info", text)

    effect = data["visit_effect"]
    if effect["with_visit"] >= 5 and effect["with_visit_pct"] and effect["without_visit_pct"] is not None:
        if effect["without_visit_pct"] == 0:
            add("good", f"Leads with a site visit convert at {effect['with_visit_pct']}%; leads without one have not converted.")
        elif effect["with_visit_pct"] >= effect["without_visit_pct"] * 1.5:
            times = effect["with_visit_pct"] / effect["without_visit_pct"]
            add("good", f"Leads with a site visit convert {times:.1f}x more ({effect['with_visit_pct']}% vs {effect['without_visit_pct']}%).")

    people = [person for person in data["people"] if person["sales_value"] > 0]
    if people:
        top = people[0]
        add("good", f"Top seller: {top['name']} with {top['sold']} sales ({_money(top['sales_value'])}).")
    targets = data["targets"]
    if targets["rows"]:
        target = sum(row["target"] for row in targets["rows"])
        achieved = sum(row["achieved"] for row in targets["rows"])
        pct = _pct(achieved, target) or 0
        pace = targets["year_elapsed_pct"] or 0
        add("good" if pct >= pace else "bad",
            f"{targets['year']} target {pct}% reached ({_money(achieved)} of {_money(target)}) with {pace:.0f}% of the year gone.")

    weekday = data["activity"]["leads_by_weekday"]
    if k["new_leads"] >= 30:
        busiest = max(weekday, key=lambda d: d["value"])
        if busiest["value"] * 7 >= k["new_leads"] * 1.3:
            add("info", f"Most new leads arrive on {busiest['label']} ({busiest['value'] * 100 / k['new_leads']:.0f}%).")
    if k["avg_days_to_sale"] is not None:
        add("info", f"A sale takes {k['avg_days_to_sale']:.0f} days on average from the lead being added.")
    if not out:
        add("info", "Not enough data in this period for insights yet.")
    return out
