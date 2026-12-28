"""Shared building blocks for the CRM reports.

Rules every report follows:

* Visibility comes from ``scoped_lead_ids`` (deleted leads are always excluded).
* Junk leads are excluded unless the caller asks (``include_junk``).
* The date range is applied to the column that belongs to the report (activity date,
  visit date, call time, lead date ...). UTC columns use ``utc_bounds_for_local_dates``.
* Counting and grouping happen in SQL. Only the small *aggregated* result set is sorted
  and paged in Python; detail reports sort and page in SQL.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import Float, and_, cast, func, or_, select
from sqlalchemy.orm import Session

from app.api.v1.crm.common import GROUP as CRM_GROUP
from app.api.v1.crm.common import lead_in_team, scope_info, scoped_lead_ids, search_clause
from app.api.v1.crm.reports.params import ReportParams
from app.core.clock import company_tz, local_now, utc_bounds_for_local_dates
from app.core.permissions import can_view_all
from app.models import CrmCallLog, CrmLead, CrmTeamMember, User


@dataclass
class ReportContext:
    db: Session
    user: User
    p: ReportParams
    tz: Any = field(init=False)
    now: datetime = field(init=False)
    today: date = field(init=False)
    scope: dict = field(init=False)
    sees_all: bool = field(init=False)

    def __post_init__(self) -> None:
        self.tz = company_tz(self.db)
        self.now = local_now(self.db)
        self.today = self.now.date()
        self.scope = scope_info(self.db, self.user)
        self.sees_all = can_view_all(self.db, self.user, CRM_GROUP)

    # ------------------------------------------------------------------ dates
    def utc_range(self, column: Any) -> list:
        """Filter a UTC timestamp column (created_at, call_time) by the local date range."""
        start, end = utc_bounds_for_local_dates(self.db, self.p.date_from, self.p.date_to)
        clauses = []
        if start is not None:
            clauses.append(column >= start)
        if end is not None:
            clauses.append(column < end)
        return clauses

    def date_range(self, column: Any) -> list:
        """Filter a plain DATE column (lead_date, visit_date, sold_date)."""
        clauses = []
        if self.p.date_from:
            clauses.append(column >= self.p.date_from)
        if self.p.date_to:
            clauses.append(column <= self.p.date_to)
        return clauses

    def local_dt_range(self, column: Any) -> list:
        """Filter a naive company-local datetime column (next_activity_at ...)."""
        clauses = []
        if self.p.date_from:
            clauses.append(column >= datetime.combine(self.p.date_from, time.min))
        if self.p.date_to:
            clauses.append(column < datetime.combine(self.p.date_to + timedelta(days=1), time.min))
        return clauses

    def local_str(self, value: datetime | None) -> str | None:
        """UTC (naive) datetime -> company-local ISO text ``YYYY-MM-DDTHH:MM``."""
        if value is None:
            return None
        local = value.replace(tzinfo=timezone.utc).astimezone(self.tz).replace(tzinfo=None)
        return local.strftime("%Y-%m-%dT%H:%M")

    # ------------------------------------------------------------------ leads
    def lead_clauses(
        self,
        *,
        use_lead_date: bool = False,
        team: bool = True,
        stage: bool = True,
        junk: str = "auto",
        search: bool = True,
        project: bool = True,
    ) -> list:
        """Filters on ``CrmLead``. ``junk``: auto (honour include_junk) | only | all."""
        p = self.p
        clauses: list = [CrmLead.id.in_(scoped_lead_ids(self.db, self.user))]
        if junk == "only":
            clauses.append(CrmLead.status == "junk")
        elif junk == "auto" and not p.include_junk:
            clauses.append(CrmLead.status != "junk")
        if use_lead_date:
            clauses.extend(self.date_range(CrmLead.lead_date))
        if team and p.team_id:
            clauses.append(lead_in_team(p.team_id))
        if p.source_id:
            clauses.append(CrmLead.lead_source_id == p.source_id)
        if stage and p.stage_id:
            clauses.append(
                CrmLead.stage_id.is_(None) if p.stage_id == "none" else CrmLead.stage_id == p.stage_id
            )
        if project and p.project_id:
            clauses.append(CrmLead.project_id == p.project_id)
        if search:
            clause = search_clause(p.search)
            if clause is not None:
                clauses.append(clause)
        return clauses

    def team_user_ids(self):
        """Sub-select of the users in the chosen team (None when no team filter)."""
        if not self.p.team_id:
            return None
        return select(CrmTeamMember.user_id).where(CrmTeamMember.team_id == self.p.team_id)

    def user_filter(self, column: Any) -> list:
        """user_id / team_id filters for reports that are keyed by a person."""
        clauses = []
        if self.p.user_id:
            clauses.append(column == self.p.user_id)
        members = self.team_user_ids()
        if members is not None:
            clauses.append(column.in_(members))
        return clauses

    # ------------------------------------------------------------- call logs
    def call_scope(self) -> Any:
        """Call logs of visible leads, plus lead-less calls the user made (all, for view-all)."""
        lead_ids = scoped_lead_ids(self.db, self.user)
        if not self.p.include_junk:
            lead_ids = lead_ids.where(CrmLead.status != "junk")
        no_lead = CrmCallLog.lead_id.is_(None)
        if not self.sees_all:
            no_lead = and_(no_lead, CrmCallLog.user_id == self.user.id)
        return or_(CrmCallLog.lead_id.in_(lead_ids), no_lead)

    def has_lead_filters(self) -> bool:
        p = self.p
        return bool(p.source_id or p.stage_id or p.project_id)


def local_date_expr(db: Session, column: Any):
    """SQL expression: the company-local calendar date of a UTC timestamp column."""
    tz = company_tz(db)
    dialect = db.get_bind().dialect.name
    if dialect == "sqlite":
        offset = tz.utcoffset(datetime.now(timezone.utc).astimezone(tz).replace(tzinfo=None)) or timedelta(0)
        seconds = int(offset.total_seconds())
        return func.date(column, f"{seconds:+d} seconds")
    name = getattr(tz, "key", "UTC")
    return func.date(func.timezone(name, func.timezone("UTC", column)))


def latest_per_lead(model: Any, order_by: list, *where: Any):
    """Sub-query with the single newest row of ``model`` per lead (row_number window)."""
    rank = func.row_number().over(partition_by=model.lead_id, order_by=order_by).label("rn")
    inner = select(model, rank).where(*where).subquery()
    return select(inner).where(inner.c.rn == 1).subquery()


def num(value: Any) -> float:
    return float(value) if value is not None else 0.0


def money(value: Any) -> float | None:
    return round(float(value), 2) if value is not None else None


def pct(numerator: float, denominator: float) -> float | None:
    return round(numerator / denominator * 100, 1) if denominator else None


def lead_label(code: str | None, name: str | None) -> str:
    if not code and not name:
        return "—"
    return f"{code} · {name}" if code and name else (code or name or "—")


def as_float(expression: Any):
    return cast(expression, Float)


# --------------------------------------------------------------------------- #
# Results
# --------------------------------------------------------------------------- #
def column(key: str, label: str, kind: str = "text", sortable: bool = True) -> dict:
    return {"key": key, "label": label, "type": kind, "sortable": sortable}


def _sort_key(key: str) -> Callable[[dict], tuple]:
    def getter(row: dict) -> tuple:
        value = row.get(key)
        if value is None:
            return (1, 0, "")
        if isinstance(value, (int, float)):
            return (0, float(value), "")
        return (0, 0, str(value).lower())

    return getter


def page_aggregate(
    ctx: ReportContext,
    rows: list[dict],
    columns: list[dict],
    *,
    default_sort: str,
    default_order: str = "desc",
    totals: dict | None = None,
    summary: dict | None = None,
    paginate: bool = True,
    **extra: Any,
) -> dict:
    """Sort (whitelisted keys) and page an already-aggregated result set."""
    allowed = {item["key"] for item in columns if item.get("sortable", True)}
    sort = ctx.p.sort if ctx.p.sort in allowed else default_sort
    order = ctx.p.order if ctx.p.sort in allowed else default_order
    ordered = sorted(rows, key=_sort_key(sort), reverse=(order == "desc"))
    # Stable tiebreak so equal values keep a predictable order between pages.
    total = len(ordered)
    if paginate:
        start = (ctx.p.page - 1) * ctx.p.page_size
        page_rows = ordered[start : start + ctx.p.page_size]
        page_size = ctx.p.page_size
    else:
        page_rows = ordered
        page_size = max(total, 1)
    return {
        "columns": columns,
        "rows": page_rows,
        "total": total,
        "totals": totals,
        "summary": summary or {},
        "sort": sort,
        "order": order,
        "page_size": page_size,
        **extra,
    }


def page_sql(
    ctx: ReportContext,
    stmt: Any,
    sort_map: dict[str, Any],
    default_sort: str,
    default_order: str = "desc",
    tiebreak: Any = None,
) -> tuple[list, int, str, str]:
    """Count, sort by a whitelisted column and page a detail query. Returns rows, total, sort, order."""
    from app.api.utils import count_query

    sort = ctx.p.sort if ctx.p.sort in sort_map else default_sort
    order = ctx.p.order if ctx.p.sort in sort_map else default_order
    expression = sort_map[sort]
    ordering = [expression.desc() if order == "desc" else expression.asc()]
    if tiebreak is not None:
        ordering.append(tiebreak)
    total = count_query(ctx.db, stmt)
    rows = ctx.db.execute(
        stmt.order_by(*ordering)
        .offset((ctx.p.page - 1) * ctx.p.page_size)
        .limit(ctx.p.page_size)
    ).all()
    return rows, total, sort, order


def totals_row(rows: list[dict], keys: list[str], label_key: str, label: str = "Total") -> dict:
    row: dict = {label_key: label}
    for key in keys:
        row[key] = round(sum(num(item.get(key)) for item in rows), 2)
        if all(float(item.get(key) or 0).is_integer() for item in rows):
            row[key] = int(row[key])
    return row
