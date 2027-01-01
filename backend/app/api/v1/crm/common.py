from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.clock import local_today
from app.core.errors import AppError, not_found
from app.core.permissions import can_view_all, get_permissions
from app.schemas.core import clean_bd_mobile
from app.schemas.crm import LeadFilters
from app.models import (
    CrmArea,
    CrmCampaign,
    CrmCustomer,
    CrmLead,
    CrmLeadCategory,
    CrmLeadSource,
    CrmLeadStage,
    CrmLeadStageHistory,
    CrmProfession,
    CrmProjectLookup,
    CrmTeam,
    CrmTeamMember,
    User,
)

GROUP = "crm"


def money(value: Decimal | float | None) -> float | None:
    return float(value) if value is not None else None


def lead_team_ids(db: Session, user: User) -> list[str]:
    """Active teams this user leads. Data-driven: the role slug does not matter."""
    return list(
        db.scalars(
            select(CrmTeam.id).where(
                CrmTeam.leader_user_id == user.id, CrmTeam.is_active.is_(True)
            )
        ).all()
    )


def team_member_ids(db: Session, team_ids: list[str]) -> list[str]:
    if not team_ids:
        return []
    return list(
        db.scalars(select(CrmTeamMember.user_id).where(CrmTeamMember.team_id.in_(team_ids))).all()
    )


def lead_in_team(team_id: str) -> Any:
    """Leads of a group: tagged with it, or with an SR / CR who is in it (groups overlap: a G.L's group
    holds the C.O and T.L groups below it)."""
    members = select(CrmTeamMember.user_id).where(CrmTeamMember.team_id == team_id)
    return or_(CrmLead.team_id == team_id, CrmLead.assigned_sr_id.in_(members), CrmLead.assigned_cr_id.in_(members))


def lead_scope(stmt: Any, db: Session, user: User) -> Any:
    """Server-side visibility, the same for every role.

    * ``view_all`` on the CRM group: every lead.
    * Otherwise: leads where the user is the assigned SR or CR, plus leads the
      user created that nobody has been assigned to yet.
    * Plus, when the user is a G.L, C.O or T.L: the leads of everyone below them
      (their automatic group, see ``app/services/sales_chain.py``).
    """
    if can_view_all(db, user, GROUP):
        return stmt
    conditions = [
        CrmLead.assigned_sr_id == user.id,
        CrmLead.assigned_cr_id == user.id,
        and_(
            CrmLead.created_by == user.id,
            CrmLead.assigned_sr_id.is_(None),
            CrmLead.assigned_cr_id.is_(None),
        ),
    ]
    team_ids = lead_team_ids(db, user)
    if team_ids:
        member_ids = team_member_ids(db, team_ids)
        conditions.append(CrmLead.team_id.in_(team_ids))
        if member_ids:
            conditions.append(CrmLead.assigned_sr_id.in_(member_ids))
            conditions.append(CrmLead.assigned_cr_id.in_(member_ids))
    return stmt.where(or_(*conditions))


def scoped_lead_ids(db: Session, user: User, *, include_deleted: bool = False):
    """Sub-select of lead ids the user may see (deleted leads excluded by default)."""
    stmt = lead_scope(select(CrmLead.id), db, user)
    if not include_deleted:
        stmt = stmt.where(CrmLead.is_deleted.is_(False))
    return stmt


def can_reassign_leads(db: Session, user: User) -> bool:
    """Only managers move leads between people: CRM view-all users and G.L / C.O / T.L (group leaders)."""
    return can_view_all(db, user, GROUP) or bool(lead_team_ids(db, user))


def require_reassign(db: Session, user: User) -> None:
    if not can_reassign_leads(db, user):
        raise AppError(
            403,
            "Only a G.L, C.O, T.L or an admin can assign or transfer leads.",
            "reassign_not_allowed",
        )


def scope_info(db: Session, user: User) -> dict:
    """Describe the user's visibility for UI labels and report headers."""
    if can_view_all(db, user, GROUP):
        return {"scope": "all", "code": "all", "label": "All leads", "team_ids": []}
    team_ids = lead_team_ids(db, user)
    if team_ids:
        return {
            "scope": "team",
            "code": "team",
            "label": "Your team's leads and your own",
            "team_ids": team_ids,
        }
    return {"scope": "own", "code": "own", "label": "Your assigned leads", "team_ids": []}


def get_lead(db: Session, user: User, lead_id: str, *, include_deleted: bool = False) -> CrmLead:
    stmt = select(CrmLead).where(CrmLead.id == lead_id)
    if not include_deleted:
        stmt = stmt.where(CrmLead.is_deleted.is_(False))
    stmt = lead_scope(stmt, db, user)
    lead = db.scalar(stmt)
    if lead is None:
        # A guessed ID outside the scope is reported as not found on purpose.
        raise not_found("Lead")
    return lead


def stage_name(db: Session, stage_id: str | None) -> str | None:
    if not stage_id:
        return None
    stage = db.get(CrmLeadStage, stage_id)
    return stage.name if stage else None


def is_new_assignment_stage(db: Session, stage_id: str | None) -> bool:
    name = stage_name(db, stage_id)
    return bool(name and name.strip().lower() == "new assignment")


def new_assignment_stage_id(db: Session) -> str:
    """Id of the lead stage named New Assignment; 404 when it is missing or renamed."""
    stage_id = db.scalar(
        select(CrmLeadStage.id)
        .where(func.lower(func.trim(CrmLeadStage.name)) == "new assignment")
        .order_by(CrmLeadStage.is_active.desc(), CrmLeadStage.sort_order)
        .limit(1)
    )
    if not stage_id:
        raise not_found("New Assignment stage")
    return stage_id


def assignee_lead_summaries(db: Session, user: User, leads: list[CrmLead]) -> dict[str, list[dict]]:
    """All visible leads assigned to each employee found on ``leads``, keyed by user id."""
    ids = sorted(
        {
            user_id
            for lead in leads
            for user_id in (lead.assigned_sr_id, lead.assigned_cr_id)
            if user_id
        }
    )
    if not ids:
        return {}
    stages = {row.id: row.name for row in db.scalars(select(CrmLeadStage)).all()}
    stmt = lead_scope(
        select(CrmLead).where(
            or_(CrmLead.assigned_sr_id.in_(ids), CrmLead.assigned_cr_id.in_(ids)),
            CrmLead.is_deleted.is_(False),
            CrmLead.status != "junk",
        ),
        db,
        user,
    ).order_by(CrmLead.created_at.desc(), CrmLead.id)
    result: dict[str, list[dict]] = {user_id: [] for user_id in ids}
    for row in db.scalars(stmt).all():
        summary = {
            "id": row.id,
            "lead_code": row.lead_code,
            "name": row.name,
            "mobile": row.mobile,
            "stage_id": row.stage_id,
            "stage_name": stages.get(row.stage_id or ""),
            "status": row.status,
            "next_activity_at": row.next_activity_at.isoformat() if row.next_activity_at else None,
        }
        for user_id in {row.assigned_sr_id, row.assigned_cr_id}:
            if user_id and user_id in result:
                result[user_id].append(summary)
    return result


def user_names(db: Session, ids: list[str | None]) -> dict[str, str]:
    wanted = {value for value in ids if value}
    if not wanted:
        return {}
    rows = db.scalars(select(User).where(User.id.in_(wanted))).all()
    return {row.id: row.name for row in rows}


def user_profiles(db: Session, ids: list[str | None]) -> dict[str, dict[str, str | None]]:
    """Names plus the linked employee's Job ID and mobile, in one query."""
    wanted = {value for value in ids if value}
    if not wanted:
        return {}
    rows = db.scalars(
        select(User).options(selectinload(User.employee)).where(User.id.in_(wanted))
    ).all()
    return {
        row.id: {
            "name": row.name,
            "job_id": row.employee.employee_code if row.employee else None,
            "phone": try_clean_mobile(row.employee.phone) if row.employee else None,
        }
        for row in rows
    }


def employee_phone_for_user(user: User) -> str | None:
    """The employee's valid mobile number, or None when the employee has none."""
    employee = user.employee
    return try_clean_mobile(employee.phone) if employee else None


def named_map(db: Session, model: Any, ids: list[str | None]) -> dict[str, str]:
    wanted = {value for value in ids if value}
    if not wanted:
        return {}
    rows = db.scalars(select(model).where(model.id.in_(wanted))).all()
    return {row.id: row.name for row in rows}


def team_for_user(db: Session, user_id: str | None) -> str | None:
    from app.services.sales_chain import group_for_user

    return group_for_user(db, user_id)


def record_stage_change(
    db: Session,
    lead: CrmLead,
    to_stage_id: str | None,
    user_id: str | None,
    reason: str,
    note: str | None = None,
) -> bool:
    if not to_stage_id or lead.stage_id == to_stage_id:
        return False
    db.add(
        CrmLeadStageHistory(
            lead_id=lead.id,
            from_stage_id=lead.stage_id,
            to_stage_id=to_stage_id,
            changed_by=user_id,
            reason=reason,
            note=note,
        )
    )
    lead.stage_id = to_stage_id
    lead.updated_by = user_id
    return True


def team_for_lead(db: Session, lead: CrmLead) -> str | None:
    """A lead's team comes from its SR first, then from its CR."""
    return team_for_user(db, lead.assigned_sr_id) or team_for_user(db, lead.assigned_cr_id)


def record_assignment(
    db: Session,
    lead: CrmLead,
    from_user_id: str | None,
    to_user_id: str | None,
    kind: str,
    user_id: str | None,
    note: str | None = None,
    role: str = "sr",
) -> None:
    """Add a row to the lead's assignment history. ``role`` is ``sr`` or ``cr``."""
    from app.models import CrmLeadAssignment

    db.add(
        CrmLeadAssignment(
            lead_id=lead.id,
            from_user_id=from_user_id,
            to_user_id=to_user_id,
            assignment_type=kind,
            assignment_role=role,
            note=note,
            created_by=user_id,
        )
    )


def require_assignable_user(
    db: Session, user_id: str | None, label: str = "user", *, require_phone: bool = True
) -> User | None:
    """An active CRM user; assigning leads also needs the employee mobile number."""
    if not user_id:
        return None
    target = db.get(User, user_id)
    if target is None or target.status != "active":
        raise AppError(422, f"Please choose an active {label}.", "invalid_user")
    flags = get_permissions(db, target.role_id).get("crm") or {}
    if not (flags.get("view") or flags.get("view_all")):
        raise AppError(422, f"{target.name} does not have CRM access, so cannot be chosen.", "invalid_user")
    if require_phone and employee_phone_for_user(target) is None:
        raise AppError(
            422,
            f"Add a mobile number for {target.name} in Employees before assigning leads.",
            "employee_phone_required",
        )
    return target


def decorate_lead(db: Session, lead: CrmLead) -> dict:
    return decorate_leads(db, [lead])[0]


def decorate_leads(db: Session, leads: list[CrmLead]) -> list[dict]:
    """Serialise leads with every display name loaded in one query per lookup (no N+1)."""
    if not leads:
        return []
    profiles = user_profiles(
        db,
        [
            value
            for lead in leads
            for value in (lead.assigned_sr_id, lead.assigned_cr_id, lead.created_by, lead.junked_by, lead.sold_by)
        ],
    )
    user_map = {user_id: profile["name"] for user_id, profile in profiles.items()}
    stages = {
        row.id: row
        for row in db.scalars(
            select(CrmLeadStage).where(CrmLeadStage.id.in_({l.stage_id for l in leads if l.stage_id}))
        ).all()
    }
    team_map = named_map(db, CrmTeam, [lead.team_id for lead in leads])
    source_map = named_map(db, CrmLeadSource, [lead.lead_source_id for lead in leads])
    category_map = named_map(db, CrmLeadCategory, [lead.lead_category_id for lead in leads])
    project_map = named_map(db, CrmProjectLookup, [lead.project_id for lead in leads])
    area_map = named_map(db, CrmArea, [lead.area_id for lead in leads])
    profession_map = named_map(db, CrmProfession, [lead.profession_id for lead in leads])
    campaign_map = named_map(db, CrmCampaign, [lead.campaign_id for lead in leads])
    result = []
    for lead in leads:
        stage = stages.get(lead.stage_id or "")
        result.append(
            {
                "id": lead.id,
                "lead_code": lead.lead_code,
                "lead_date": lead.lead_date.isoformat() if lead.lead_date else None,
                "name": lead.name,
                "mobile": lead.mobile,
                "secondary_phone": lead.secondary_phone,
                "email": lead.email,
                "address": lead.address,
                "organization": lead.organization,
                "designation": lead.designation,
                "profession_id": lead.profession_id,
                "profession_name": profession_map.get(lead.profession_id or ""),
                "birth_date": lead.birth_date.isoformat() if lead.birth_date else None,
                "anniversary_date": lead.anniversary_date.isoformat() if lead.anniversary_date else None,
                "lead_source_id": lead.lead_source_id,
                "source_name": source_map.get(lead.lead_source_id or ""),
                "campaign_id": lead.campaign_id,
                "campaign_name": campaign_map.get(lead.campaign_id or ""),
                "lead_category_id": lead.lead_category_id,
                "category_name": category_map.get(lead.lead_category_id or ""),
                "area_id": lead.area_id,
                "area_name": area_map.get(lead.area_id or ""),
                "project_id": lead.project_id,
                "project_name": project_map.get(lead.project_id or ""),
                "assigned_sr_id": lead.assigned_sr_id,
                "assigned_cr_id": lead.assigned_cr_id,
                "assigned_sr_name": user_map.get(lead.assigned_sr_id or ""),
                "assigned_sr_job_id": profiles.get(lead.assigned_sr_id or "", {}).get("job_id"),
                "assigned_sr_phone": profiles.get(lead.assigned_sr_id or "", {}).get("phone"),
                "assigned_cr_name": user_map.get(lead.assigned_cr_id or ""),
                "assigned_cr_job_id": profiles.get(lead.assigned_cr_id or "", {}).get("job_id"),
                "assigned_cr_phone": profiles.get(lead.assigned_cr_id or "", {}).get("phone"),
                "team_id": lead.team_id,
                "team_name": team_map.get(lead.team_id or ""),
                "stage_id": lead.stage_id,
                "stage_name": stage.name if stage else None,
                "stage_probability": stage.probability if stage else None,
                "status": lead.status,
                "is_deleted": lead.is_deleted,
                "junk_reason": lead.junk_reason,
                "junked_at": lead.junked_at.isoformat() if lead.junked_at else None,
                "junked_by_name": user_map.get(lead.junked_by or ""),
                "converted_at": lead.converted_at.isoformat() if lead.converted_at else None,
                "sold_at": lead.sold_at.isoformat() if lead.sold_at else None,
                "sold_date": lead.sold_date.isoformat() if lead.sold_date else None,
                "sold_amount": money(lead.sold_amount),
                "sold_by_name": user_map.get(lead.sold_by or ""),
                "last_activity_at": lead.last_activity_at.isoformat() if lead.last_activity_at else None,
                "next_activity_at": lead.next_activity_at.isoformat() if lead.next_activity_at else None,
                "next_activity_type": lead.next_activity_type,
                "next_assignee_id": lead.next_assignee_id,
                "next_activity_note": lead.next_activity_note,
                "created_by": lead.created_by,
                "created_by_name": user_map.get(lead.created_by or ""),
                "created_at": lead.created_at.isoformat() if lead.created_at else None,
                "updated_at": lead.updated_at.isoformat() if lead.updated_at else None,
            }
        )
    return result


# --------------------------------------------------------------------------- #
# Shared lead filters (list, export, bulk-by-filter, SMS recipients, dashboard)
# --------------------------------------------------------------------------- #
def lead_filters_dep(
    search: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    category_id: str | None = None,
    team_id: str | None = None,
    project_id: str | None = None,
    area_id: str | None = None,
    area_ids: str | None = None,
    source_id: str | None = None,
    campaign_id: str | None = None,
    sr_id: str | None = None,
    cr_id: str | None = None,
    profession_id: str | None = None,
    creator_id: str | None = None,
    stage_id: str | None = None,
    status: Literal["active", "junk", "converted", "deleted"] | None = None,
    lead_type: Literal["converted", "non_converted", "new", "sold", "without_stage"] | None = None,
    occasion: Literal["birthday", "anniversary"] | None = None,
    include_junk: bool = False,
) -> LeadFilters:
    return LeadFilters(
        search=search,
        date_from=date_from,
        date_to=date_to,
        category_id=category_id or None,
        team_id=team_id or None,
        project_id=project_id or None,
        area_id=area_id or None,
        area_ids=area_ids or None,
        source_id=source_id or None,
        campaign_id=campaign_id or None,
        sr_id=sr_id or None,
        cr_id=cr_id or None,
        profession_id=profession_id or None,
        creator_id=creator_id or None,
        stage_id=stage_id or None,
        status=status or None,
        lead_type=lead_type or None,
        occasion=occasion or None,
        include_junk=include_junk,
    )


def month_day_clause(stmt: Any, column: Any, date_from: date | None, date_to: date | None, today: date) -> Any:
    """Match a birthday/anniversary by month and day inside the range (year is ignored)."""
    start = date_from or today
    end = date_to or (start + timedelta(days=30))
    start_key = start.month * 100 + start.day
    end_key = end.month * 100 + end.day
    expression = func.extract("month", column) * 100 + func.extract("day", column)
    if start_key <= end_key:
        return stmt.where(expression >= start_key, expression <= end_key)
    return stmt.where(or_(expression >= start_key, expression <= end_key))


def try_clean_mobile(value: str | None) -> str | None:
    """Normalised BD mobile, or None when the text is not a valid mobile number."""
    try:
        return clean_bd_mobile(value)
    except ValueError:
        return None


def search_clause(term: str | None):
    if not term or not term.strip():
        return None
    like = f"%{term.strip()}%"
    clauses = [
        CrmLead.name.ilike(like),
        CrmLead.mobile.ilike(like),
        CrmLead.secondary_phone.ilike(like),
        CrmLead.address.ilike(like),
        CrmLead.email.ilike(like),
        CrmLead.organization.ilike(like),
        CrmLead.lead_code.ilike(like),
    ]
    normalised = try_clean_mobile(term.strip())
    if normalised:
        clauses.append(CrmLead.mobile == normalised)
    return or_(*clauses)


def apply_lead_filters(stmt: Any, filters: LeadFilters, db: Session) -> Any:
    """Apply every brief filter. Junk and deleted leads are hidden unless asked for."""
    f = filters
    if f.status == "deleted":
        stmt = stmt.where(CrmLead.is_deleted.is_(True))
    else:
        stmt = stmt.where(CrmLead.is_deleted.is_(False))
        if f.status:
            stmt = stmt.where(CrmLead.status == f.status)
        elif not f.include_junk:
            stmt = stmt.where(CrmLead.status != "junk")
    if f.category_id:
        stmt = stmt.where(CrmLead.lead_category_id == f.category_id)
    if f.team_id:
        stmt = stmt.where(lead_in_team(f.team_id))
    if f.project_id:
        stmt = stmt.where(CrmLead.project_id == f.project_id)
    area_ids = [value for value in (f.area_ids or "").split(",") if value.strip()]
    if f.area_id:
        area_ids.append(f.area_id)
    if area_ids:
        stmt = stmt.where(CrmLead.area_id.in_(area_ids))
    if f.source_id:
        stmt = stmt.where(CrmLead.lead_source_id == f.source_id)
    if f.campaign_id:
        stmt = stmt.where(CrmLead.campaign_id == f.campaign_id)
    if f.sr_id == "any":
        stmt = stmt.where(CrmLead.assigned_sr_id.is_not(None))
    elif f.sr_id:
        stmt = stmt.where(CrmLead.assigned_sr_id == f.sr_id)
    if f.cr_id:
        stmt = stmt.where(CrmLead.assigned_cr_id == f.cr_id)
    if f.profession_id:
        stmt = stmt.where(CrmLead.profession_id == f.profession_id)
    if f.creator_id:
        stmt = stmt.where(CrmLead.created_by == f.creator_id)
    if f.stage_id:
        if f.stage_id == "none":
            stmt = stmt.where(CrmLead.stage_id.is_(None))
        else:
            stmt = stmt.where(CrmLead.stage_id == f.stage_id)
            if is_new_assignment_stage(db, f.stage_id):
                stmt = stmt.where(
                    or_(CrmLead.assigned_sr_id.is_not(None), CrmLead.assigned_cr_id.is_not(None))
                )
    if f.lead_type == "converted":
        stmt = stmt.where(CrmLead.status == "converted")
    elif f.lead_type == "non_converted":
        stmt = stmt.where(CrmLead.status == "active")
    elif f.lead_type == "new":
        # Brand-new leads: nobody has logged any activity yet.
        stmt = stmt.where(CrmLead.status == "active", CrmLead.last_activity_at.is_(None))
    elif f.lead_type == "sold":
        stmt = stmt.where(CrmLead.sold_at.is_not(None))
    elif f.lead_type == "without_stage":
        stmt = stmt.where(CrmLead.stage_id.is_(None))
    if f.occasion:
        column = CrmLead.birth_date if f.occasion == "birthday" else CrmLead.anniversary_date
        stmt = month_day_clause(stmt, column, f.date_from, f.date_to, local_today(db))
    else:
        if f.date_from:
            stmt = stmt.where(CrmLead.lead_date >= f.date_from)
        if f.date_to:
            stmt = stmt.where(CrmLead.lead_date <= f.date_to)
    clause = search_clause(f.search)
    if clause is not None:
        stmt = stmt.where(clause)
    return stmt


def duplicate_mobile_info(
    db: Session, user: User, mobile: str, exclude_id: str | None = None
) -> dict:
    """Duplicate-mobile check that never leaks leads outside the caller's scope."""
    base = select(CrmLead).where(CrmLead.mobile == mobile, CrmLead.is_deleted.is_(False))
    if exclude_id:
        base = base.where(CrmLead.id != exclude_id)
    total = int(db.scalar(select(func.count()).select_from(base.subquery())) or 0)
    visible = db.scalars(
        lead_scope(base, db, user).order_by(CrmLead.created_at.desc()).limit(5)
    ).all()
    visible_total = int(
        db.scalar(select(func.count()).select_from(lead_scope(base, db, user).subquery())) or 0
    )
    return {
        "duplicate": total > 0,
        "count": total,
        "visible_matches": [
            {"id": row.id, "lead_code": row.lead_code, "name": row.name} for row in visible
        ],
        "hidden_count": total - visible_total,
    }


def duplicate_warning_text(info: dict) -> str | None:
    if not info["duplicate"]:
        return None
    parts = [f"{info['count']} other lead(s) already use this mobile number"]
    if info["visible_matches"]:
        parts.append(": " + ", ".join(row["lead_code"] for row in info["visible_matches"]))
    if info["hidden_count"]:
        parts.append(f" ({info['hidden_count']} belong to other teams and are not shown)")
    return "".join(parts) + "."


def resolve_target_leads(
    db: Session,
    user: User,
    lead_ids: list[str],
    filters: LeadFilters | None,
    *,
    limit: int = 5000,
) -> tuple[list[CrmLead], int]:
    """Leads the user may act on, plus how many of the requested ids were not usable.

    With ``filters`` the whole filtered list is used (capped). Results are sorted by id so
    every bulk action, preview and run sees the same order.
    """
    if filters is not None and not lead_ids:
        stmt = apply_lead_filters(lead_scope(select(CrmLead), db, user), filters, db)
        # Bulk actions never touch deleted leads, even with a "deleted" status filter.
        stmt = stmt.where(CrmLead.is_deleted.is_(False))
        rows = list(db.scalars(stmt.order_by(CrmLead.id).limit(limit + 1)).all())
        if len(rows) > limit:
            raise AppError(
                422,
                f"That is more than {limit} leads. Narrow the filters and try again.",
                "too_many_leads",
            )
        return rows, 0
    unique_ids = list(dict.fromkeys(lead_ids))
    if len(unique_ids) > limit:
        raise AppError(422, f"Please select no more than {limit} leads.", "too_many_leads")
    stmt = lead_scope(
        select(CrmLead).where(CrmLead.id.in_(unique_ids), CrmLead.is_deleted.is_(False)), db, user
    )
    rows = list(db.scalars(stmt.order_by(CrmLead.id)).all())
    return rows, len(unique_ids) - len(rows)


def require_active(db: Session, model: Any, record_id: str | None, label: str, *, allow_none: bool = True) -> Any:
    if not record_id:
        if allow_none:
            return None
        raise AppError(422, f"Please choose a {label.lower()}.", "invalid_reference")
    row = db.get(model, record_id)
    if row is None:
        raise AppError(422, f"Please choose a valid {label.lower()}.", "invalid_reference")
    return row


def lookup_options(db: Session, model: Any, active_only: bool = True) -> list[dict]:
    stmt = select(model).order_by(getattr(model, "sort_order", model.name), model.name)
    if active_only and hasattr(model, "is_active"):
        stmt = stmt.where(model.is_active.is_(True))
    return [{"id": row.id, "name": row.name} for row in db.scalars(stmt).all()]


def customer_payload(db: Session, customer: CrmCustomer) -> dict:
    user_map = user_names(db, [customer.converted_by])
    profession = db.get(CrmProfession, customer.profession_id) if customer.profession_id else None
    return {
        "id": customer.id,
        "customer_code": customer.customer_code,
        "name": customer.name,
        "mobile": customer.mobile,
        "email": customer.email,
        "address": customer.address,
        "profession_id": customer.profession_id,
        "profession_name": profession.name if profession else None,
        "source_lead_id": customer.source_lead_id,
        "converted_at": customer.converted_at.isoformat() if customer.converted_at else None,
        "converted_by": customer.converted_by,
        "converted_by_name": user_map.get(customer.converted_by or ""),
        "created_at": customer.created_at.isoformat() if customer.created_at else None,
    }


def now_iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None
