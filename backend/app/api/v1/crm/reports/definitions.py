"""The 15 CRM reports. Each handler receives a ReportContext and returns a result dict."""

from dataclasses import replace
from datetime import datetime
from typing import Callable

from sqlalchemy import String, and_, case, cast, func, literal, or_, select, union_all
from sqlalchemy.orm import aliased

from app.api.v1.crm.common import named_map, search_clause, user_names
from app.api.v1.crm.reports.base import (
    ReportContext,
    as_float,
    column,
    lead_label,
    latest_per_lead,
    local_date_expr,
    money,
    num,
    page_aggregate,
    page_sql,
    pct,
    totals_row,
)
from app.api.v1.crm.visits import _effective_status_expr
from app.models import (
    ApprovalRequest,
    CrmArea,
    CrmCallLog,
    CrmCommunicationStatus,
    CrmDealNegotiation,
    CrmLead,
    CrmLeadActivity,
    CrmLeadRequirement,
    CrmLeadSource,
    CrmLeadStage,
    CrmPriceRange,
    CrmProjectLookup,
    CrmRequirementType,
    CrmTeam,
    CrmTeamMember,
    CrmVisit,
    CrmVisitStatus,
    User,
)
from app.services.crm_funnel import build_funnel

PROPERTY_LIMIT_NOTE = (
    "Property inventory (flats, land, share) comes in a later phase. "
    "These figures use the project, requirement and amounts recorded on leads, plus booking and sold stages."
)


def _stage_columns(db, counts_by_stage: dict) -> list:
    """Stages that actually appear in the data, in configured order."""
    stages = db.scalars(select(CrmLeadStage).order_by(CrmLeadStage.sort_order, CrmLeadStage.name)).all()
    return [stage for stage in stages if counts_by_stage.get(stage.id)]


def _person(name: str | None, fallback: str = "Unknown user") -> str:
    return name or fallback


def _sr_filter(ctx: ReportContext) -> list:
    """Lead-based reports: the user filter means "leads assigned to this user"."""
    return [CrmLead.assigned_sr_id == ctx.p.user_id] if ctx.p.user_id else []


def _flip(order: str) -> str:
    return "asc" if order == "desc" else "desc"


# --------------------------------------------------------------------------- #
# 1. Call report: user x communication status matrix
# --------------------------------------------------------------------------- #
def report_call(ctx: ReportContext) -> dict:
    db = ctx.db
    rows = db.execute(
        select(
            CrmLeadActivity.created_by,
            CrmLeadActivity.communication_status_id,
            func.count(CrmLeadActivity.id),
        )
        .join(CrmLead, CrmLead.id == CrmLeadActivity.lead_id)
        .where(
            *ctx.lead_clauses(team=False),
            *ctx.utc_range(CrmLeadActivity.created_at),
            *ctx.user_filter(CrmLeadActivity.created_by),
        )
        .group_by(CrmLeadActivity.created_by, CrmLeadActivity.communication_status_id)
    ).all()
    statuses = list(
        db.scalars(select(CrmCommunicationStatus).order_by(CrmCommunicationStatus.sort_order, CrmCommunicationStatus.name)).all()
    )
    used = {status_id for _, status_id, _ in rows if status_id}
    statuses = [status for status in statuses if status.is_active or status.id in used]
    names = user_names(db, [user_id for user_id, _, _ in rows])
    matrix: dict[str | None, dict] = {}
    for user_id, status_id, count in rows:
        entry = matrix.setdefault(user_id, {"user": _person(names.get(user_id or "")), "none": 0, "total": 0})
        key = f"st_{status_id}" if status_id else "none"
        entry[key] = entry.get(key, 0) + int(count)
        entry["total"] += int(count)
    data = list(matrix.values())
    columns = [column("user", "User")]
    keys = []
    for status in statuses:
        key = f"st_{status.id}"
        keys.append(key)
        columns.append(column(key, status.name, "number"))
        for entry in data:
            entry.setdefault(key, 0)
    if any(entry["none"] for entry in data):
        keys.append("none")
        columns.append(column("none", "No status", "number"))
    columns.append(column("total", "Total", "number"))
    totals = totals_row(data, [*keys, "total"], "user") if data else None
    return page_aggregate(
        ctx, data, columns, default_sort="total", totals=totals,
        summary={"Entries logged": totals["total"] if totals else 0, "Users": len(data)},
    )


# --------------------------------------------------------------------------- #
# 2. Call details: one row per activity
# --------------------------------------------------------------------------- #
def report_call_details(ctx: ReportContext) -> dict:
    p = ctx.p
    term = f"%{p.search}%" if p.search else None
    clauses = ctx.lead_clauses(team=False, search=False)
    if term:
        lead_match = search_clause(p.search)
        clauses.append(or_(lead_match, CrmLeadActivity.comment.ilike(term)))
    stmt = (
        select(
            CrmLeadActivity.created_at.label("created_at"),
            User.name.label("user_name"),
            CrmLead.id.label("lead_id"),
            CrmLead.lead_code.label("lead_code"),
            CrmLead.name.label("lead_name"),
            CrmLead.mobile.label("mobile"),
            CrmLeadActivity.activity_type.label("activity_type"),
            CrmCommunicationStatus.name.label("status_name"),
            CrmLeadActivity.comment.label("comment"),
            CrmLeadStage.name.label("stage_name"),
            CrmLeadActivity.next_activity_at.label("next_at"),
            CrmLeadActivity.id.label("activity_id"),
        )
        .select_from(CrmLeadActivity)
        .join(CrmLead, CrmLead.id == CrmLeadActivity.lead_id)
        .outerjoin(User, User.id == CrmLeadActivity.created_by)
        .outerjoin(CrmCommunicationStatus, CrmCommunicationStatus.id == CrmLeadActivity.communication_status_id)
        .outerjoin(CrmLeadStage, CrmLeadStage.id == CrmLead.stage_id)
        .where(*clauses, *ctx.utc_range(CrmLeadActivity.created_at), *ctx.user_filter(CrmLeadActivity.created_by))
    )
    sort_map = {
        "date": CrmLeadActivity.created_at,
        "user": User.name,
        "lead": CrmLead.lead_code,
        "mobile": CrmLead.mobile,
        "type": CrmLeadActivity.activity_type,
        "status": CrmCommunicationStatus.name,
        "stage": CrmLeadStage.name,
        "next": CrmLeadActivity.next_activity_at,
    }
    rows, total, sort, order = page_sql(ctx, stmt, sort_map, "date", tiebreak=CrmLeadActivity.id)
    columns = [
        column("date", "Date", "datetime"),
        column("user", "User"),
        column("lead", "Lead", "lead"),
        column("mobile", "Mobile"),
        column("type", "Type"),
        column("status", "Communication status"),
        column("comment", "Comment", sortable=False),
        column("stage", "Stage now"),
        column("next", "Next activity", "datetime"),
    ]
    data = [
        {
            "date": ctx.local_str(row.created_at),
            "user": _person(row.user_name),
            "lead": lead_label(row.lead_code, row.lead_name),
            "lead_id": row.lead_id,
            "mobile": row.mobile,
            "type": row.activity_type,
            "status": row.status_name or "—",
            "comment": row.comment,
            "stage": row.stage_name or "—",
            "next": row.next_at.strftime("%Y-%m-%dT%H:%M") if row.next_at else None,
        }
        for row in rows
    ]
    return {"columns": columns, "rows": data, "total": total, "sort": sort, "order": order, "summary": {"Entries": total}}


# --------------------------------------------------------------------------- #
# 3. User wise
# --------------------------------------------------------------------------- #
def report_user_wise(ctx: ReportContext) -> dict:
    db = ctx.db
    sr = CrmLead.assigned_sr_id
    lead_rows = db.execute(
        select(
            sr,
            func.count(CrmLead.id),
            func.sum(case((and_(CrmLead.status == "active", CrmLead.last_activity_at.is_(None)), 1), else_=0)),
        )
        .where(*ctx.lead_clauses(use_lead_date=True, team=False), *ctx.user_filter(sr))
        .group_by(sr)
    ).all()
    converted_rows = db.execute(
        select(sr, func.count(CrmLead.id))
        .where(
            *ctx.lead_clauses(use_lead_date=False, team=False),
            *ctx.user_filter(sr),
            CrmLead.status == "converted",
            *ctx.utc_range(CrmLead.converted_at),
        )
        .group_by(sr)
    ).all()
    sold_rows = db.execute(
        select(sr, func.count(CrmLead.id))
        .where(
            *ctx.lead_clauses(use_lead_date=False, team=False),
            *ctx.user_filter(sr),
            CrmLead.sold_at.is_not(None),
            *ctx.date_range(CrmLead.sold_date),
        )
        .group_by(sr)
    ).all()
    activity_rows = db.execute(
        select(CrmLeadActivity.created_by, CrmLeadActivity.activity_type, func.count(CrmLeadActivity.id))
        .join(CrmLead, CrmLead.id == CrmLeadActivity.lead_id)
        .where(
            *ctx.lead_clauses(team=False),
            *ctx.utc_range(CrmLeadActivity.created_at),
            *ctx.user_filter(CrmLeadActivity.created_by),
        )
        .group_by(CrmLeadActivity.created_by, CrmLeadActivity.activity_type)
    ).all()
    visit_rows = db.execute(
        select(CrmVisit.assigned_user_id, func.count(CrmVisit.id))
        .join(CrmLead, CrmLead.id == CrmVisit.lead_id)
        .outerjoin(CrmVisitStatus, CrmVisitStatus.id == CrmVisit.visit_status_id)
        .where(
            *ctx.lead_clauses(team=False),
            *ctx.date_range(CrmVisit.visit_date),
            *ctx.user_filter(CrmVisit.assigned_user_id),
            func.coalesce(CrmVisitStatus.name, "Scheduled") != "Cancelled",
        )
        .group_by(CrmVisit.assigned_user_id)
    ).all()

    people: dict[str | None, dict] = {}

    def entry(user_id):
        return people.setdefault(
            user_id,
            {"user_id": user_id, "leads": 0, "converted": 0, "sold": 0, "untouched": 0, "follow_ups": 0, "calls": 0, "visits": 0},
        )

    for user_id, leads, untouched in lead_rows:
        row = entry(user_id)
        row.update(leads=int(leads), untouched=int(untouched or 0))
    for user_id, count in converted_rows:
        entry(user_id)["converted"] = int(count)
    for user_id, count in sold_rows:
        entry(user_id)["sold"] = int(count)
    for user_id, kind, count in activity_rows:
        row = entry(user_id)
        if kind == "call":
            row["calls"] += int(count)
        elif kind in ("follow_up", "task"):
            row["follow_ups"] += int(count)
    for user_id, count in visit_rows:
        entry(user_id)["visits"] += int(count)
    names = user_names(db, list(people))
    data = []
    for user_id, row in people.items():
        row["user"] = names.get(user_id or "", "Unassigned")
        row["total_actions"] = row["calls"] + row["follow_ups"] + row["visits"]
        data.append(row)
    columns = [
        column("user", "User"),
        column("leads", "Leads", "number"),
        column("converted", "Converted", "number"),
        column("sold", "Sold", "number"),
        column("untouched", "Untouched", "number"),
        column("follow_ups", "Follow-ups", "number"),
        column("calls", "Calls", "number"),
        column("visits", "Visits", "number"),
        column("total_actions", "Total actions", "number"),
    ]
    keys = ["leads", "converted", "sold", "untouched", "follow_ups", "calls", "visits", "total_actions"]
    totals = totals_row(data, keys, "user", "Grand total") if data else None
    return page_aggregate(
        ctx, data, columns, default_sort="leads", totals=totals,
        summary={"Users": len(data), "Leads": totals["leads"] if totals else 0, "Untouched": totals["untouched"] if totals else 0},
    )


# --------------------------------------------------------------------------- #
# 4. User activity (by user, or by user and day)
# --------------------------------------------------------------------------- #
def report_user_activity(ctx: ReportContext) -> dict:
    db = ctx.db
    by_day = ctx.p.group == "day"
    created = CrmLeadActivity.created_at
    where = [*ctx.lead_clauses(team=False), *ctx.utc_range(created), *ctx.user_filter(CrmLeadActivity.created_by)]
    day = local_date_expr(db, created) if by_day else None
    selected = [CrmLeadActivity.created_by, CrmLeadActivity.activity_type, func.count(CrmLeadActivity.id)]
    group = [CrmLeadActivity.created_by, CrmLeadActivity.activity_type]
    if by_day:
        selected.insert(0, day.label("day"))
        group.insert(0, day)
    rows = db.execute(select(*selected).join(CrmLead, CrmLead.id == CrmLeadActivity.lead_id).where(*where).group_by(*group)).all()

    bucket: dict[tuple, dict] = {}
    for item in rows:
        if by_day:
            day_value, user_id, kind, count = item
            key = (str(day_value), user_id)
        else:
            user_id, kind, count = item
            key = (None, user_id)
        row = bucket.setdefault(
            key, {"date": key[0], "user_id": user_id, "follow_up": 0, "call": 0, "task": 0, "visit": 0, "total": 0}
        )
        if kind in row:
            row[kind] += int(count)
        row["total"] += int(count)

    extra_user: dict = {}
    if not by_day:
        for user_id, leads, first, last in db.execute(
            select(
                CrmLeadActivity.created_by,
                func.count(func.distinct(CrmLeadActivity.lead_id)),
                func.min(created),
                func.max(created),
            )
            .join(CrmLead, CrmLead.id == CrmLeadActivity.lead_id)
            .where(*where)
            .group_by(CrmLeadActivity.created_by)
        ).all():
            extra_user[user_id] = (int(leads), first, last)
    names = user_names(db, [key[1] for key in bucket])
    data = []
    for (_, user_id), row in bucket.items():
        row["user"] = _person(names.get(user_id or ""))
        if not by_day:
            leads, first, last = extra_user.get(user_id, (0, None, None))
            row["leads_touched"] = leads
            row["first_activity"] = ctx.local_str(first)
            row["last_activity"] = ctx.local_str(last)
        data.append(row)
    columns = ([column("date", "Date", "date")] if by_day else []) + [
        column("user", "User"),
        column("follow_up", "Follow-ups", "number"),
        column("call", "Calls", "number"),
        column("task", "Tasks", "number"),
        column("visit", "Visits", "number"),
        column("total", "Total", "number"),
    ]
    if not by_day:
        columns += [
            column("leads_touched", "Leads touched", "number"),
            column("first_activity", "First activity", "datetime"),
            column("last_activity", "Last activity", "datetime"),
        ]
    totals = totals_row(data, ["follow_up", "call", "task", "visit", "total"], "user") if data else None
    return page_aggregate(
        ctx, data, columns, default_sort="date" if by_day else "total", totals=totals,
        summary={"Activities": totals["total"] if totals else 0, "View": "By user and day" if by_day else "By user"},
    )


# --------------------------------------------------------------------------- #
# 5. Source wise
# --------------------------------------------------------------------------- #
def report_source_wise(ctx: ReportContext) -> dict:
    db = ctx.db
    sold = CrmLead.sold_at.is_not(None)
    converted = CrmLead.status == "converted"
    rows = db.execute(
        select(
            CrmLead.lead_source_id,
            CrmLead.stage_id,
            func.count(CrmLead.id),
            func.sum(case((converted, 1), else_=0)),
            func.sum(case((sold, 1), else_=0)),
            func.sum(case((or_(converted, sold), 1), else_=0)),
        )
        .where(*ctx.lead_clauses(use_lead_date=True), *_sr_filter(ctx))
        .group_by(CrmLead.lead_source_id, CrmLead.stage_id)
    ).all()
    junk_rows = dict(
        db.execute(
            select(CrmLead.lead_source_id, func.count(CrmLead.id))
            .where(*ctx.lead_clauses(use_lead_date=True, junk="only"), *_sr_filter(ctx))
            .group_by(CrmLead.lead_source_id)
        ).all()
    )
    stage_totals: dict = {}
    for _, stage_id, count, *_rest in rows:
        stage_totals[stage_id] = stage_totals.get(stage_id, 0) + int(count)
    stages = _stage_columns(db, {key: value for key, value in stage_totals.items() if key})
    sources = named_map(db, CrmLeadSource, list({row[0] for row in rows} | set(junk_rows)))

    bucket: dict = {}
    for source_id, stage_id, count, converted_count, sold_count, either in rows:
        row = bucket.setdefault(
            source_id, {"total": 0, "converted": 0, "sold": 0, "either": 0, "junk": int(junk_rows.get(source_id, 0))}
        )
        row["total"] += int(count)
        row["converted"] += int(converted_count or 0)
        row["sold"] += int(sold_count or 0)
        row["either"] += int(either or 0)
        key = f"stg_{stage_id}" if stage_id else "stg_none"
        row[key] = row.get(key, 0) + int(count)
    for source_id, count in junk_rows.items():
        bucket.setdefault(source_id, {"total": 0, "converted": 0, "sold": 0, "either": 0, "junk": int(count)})

    data = []
    for source_id, row in bucket.items():
        row["source"] = sources.get(source_id or "", "No source")
        row["conversion"] = pct(row["either"], row["total"])
        data.append(row)
    columns = [column("source", "Source")]
    keys = []
    for stage in stages:
        keys.append(f"stg_{stage.id}")
        columns.append(column(f"stg_{stage.id}", stage.name, "number"))
    if stage_totals.get(None):
        keys.append("stg_none")
        columns.append(column("stg_none", "No stage", "number"))
    for row in data:
        for key in keys:
            row.setdefault(key, 0)
    columns += [
        column("converted", "Converted", "number"),
        column("sold", "Sold", "number"),
        column("junk", "Junk", "number"),
        column("total", "Total", "number"),
        column("conversion", "Conversion %", "percent"),
    ]
    totals = None
    if data:
        totals = totals_row(data, [*keys, "converted", "sold", "junk", "total", "either"], "source")
        totals["conversion"] = pct(totals.pop("either"), totals["total"])
    return page_aggregate(
        ctx, data, columns, default_sort="total", totals=totals,
        summary={
            "Leads": totals["total"] if totals else 0,
            "Overall conversion %": totals["conversion"] if totals else None,
            "Conversion means": "converted to customer or sold, as a share of the leads counted",
        },
    )


# --------------------------------------------------------------------------- #
# 6. Funnel
# --------------------------------------------------------------------------- #
def report_funnel(ctx: ReportContext) -> dict:
    data = build_funnel(ctx.db, [*ctx.lead_clauses(use_lead_date=True, stage=False), *_sr_filter(ctx)])
    rows = [
        {
            "stage": item["stage"],
            "funnel_order": item["funnel_order"],
            "reached": item["reached"],
            "recorded": item["recorded"],
            "inferred": item["inferred"],
            "current": item["current"],
            "step_pct": item["step_pct"],
            "overall_pct": item["overall_pct"],
        }
        for item in data["stages"]
    ]
    columns = [
        column("funnel_order", "Order", "number", sortable=False),
        column("stage", "Stage", sortable=False),
        column("reached", "Leads that reached it", "number", sortable=False),
        column("recorded", "Recorded in stage", "number", sortable=False),
        column("inferred", "Skipped (counted as reached)", "number", sortable=False),
        column("current", "In stage now", "number", sortable=False),
        column("step_pct", "Step conversion %", "percent", sortable=False),
        column("overall_pct", "Overall % of first stage", "percent", sortable=False),
    ]
    summary = {
        "Leads counted": data["total_leads"],
        "Reached the funnel": data["in_funnel_leads"],
        "Never entered a funnel stage": data["never_in_funnel"],
    }
    for item in data["outside"]:
        summary[f"Outside the funnel, now in {item['stage']}"] = item["current"]
    result = page_aggregate(ctx, rows, columns, default_sort="funnel_order", default_order="asc", paginate=False, summary=summary)
    # The funnel order is fixed: keep rows in funnel order whatever the caller asked for.
    result["rows"] = rows
    result["chart"] = [{"label": item["stage"], "value": item["reached"]} for item in data["stages"]]
    result["outside"] = data["outside"]
    return result


# --------------------------------------------------------------------------- #
# 7. Team
# --------------------------------------------------------------------------- #
def report_team(ctx: ReportContext) -> dict:
    db = ctx.db
    p = ctx.p
    team_col = CrmLead.team_id
    user_clause = [CrmLead.assigned_sr_id == p.user_id] if p.user_id else []
    lead_rows = db.execute(
        select(
            team_col,
            CrmLead.stage_id,
            func.count(CrmLead.id),
            func.sum(case((CrmLead.status == "active", 1), else_=0)),
            func.sum(case((CrmLead.status == "converted", 1), else_=0)),
            func.sum(case((CrmLead.sold_at.is_not(None), 1), else_=0)),
            func.sum(case((or_(CrmLead.status == "converted", CrmLead.sold_at.is_not(None)), 1), else_=0)),
        )
        .where(*ctx.lead_clauses(use_lead_date=True), *user_clause)
        .group_by(team_col, CrmLead.stage_id)
    ).all()
    activity_rows = db.execute(
        select(CrmTeamMember.team_id, CrmLeadActivity.activity_type, func.count(CrmLeadActivity.id))
        .select_from(CrmLeadActivity)
        .join(CrmTeamMember, CrmTeamMember.user_id == CrmLeadActivity.created_by)
        .join(CrmLead, CrmLead.id == CrmLeadActivity.lead_id)
        .where(
            *ctx.lead_clauses(team=False),
            *ctx.utc_range(CrmLeadActivity.created_at),
            *([CrmLeadActivity.created_by == p.user_id] if p.user_id else []),
            *([CrmTeamMember.team_id == p.team_id] if p.team_id else []),
        )
        .group_by(CrmTeamMember.team_id, CrmLeadActivity.activity_type)
    ).all()
    visit_rows = db.execute(
        select(CrmTeamMember.team_id, func.count(CrmVisit.id))
        .select_from(CrmVisit)
        .join(CrmTeamMember, CrmTeamMember.user_id == CrmVisit.assigned_user_id)
        .join(CrmLead, CrmLead.id == CrmVisit.lead_id)
        .outerjoin(CrmVisitStatus, CrmVisitStatus.id == CrmVisit.visit_status_id)
        .where(
            *ctx.lead_clauses(team=False),
            *ctx.date_range(CrmVisit.visit_date),
            func.coalesce(CrmVisitStatus.name, "Scheduled") != "Cancelled",
            *([CrmVisit.assigned_user_id == p.user_id] if p.user_id else []),
            *([CrmTeamMember.team_id == p.team_id] if p.team_id else []),
        )
        .group_by(CrmTeamMember.team_id)
    ).all()
    member_counts = dict(
        db.execute(select(CrmTeamMember.team_id, func.count(CrmTeamMember.id)).group_by(CrmTeamMember.team_id)).all()
    )

    stage_totals: dict = {}
    for _, stage_id, count, *_r in lead_rows:
        if stage_id:
            stage_totals[stage_id] = stage_totals.get(stage_id, 0) + int(count)
    stages = _stage_columns(db, stage_totals)

    def blank():
        return {"leads": 0, "active": 0, "converted": 0, "sold": 0, "either": 0, "follow_ups": 0, "calls": 0, "visits": 0}

    bucket: dict = {}
    for team_id, stage_id, count, active, converted, sold, either in lead_rows:
        row = bucket.setdefault(team_id, blank())
        row["leads"] += int(count)
        row["active"] += int(active or 0)
        row["converted"] += int(converted or 0)
        row["sold"] += int(sold or 0)
        row["either"] += int(either or 0)
        if stage_id:
            key = f"stg_{stage_id}"
            row[key] = row.get(key, 0) + int(count)
    for team_id, kind, count in activity_rows:
        row = bucket.setdefault(team_id, blank())
        if kind == "call":
            row["calls"] += int(count)
        elif kind in ("follow_up", "task"):
            row["follow_ups"] += int(count)
    for team_id, count in visit_rows:
        bucket.setdefault(team_id, blank())["visits"] += int(count)

    teams_stmt = select(CrmTeam).where(CrmTeam.is_active.is_(True))
    if p.team_id:
        teams_stmt = teams_stmt.where(CrmTeam.id == p.team_id)
    team_names = {team.id: team.name for team in db.scalars(teams_stmt).all()}
    for team_id in team_names:
        bucket.setdefault(team_id, blank())
    if p.team_id:
        bucket = {key: value for key, value in bucket.items() if key == p.team_id}
    data = []
    for team_id, row in bucket.items():
        if team_id is None and not row["leads"]:
            continue
        row["team"] = team_names.get(team_id or "", "No team")
        row["members"] = int(member_counts.get(team_id, 0)) if team_id else None
        row["conversion"] = pct(row["either"], row["leads"])
        for stage in stages:
            row.setdefault(f"stg_{stage.id}", 0)
        data.append(row)
    columns = [
        column("team", "Team"),
        column("members", "Members", "number"),
        column("leads", "Leads", "number"),
        column("active", "Active", "number"),
        column("follow_ups", "Follow-ups", "number"),
        column("calls", "Calls", "number"),
        column("visits", "Visits", "number"),
        column("converted", "Converted", "number"),
        column("sold", "Sold", "number"),
        column("conversion", "Conversion %", "percent"),
        *[column(f"stg_{stage.id}", stage.name, "number") for stage in stages],
    ]
    totals = None
    if data:
        totals = totals_row(
            data,
            ["leads", "active", "follow_ups", "calls", "visits", "converted", "sold", "either", *[f"stg_{s.id}" for s in stages]],
            "team",
        )
        totals["conversion"] = pct(totals.pop("either"), totals["leads"])
    return page_aggregate(
        ctx, data, columns, default_sort="leads", totals=totals,
        summary={"Teams": len(data), "Leads": totals["leads"] if totals else 0},
    )


# --------------------------------------------------------------------------- #
# 8. Interested flat / land
# --------------------------------------------------------------------------- #
def _latest_requirement():
    return latest_per_lead(
        CrmLeadRequirement, [CrmLeadRequirement.created_at.desc(), CrmLeadRequirement.id.desc()]
    )


def _latest_priced_activity():
    return latest_per_lead(
        CrmLeadActivity,
        [CrmLeadActivity.created_at.desc(), CrmLeadActivity.id.desc()],
        or_(CrmLeadActivity.offered_price.is_not(None), CrmLeadActivity.listed_price.is_not(None)),
    )


def report_interested_property(ctx: ReportContext) -> dict:
    db = ctx.db
    p = ctx.p
    req = _latest_requirement()
    priced = _latest_priced_activity()
    lead_project = aliased(CrmProjectLookup)
    req_project = aliased(CrmProjectLookup)
    lead_area = aliased(CrmArea)
    req_area = aliased(CrmArea)
    project_name = func.coalesce(lead_project.name, req_project.name)
    property_type = func.coalesce(req.c.property_type, priced.c.property_type)
    where = ctx.lead_clauses(use_lead_date=True, project=False)
    where.append(or_(CrmLead.project_id.is_not(None), req.c.id.is_not(None)))
    if p.project_id:
        where.append(or_(CrmLead.project_id == p.project_id, req.c.project_id == p.project_id))
    if p.property_type:
        where.append(property_type == p.property_type)
    if p.user_id:
        where.append(CrmLead.assigned_sr_id == p.user_id)
    stmt = (
        select(
            CrmLead.id.label("lead_id"),
            CrmLead.lead_code.label("lead_code"),
            CrmLead.name.label("lead_name"),
            project_name.label("project_name"),
            property_type.label("property_type"),
            req.c.size.label("size"),
            func.coalesce(req_area.name, lead_area.name).label("area_name"),
            CrmPriceRange.name.label("price_range"),
            priced.c.listed_price.label("listed_price"),
            priced.c.offered_price.label("offered_price"),
            CrmLeadStage.name.label("stage_name"),
            User.name.label("sr_name"),
            CrmLead.lead_date.label("lead_date"),
        )
        .select_from(CrmLead)
        .outerjoin(req, req.c.lead_id == CrmLead.id)
        .outerjoin(priced, priced.c.lead_id == CrmLead.id)
        .outerjoin(lead_project, lead_project.id == CrmLead.project_id)
        .outerjoin(req_project, req_project.id == req.c.project_id)
        .outerjoin(lead_area, lead_area.id == CrmLead.area_id)
        .outerjoin(req_area, req_area.id == req.c.area_id)
        .outerjoin(CrmPriceRange, CrmPriceRange.id == req.c.price_range_id)
        .outerjoin(CrmLeadStage, CrmLeadStage.id == CrmLead.stage_id)
        .outerjoin(User, User.id == CrmLead.assigned_sr_id)
        .where(*where)
    )
    sort_map = {
        "lead": CrmLead.lead_code,
        "project": project_name,
        "property_type": property_type,
        "size": req.c.size,
        "area": func.coalesce(req_area.name, lead_area.name),
        "price_range": CrmPriceRange.name,
        "listed_price": priced.c.listed_price,
        "offered_price": priced.c.offered_price,
        "stage": CrmLeadStage.name,
        "assigned": User.name,
        "lead_date": CrmLead.lead_date,
    }
    rows, total, sort, order = page_sql(ctx, stmt, sort_map, "lead_date", tiebreak=CrmLead.id)
    sub = stmt.subquery()
    groups = db.execute(
        select(sub.c.project_name, sub.c.property_type, func.count())
        .group_by(sub.c.project_name, sub.c.property_type)
        .order_by(func.count().desc())
        .limit(8)
    ).all()
    columns = [
        column("lead", "Lead", "lead"),
        column("project", "Interested project"),
        column("property_type", "Property type"),
        column("size", "Size"),
        column("area", "Area"),
        column("price_range", "Price range"),
        column("listed_price", "Listed price", "money"),
        column("offered_price", "Offered price", "money"),
        column("stage", "Stage"),
        column("assigned", "Assigned to"),
        column("lead_date", "Lead date", "date"),
    ]
    data = [
        {
            "lead": lead_label(row.lead_code, row.lead_name),
            "lead_id": row.lead_id,
            "project": row.project_name or "Not recorded",
            "property_type": row.property_type or "Not recorded",
            "size": row.size or "—",
            "area": row.area_name or "—",
            "price_range": row.price_range or "—",
            "listed_price": money(row.listed_price),
            "offered_price": money(row.offered_price),
            "stage": row.stage_name or "—",
            "assigned": row.sr_name or "Unassigned",
            "lead_date": row.lead_date.isoformat() if row.lead_date else None,
        }
        for row in rows
    ]
    summary = {"Leads listed": total}
    for project, kind, count in groups:
        summary[f"{project or 'No project'} · {kind or 'type not recorded'}"] = int(count)
    return {"columns": columns, "rows": data, "total": total, "sort": sort, "order": order, "summary": summary}


# --------------------------------------------------------------------------- #
# 9. Requirements
# --------------------------------------------------------------------------- #
def report_requirements(ctx: ReportContext) -> dict:
    p = ctx.p
    req_project = aliased(CrmProjectLookup)
    creator = aliased(User)
    where = ctx.lead_clauses(project=False, search=False)
    where.extend(ctx.utc_range(CrmLeadRequirement.created_at))
    if p.project_id:
        where.append(or_(CrmLeadRequirement.project_id == p.project_id, CrmLead.project_id == p.project_id))
    if p.property_type:
        where.append(CrmLeadRequirement.property_type == p.property_type)
    if p.user_id:
        where.append(CrmLeadRequirement.created_by == p.user_id)
    if p.search:
        term = f"%{p.search}%"
        where.append(
            or_(
                search_clause(p.search),
                CrmLeadRequirement.description.ilike(term),
                CrmLeadRequirement.pricing_notes.ilike(term),
            )
        )
    stmt = (
        select(
            CrmLeadRequirement.id.label("req_id"),
            CrmLeadRequirement.created_at.label("created_at"),
            CrmLead.id.label("lead_id"),
            CrmLead.lead_code.label("lead_code"),
            CrmLead.name.label("lead_name"),
            func.coalesce(req_project.name, CrmProjectLookup.name).label("project_name"),
            CrmRequirementType.name.label("type_name"),
            CrmLeadRequirement.property_type.label("property_type"),
            CrmLeadRequirement.size.label("size"),
            CrmArea.name.label("area_name"),
            CrmPriceRange.name.label("price_range"),
            CrmLeadRequirement.pricing_notes.label("pricing_notes"),
            CrmLeadRequirement.description.label("description"),
            creator.name.label("creator_name"),
        )
        .select_from(CrmLeadRequirement)
        .join(CrmLead, CrmLead.id == CrmLeadRequirement.lead_id)
        .outerjoin(req_project, req_project.id == CrmLeadRequirement.project_id)
        .outerjoin(CrmProjectLookup, CrmProjectLookup.id == CrmLead.project_id)
        .outerjoin(CrmRequirementType, CrmRequirementType.id == CrmLeadRequirement.requirement_type_id)
        .outerjoin(CrmArea, CrmArea.id == CrmLeadRequirement.area_id)
        .outerjoin(CrmPriceRange, CrmPriceRange.id == CrmLeadRequirement.price_range_id)
        .outerjoin(creator, creator.id == CrmLeadRequirement.created_by)
        .where(*where)
    )
    sort_map = {
        "created_at": CrmLeadRequirement.created_at,
        "lead": CrmLead.lead_code,
        "project": func.coalesce(req_project.name, CrmProjectLookup.name),
        "requirement_type": CrmRequirementType.name,
        "property_type": CrmLeadRequirement.property_type,
        "size": CrmLeadRequirement.size,
        "area": CrmArea.name,
        "price_range": CrmPriceRange.name,
        "added_by": creator.name,
    }
    rows, total, sort, order = page_sql(ctx, stmt, sort_map, "created_at", tiebreak=CrmLeadRequirement.id)
    columns = [
        column("created_at", "Added", "datetime"),
        column("lead", "Lead", "lead"),
        column("project", "Project"),
        column("requirement_type", "Requirement type"),
        column("property_type", "Property type"),
        column("size", "Size"),
        column("area", "Area"),
        column("price_range", "Price range"),
        column("pricing_notes", "Pricing notes", sortable=False),
        column("description", "Description", sortable=False),
        column("added_by", "Added by"),
    ]
    data = [
        {
            "created_at": ctx.local_str(row.created_at),
            "lead": lead_label(row.lead_code, row.lead_name),
            "lead_id": row.lead_id,
            "project": row.project_name or "—",
            "requirement_type": row.type_name or "—",
            "property_type": row.property_type or "—",
            "size": row.size or "—",
            "area": row.area_name or "—",
            "price_range": row.price_range or "—",
            "pricing_notes": row.pricing_notes or "—",
            "description": row.description or "—",
            "added_by": row.creator_name or "—",
        }
        for row in rows
    ]
    return {"columns": columns, "rows": data, "total": total, "sort": sort, "order": order, "summary": {"Requirements": total}}


# --------------------------------------------------------------------------- #
# 10. Sales probability
# --------------------------------------------------------------------------- #
VALUE_BASIS = (
    "Value of a lead = first available of: latest negotiation final price, latest negotiation counter offer, "
    "latest follow-up offered price, latest follow-up listed price, middle of the latest requirement price range. "
    "Expected value = value x stage probability. Leads with none of these count as 0."
)


def report_sales_probability(ctx: ReportContext) -> dict:
    db = ctx.db
    neg = latest_per_lead(CrmDealNegotiation, [CrmDealNegotiation.created_at.desc(), CrmDealNegotiation.id.desc()])
    priced = latest_per_lead(
        CrmLeadActivity,
        [CrmLeadActivity.created_at.desc(), CrmLeadActivity.id.desc()],
        or_(func.coalesce(CrmLeadActivity.offered_price, 0) > 0, func.coalesce(CrmLeadActivity.listed_price, 0) > 0),
    )
    req = latest_per_lead(
        CrmLeadRequirement,
        [CrmLeadRequirement.created_at.desc(), CrmLeadRequirement.id.desc()],
        CrmLeadRequirement.price_range_id.is_not(None),
    )
    midpoint = case(
        (CrmPriceRange.max_amount > 0, (CrmPriceRange.min_amount + CrmPriceRange.max_amount) / 2),
        else_=CrmPriceRange.min_amount,
    )
    value = as_float(
        func.coalesce(
            func.nullif(neg.c.final_price, 0),
            func.nullif(neg.c.counter_offer, 0),
            func.nullif(priced.c.offered_price, 0),
            func.nullif(priced.c.listed_price, 0),
            func.nullif(midpoint, 0),
        )
    )
    probability = func.coalesce(CrmLeadStage.probability, 0)
    rows = db.execute(
        select(
            CrmLeadStage.name,
            probability,
            func.count(CrmLead.id),
            func.sum(case((value.is_not(None), 1), else_=0)),
            func.sum(func.coalesce(value, 0)),
            func.sum(func.coalesce(value, 0) * probability / 100.0),
            func.sum(probability / 100.0),
        )
        .select_from(CrmLead)
        .outerjoin(CrmLeadStage, CrmLeadStage.id == CrmLead.stage_id)
        .outerjoin(neg, neg.c.lead_id == CrmLead.id)
        .outerjoin(priced, priced.c.lead_id == CrmLead.id)
        .outerjoin(req, req.c.lead_id == CrmLead.id)
        .outerjoin(CrmPriceRange, CrmPriceRange.id == req.c.price_range_id)
        .where(*ctx.lead_clauses(use_lead_date=True), *_sr_filter(ctx), CrmLead.status == "active", CrmLead.sold_at.is_(None))
        .group_by(CrmLeadStage.name, probability)
    ).all()
    data = [
        {
            "stage": name or "No stage",
            "probability": int(prob or 0),
            "leads": int(count),
            "with_value": int(with_value or 0),
            "value": round(float(total_value or 0), 2),
            "expected_value": round(float(expected or 0), 2),
            "weighted_leads": round(float(weighted or 0), 2),
        }
        for name, prob, count, with_value, total_value, expected, weighted in rows
    ]
    columns = [
        column("stage", "Stage"),
        column("probability", "Probability %", "number"),
        column("leads", "Open leads", "number"),
        column("with_value", "Leads with a value", "number"),
        column("value", "Value", "money"),
        column("expected_value", "Expected value", "money"),
        column("weighted_leads", "Weighted leads", "number"),
    ]
    totals = totals_row(data, ["leads", "with_value", "value", "expected_value", "weighted_leads"], "stage") if data else None
    return page_aggregate(
        ctx, data, columns, default_sort="probability", totals=totals, limits_note=VALUE_BASIS,
        summary={
            "Open leads": totals["leads"] if totals else 0,
            "Expected value": totals["expected_value"] if totals else 0,
            "Open means": "active leads that are not sold",
        },
    )


# --------------------------------------------------------------------------- #
# 11. Flat / land sale
# --------------------------------------------------------------------------- #
def report_property_sale(ctx: ReportContext) -> dict:
    db = ctx.db
    req = _latest_requirement()
    neg = latest_per_lead(CrmDealNegotiation, [CrmDealNegotiation.created_at.desc(), CrmDealNegotiation.id.desc()])
    lead_project = aliased(CrmProjectLookup)
    req_project = aliased(CrmProjectLookup)
    category = case(
        (CrmLeadStage.name == "Registration & Handover", "registered"),
        (or_(CrmLead.sold_at.is_not(None), CrmLeadStage.name == "Sold"), "sold"),
        (CrmLeadStage.name == "Booking", "booking"),
        (CrmLeadStage.name.in_(["Token", "Token Lead"]), "token"),
        else_=None,
    )
    project_name = func.coalesce(lead_project.name, req_project.name, "No project")
    property_type = func.coalesce(req.c.property_type, "Not recorded")
    amount = as_float(func.coalesce(CrmLead.sold_amount, neg.c.final_price, 0))
    where = ctx.lead_clauses(project=False, stage=True)
    where.extend(ctx.date_range(func.coalesce(CrmLead.sold_date, CrmLead.lead_date)))
    where.append(category.is_not(None))
    if ctx.p.project_id:
        where.append(or_(CrmLead.project_id == ctx.p.project_id, req.c.project_id == ctx.p.project_id))
    if ctx.p.property_type:
        where.append(req.c.property_type == ctx.p.property_type)
    if ctx.p.user_id:
        where.append(CrmLead.assigned_sr_id == ctx.p.user_id)
    rows = db.execute(
        select(project_name, property_type, category, func.count(CrmLead.id), func.sum(amount))
        .select_from(CrmLead)
        .outerjoin(CrmLeadStage, CrmLeadStage.id == CrmLead.stage_id)
        .outerjoin(req, req.c.lead_id == CrmLead.id)
        .outerjoin(neg, neg.c.lead_id == CrmLead.id)
        .outerjoin(lead_project, lead_project.id == CrmLead.project_id)
        .outerjoin(req_project, req_project.id == req.c.project_id)
        .where(*where)
        .group_by(project_name, property_type, category)
    ).all()
    bucket: dict = {}
    for project, kind, cat, count, total in rows:
        row = bucket.setdefault(
            (project, kind),
            {"project": project, "property_type": kind, "token": 0, "booking": 0, "sold": 0, "registered": 0, "sold_amount": 0.0, "pipeline_value": 0.0},
        )
        row[cat] += int(count)
        if cat in ("sold", "registered"):
            row["sold_amount"] += float(total or 0)
        else:
            row["pipeline_value"] += float(total or 0)
    data = []
    for row in bucket.values():
        row["total"] = row["token"] + row["booking"] + row["sold"] + row["registered"]
        row["sold_amount"] = round(row["sold_amount"], 2)
        row["pipeline_value"] = round(row["pipeline_value"], 2)
        data.append(row)
    columns = [
        column("project", "Project"),
        column("property_type", "Property type"),
        column("token", "Token", "number"),
        column("booking", "Booking", "number"),
        column("sold", "Sold", "number"),
        column("registered", "Registered / handed over", "number"),
        column("total", "Total leads", "number"),
        column("sold_amount", "Sold amount", "money"),
        column("pipeline_value", "Token / booking value", "money"),
    ]
    totals = totals_row(data, ["token", "booking", "sold", "registered", "total", "sold_amount", "pipeline_value"], "project") if data else None
    return page_aggregate(
        ctx, data, columns, default_sort="total", totals=totals, limits_note=PROPERTY_LIMIT_NOTE,
        summary={
            "Leads": totals["total"] if totals else 0,
            "Sold amount": totals["sold_amount"] if totals else 0,
            "Amount basis": "amount marked at sale, else the latest negotiation final price",
        },
    )


# --------------------------------------------------------------------------- #
# 12. Missed follow-ups and visits
# --------------------------------------------------------------------------- #
def report_missed(ctx: ReportContext) -> dict:
    db = ctx.db
    p = ctx.p
    now_hm = ctx.now.strftime("%H:%M")
    activity_type = func.coalesce(CrmLead.next_activity_type, "follow_up")
    lead_where = [
        *ctx.lead_clauses(),
        CrmLead.status == "active",
        CrmLead.next_activity_at.is_not(None),
        CrmLead.next_activity_at < ctx.now,
        activity_type != "visit",
        *ctx.local_dt_range(CrmLead.next_activity_at),
        *ctx.user_filter(CrmLead.assigned_sr_id),
    ]
    lead_part = select(
        literal("lead").label("kind"),
        CrmLead.id.label("row_id"),
        CrmLead.id.label("lead_id"),
        CrmLead.lead_code.label("lead_code"),
        CrmLead.name.label("lead_name"),
        CrmLead.mobile.label("mobile"),
        CrmLead.assigned_sr_id.label("user_id"),
        activity_type.label("activity_type"),
        cast(CrmLead.next_activity_at, String).label("due_key"),
    ).where(*lead_where)

    visit_user = func.coalesce(CrmVisit.assigned_user_id, CrmLead.assigned_sr_id)
    visit_where = [
        *ctx.lead_clauses(),
        _effective_status_expr(ctx.today, now_hm) == "Missed",
        *ctx.date_range(CrmVisit.visit_date),
        *ctx.user_filter(visit_user),
    ]
    visit_part = (
        select(
            literal("visit").label("kind"),
            CrmVisit.id.label("row_id"),
            CrmLead.id.label("lead_id"),
            CrmLead.lead_code.label("lead_code"),
            CrmLead.name.label("lead_name"),
            CrmLead.mobile.label("mobile"),
            visit_user.label("user_id"),
            literal("visit").label("activity_type"),
            (cast(CrmVisit.visit_date, String) + literal(" ") + func.coalesce(CrmVisit.visit_time, "00:00")).label("due_key"),
        )
        .select_from(CrmVisit)
        .join(CrmLead, CrmLead.id == CrmVisit.lead_id)
        .outerjoin(CrmVisitStatus, CrmVisitStatus.id == CrmVisit.visit_status_id)
        .where(*visit_where)
    )
    union = union_all(lead_part, visit_part).subquery("missed_rows")
    stmt = select(union, User.name.label("user_name")).select_from(union).outerjoin(User, User.id == union.c.user_id)

    ctx_p = p
    if p.sort == "days":
        # More days overdue means an earlier due time, so flip the direction.
        ctx_p = replace(p, sort="due", order=_flip(p.order))
    work = replace(ctx, p=ctx_p)
    sort_map = {
        "lead": union.c.lead_code,
        "user": User.name,
        "type": union.c.activity_type,
        "due": union.c.due_key,
        "mobile": union.c.mobile,
    }
    rows, total, sort, order = page_sql(
        work, stmt, sort_map, "due", "asc", tiebreak=union.c.row_id
    )
    if p.sort == "days":
        sort, order = "days", p.order

    def parse_due(key: str) -> datetime:
        return datetime.strptime(key[:16].replace("T", " "), "%Y-%m-%d %H:%M")

    data = []
    for row in rows:
        due = parse_due(row.due_key)
        data.append(
            {
                "lead": lead_label(row.lead_code, row.lead_name),
                "lead_id": row.lead_id,
                "user": row.user_name or "Unassigned",
                "type": row.activity_type,
                "due": due.strftime("%Y-%m-%dT%H:%M"),
                "days": max((ctx.today - due.date()).days, 0),
                "mobile": row.mobile,
            }
        )
    by_user = db.execute(
        select(User.name, union.c.kind, func.count())
        .select_from(union)
        .outerjoin(User, User.id == union.c.user_id)
        .group_by(User.name, union.c.kind)
    ).all()
    summary: dict = {"Overdue in total": total}
    kinds = {"lead": 0, "visit": 0}
    people: dict = {}
    for name, kind, count in by_user:
        kinds[kind] += int(count)
        people[name or "Unassigned"] = people.get(name or "Unassigned", 0) + int(count)
    summary["Overdue follow-ups, calls and tasks"] = kinds["lead"]
    summary["Missed visits"] = kinds["visit"]
    for name, count in sorted(people.items(), key=lambda item: -item[1])[:8]:
        summary[f"{name}"] = count
    columns = [
        column("lead", "Lead", "lead"),
        column("user", "Assigned to"),
        column("type", "Activity"),
        column("due", "Was due", "datetime"),
        column("days", "Days overdue", "number"),
        column("mobile", "Mobile"),
    ]
    return {"columns": columns, "rows": data, "total": total, "sort": sort, "order": order, "summary": summary}


# --------------------------------------------------------------------------- #
# 13. Deal negotiation
# --------------------------------------------------------------------------- #
def report_deal_negotiation(ctx: ReportContext) -> dict:
    db = ctx.db
    p = ctx.p
    creator = aliased(User)
    approval_status = func.coalesce(ApprovalRequest.status, CrmDealNegotiation.status)
    where = ctx.lead_clauses(project=False, search=False)
    where.extend(ctx.utc_range(CrmDealNegotiation.created_at))
    if p.project_id:
        where.append(CrmDealNegotiation.project_id == p.project_id)
    if p.user_id:
        where.append(CrmDealNegotiation.created_by == p.user_id)
    if p.status:
        where.append(approval_status == p.status)
    if p.search:
        term = f"%{p.search}%"
        where.append(or_(search_clause(p.search), CrmDealNegotiation.property_description.ilike(term)))
    stmt = (
        select(
            CrmDealNegotiation.id.label("neg_id"),
            CrmDealNegotiation.created_at.label("created_at"),
            CrmLead.id.label("lead_id"),
            CrmLead.lead_code.label("lead_code"),
            CrmLead.name.label("lead_name"),
            CrmDealNegotiation.round_number.label("round_number"),
            CrmProjectLookup.name.label("project_name"),
            CrmDealNegotiation.property_description.label("unit"),
            CrmDealNegotiation.listed_price.label("listed_price"),
            CrmDealNegotiation.client_offer.label("client_offer"),
            CrmDealNegotiation.counter_offer.label("counter_offer"),
            CrmDealNegotiation.final_price.label("final_price"),
            approval_status.label("status"),
            ApprovalRequest.current_layer.label("current_layer"),
            ApprovalRequest.total_layers.label("total_layers"),
            creator.name.label("creator_name"),
        )
        .select_from(CrmDealNegotiation)
        .join(CrmLead, CrmLead.id == CrmDealNegotiation.lead_id)
        .outerjoin(ApprovalRequest, ApprovalRequest.id == CrmDealNegotiation.approval_request_id)
        .outerjoin(CrmProjectLookup, CrmProjectLookup.id == CrmDealNegotiation.project_id)
        .outerjoin(creator, creator.id == CrmDealNegotiation.created_by)
        .where(*where)
    )
    sort_map = {
        "created_at": CrmDealNegotiation.created_at,
        "lead": CrmLead.lead_code,
        "round": CrmDealNegotiation.round_number,
        "project": CrmProjectLookup.name,
        "listed_price": CrmDealNegotiation.listed_price,
        "client_offer": CrmDealNegotiation.client_offer,
        "counter_offer": CrmDealNegotiation.counter_offer,
        "final_price": CrmDealNegotiation.final_price,
        "status": approval_status,
        "created_by": creator.name,
    }
    rows, total, sort, order = page_sql(ctx, stmt, sort_map, "created_at", tiebreak=CrmDealNegotiation.id)
    sub = stmt.subquery()
    status_counts = dict(db.execute(select(sub.c.status, func.count()).group_by(sub.c.status)).all())
    data = []
    for row in rows:
        listed = num(row.listed_price)
        final = num(row.final_price)
        discount = round((listed - final) / listed * 100, 1) if listed and row.final_price is not None else None
        step = (
            f"Step {row.current_layer} of {row.total_layers}"
            if row.status == "pending" and row.total_layers
            else None
        )
        data.append(
            {
                "created_at": ctx.local_str(row.created_at),
                "lead": lead_label(row.lead_code, row.lead_name),
                "lead_id": row.lead_id,
                "round": row.round_number,
                "project": row.project_name or "—",
                "unit": row.unit or "—",
                "listed_price": money(row.listed_price),
                "client_offer": money(row.client_offer),
                "counter_offer": money(row.counter_offer),
                "final_price": money(row.final_price),
                "discount": discount,
                "status": (row.status or "pending").title() + (f" ({step})" if step else ""),
                "created_by": row.creator_name or "—",
            }
        )
    columns = [
        column("created_at", "Date", "datetime"),
        column("lead", "Lead", "lead"),
        column("round", "Round", "number"),
        column("project", "Project"),
        column("unit", "Unit", sortable=False),
        column("listed_price", "Listed price", "money"),
        column("client_offer", "Client offer", "money"),
        column("counter_offer", "Counter offer", "money"),
        column("final_price", "Final price", "money"),
        column("discount", "Discount %", "percent", sortable=False),
        column("status", "Approval status"),
        column("created_by", "Created by"),
    ]
    summary = {"Negotiation rounds": total}
    for status, count in status_counts.items():
        summary[(status or "pending").title()] = int(count)
    return {"columns": columns, "rows": data, "total": total, "sort": sort, "order": order, "summary": summary}


# --------------------------------------------------------------------------- #
# 14 / 15. Call log
# --------------------------------------------------------------------------- #
def _call_where(ctx: ReportContext) -> list:
    p = ctx.p
    where = [ctx.call_scope(), *ctx.utc_range(CrmCallLog.call_time), *ctx.user_filter(CrmCallLog.user_id)]
    if ctx.has_lead_filters():
        where.append(CrmCallLog.lead_id.in_(select(CrmLead.id).where(*ctx.lead_clauses(team=False, search=False))))
    if p.search:
        term = f"%{p.search}%"
        where.append(
            or_(
                CrmCallLog.phone.ilike(term),
                CrmCallLog.notes.ilike(term),
                CrmCallLog.lead_id.in_(select(CrmLead.id).where(search_clause(p.search))),
            )
        )
    return where


def report_call_log(ctx: ReportContext) -> dict:
    db = ctx.db
    type_sum = lambda kind: func.sum(case((CrmCallLog.call_type == kind, 1), else_=0))  # noqa: E731
    rows = db.execute(
        select(
            CrmCallLog.user_id,
            func.count(CrmCallLog.id),
            type_sum("outgoing"),
            type_sum("incoming"),
            type_sum("missed"),
            func.sum(case((and_(CrmCallLog.call_type != "missed", CrmCallLog.duration_seconds > 0), 1), else_=0)),
            func.sum(CrmCallLog.duration_seconds),
            func.count(func.distinct(CrmCallLog.lead_id)),
        )
        .where(*_call_where(ctx))
        .group_by(CrmCallLog.user_id)
    ).all()
    names = user_names(db, [row[0] for row in rows])
    data = []
    for user_id, count, outgoing, incoming, missed, connected, seconds, leads in rows:
        count = int(count)
        seconds = int(seconds or 0)
        data.append(
            {
                "user": _person(names.get(user_id or "")),
                "calls": count,
                "outgoing": int(outgoing or 0),
                "incoming": int(incoming or 0),
                "missed": int(missed or 0),
                "connected": int(connected or 0),
                "not_connected": count - int(connected or 0),
                "total_seconds": seconds,
                "avg_seconds": round(seconds / count) if count else 0,
                "leads": int(leads),
            }
        )
    columns = [
        column("user", "User"),
        column("calls", "Calls", "number"),
        column("outgoing", "Outgoing", "number"),
        column("incoming", "Incoming", "number"),
        column("missed", "Missed", "number"),
        column("connected", "Connected", "number"),
        column("not_connected", "Not connected", "number"),
        column("total_seconds", "Total duration (sec)", "number"),
        column("avg_seconds", "Average duration (sec)", "number"),
        column("leads", "Different leads called", "number"),
    ]
    totals = None
    if data:
        totals = totals_row(data, ["calls", "outgoing", "incoming", "missed", "connected", "not_connected", "total_seconds"], "user")
        totals["avg_seconds"] = round(totals["total_seconds"] / totals["calls"]) if totals["calls"] else 0
        totals["leads"] = None
    return page_aggregate(
        ctx, data, columns, default_sort="calls", totals=totals,
        summary={"Calls": totals["calls"] if totals else 0, "Users": len(data)},
    )


def report_call_log_details(ctx: ReportContext) -> dict:
    stmt = (
        select(
            CrmCallLog.id.label("call_id"),
            CrmCallLog.call_time.label("call_time"),
            User.name.label("user_name"),
            CrmLead.id.label("lead_id"),
            CrmLead.lead_code.label("lead_code"),
            CrmLead.name.label("lead_name"),
            CrmCallLog.phone.label("phone"),
            CrmCallLog.call_type.label("call_type"),
            CrmCallLog.duration_seconds.label("duration"),
            CrmCommunicationStatus.name.label("status_name"),
            CrmCallLog.notes.label("notes"),
            CrmCallLog.source.label("source"),
            CrmCallLog.device_call_id.label("device_call_id"),
        )
        .select_from(CrmCallLog)
        .outerjoin(CrmLead, CrmLead.id == CrmCallLog.lead_id)
        .outerjoin(User, User.id == CrmCallLog.user_id)
        .outerjoin(CrmCommunicationStatus, CrmCommunicationStatus.id == CrmCallLog.communication_status_id)
        .where(*_call_where(ctx))
    )
    sort_map = {
        "time": CrmCallLog.call_time,
        "user": User.name,
        "lead": CrmLead.lead_code,
        "phone": CrmCallLog.phone,
        "type": CrmCallLog.call_type,
        "duration": CrmCallLog.duration_seconds,
        "status": CrmCommunicationStatus.name,
        "source": CrmCallLog.source,
    }
    rows, total, sort, order = page_sql(ctx, stmt, sort_map, "time", tiebreak=CrmCallLog.id)
    columns = [
        column("time", "Time", "datetime"),
        column("user", "User"),
        column("lead", "Lead", "lead"),
        column("phone", "Phone"),
        column("type", "Type"),
        column("duration", "Duration (sec)", "number"),
        column("result", "Result", sortable=False),
        column("status", "Communication status"),
        column("notes", "Notes", sortable=False),
        column("source", "Source"),
        column("device_call_id", "Device call id", sortable=False),
    ]
    data = [
        {
            "time": ctx.local_str(row.call_time),
            "user": _person(row.user_name),
            "lead": lead_label(row.lead_code, row.lead_name) if row.lead_id else "Not linked to a lead",
            "lead_id": row.lead_id,
            "phone": row.phone or "—",
            "type": row.call_type,
            "duration": row.duration,
            "result": "Connected" if row.call_type != "missed" and (row.duration or 0) > 0 else "Not connected",
            "status": row.status_name or "—",
            "notes": row.notes or "—",
            "source": "Phone app" if row.source == "app" else row.source,
            "device_call_id": row.device_call_id or "—",
        }
        for row in rows
    ]
    return {"columns": columns, "rows": data, "total": total, "sort": sort, "order": order, "summary": {"Calls": total}}


# --------------------------------------------------------------------------- #
# Registry
# --------------------------------------------------------------------------- #
REPORTS: dict[str, dict] = {
    "call": {
        "title": "Call Report",
        "description": "How many calls and follow-ups each user logged, split by communication status.",
        "handler": report_call,
    },
    "call-details": {
        "title": "Call Details Report",
        "description": "Every call and follow-up entry, one row each, with comment and next step.",
        "handler": report_call_details,
    },
    "user-wise": {
        "title": "User Wise Report",
        "description": "Leads, calls, follow-ups, visits, converted, sold and untouched leads per user.",
        "handler": report_user_wise,
        "limits_note": "Leads and untouched count leads created in the date range. Converted and sold count conversions and sales dated in the date range. Calls, follow-ups and visits count work done in the date range.",
    },
    "user-activity": {
        "title": "User Activity Report",
        "description": "Follow-ups, calls, tasks and visits per user, or per user per day.",
        "handler": report_user_activity,
    },
    "source-wise": {
        "title": "Source Wise Report",
        "description": "Leads by source and stage, with converted, sold, junk and conversion %.",
        "handler": report_source_wise,
    },
    "funnel": {
        "title": "Funnel Report",
        "description": "How many leads reached each sales stage, with step-by-step conversion.",
        "handler": report_funnel,
    },
    "team": {
        "title": "Team Report",
        "description": "Each team's leads, activity, stages and conversion.",
        "handler": report_team,
    },
    "interested-property": {
        "title": "Interested Flat / Land Report",
        "description": "Which project, property type, size and area each lead is interested in.",
        "handler": report_interested_property,
        "limits_note": "Property inventory arrives in a later phase; data comes from lead requirements and follow-up pricing.",
    },
    "requirements": {
        "title": "Requirements Report",
        "description": "Every requirement recorded on leads: type, project, size, area and price range.",
        "handler": report_requirements,
    },
    "sales-probability": {
        "title": "Sales Probability Report",
        "description": "Open leads weighted by stage probability, with expected deal value.",
        "handler": report_sales_probability,
    },
    "property-sale": {
        "title": "Flat / Land Sale Report",
        "description": "Token, booking, sold and registered leads by project and property type.",
        "handler": report_property_sale,
    },
    "missed": {
        "title": "Missed Follow-up / Visit Report",
        "description": "Overdue follow-ups and missed visits, with days overdue and who owns them.",
        "handler": report_missed,
    },
    "deal-negotiation": {
        "title": "Deal Negotiation Report",
        "description": "Negotiation rounds, offers, final price and approval state.",
        "handler": report_deal_negotiation,
    },
    "call-log": {
        "title": "Call Log Report",
        "description": "Call volume and talk time per user from the call log.",
        "handler": report_call_log,
    },
    "call-log-details": {
        "title": "Call Log Details Report",
        "description": "Every call in the call log, including calls not linked to a lead.",
        "handler": report_call_log_details,
    },
}

Handler = Callable[[ReportContext], dict]
