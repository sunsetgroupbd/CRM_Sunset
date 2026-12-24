from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_current_user, require_permission
from app.api.utils import count_query, get_or_404, page_dict
from app.api.v1.crm.common import can_reassign_leads, lookup_options, scope_info, try_clean_mobile
from app.core.audit import model_to_dict, record_audit
from app.core.database import get_db
from app.core.errors import AppError, not_found
from app.core.permissions import get_permissions
from app.models import (
    CrmArea,
    CrmCallLog,
    CrmCampaign,
    CrmCommunicationStatus,
    CrmCustomer,
    CrmFbLead,
    CrmLead,
    CrmLeadActivity,
    CrmLeadCategory,
    CrmLeadRequirement,
    CrmLeadSource,
    CrmLeadStage,
    CrmLeadStageHistory,
    CrmVisit,
    CrmOffer,
    CrmPriceRange,
    CrmProfession,
    CrmProjectLookup,
    CrmRequirementType,
    CrmSetting,
    CrmTaskType,
    CrmTeam,
    CrmTeamMember,
    CrmVisitPlace,
    CrmVisitStatus,
    Role,
    User,
)
from app.schemas.common import Page
from app.schemas.core import MessageResponse
from app.schemas.crm import CrmSettingUpdate, LookupOut, LookupPayload, TeamPayload

router = APIRouter()
CONFIG_GROUP = "crm_config"

LOOKUPS = {
    "communication-statuses": CrmCommunicationStatus,
    "lead-categories": CrmLeadCategory,
    "professions": CrmProfession,
    "lead-sources": CrmLeadSource,
    "areas": CrmArea,
    "lead-stages": CrmLeadStage,
    "visit-places": CrmVisitPlace,
    "task-types": CrmTaskType,
    "campaigns": CrmCampaign,
    "projects": CrmProjectLookup,
    "price-ranges": CrmPriceRange,
    "requirement-types": CrmRequirementType,
    "visit-statuses": CrmVisitStatus,
    "offers": CrmOffer,
}

# Entity -> list of (model, column) that reference a row of that entity. A row
# that is referenced anywhere cannot be deleted; deactivate it instead.
USAGE = {
    "communication-statuses": [(CrmLeadActivity, "communication_status_id"), (CrmCallLog, "communication_status_id")],
    "lead-categories": [(CrmLead, "lead_category_id")],
    "professions": [(CrmLead, "profession_id"), (CrmCustomer, "profession_id")],
    "lead-sources": [(CrmLead, "lead_source_id"), (CrmCampaign, "source_id")],
    "areas": [(CrmLead, "area_id"), (CrmLeadRequirement, "area_id")],
    "lead-stages": [
        (CrmLead, "stage_id"),
        (CrmCommunicationStatus, "mapped_stage_id"),
        (CrmLeadStageHistory, "to_stage_id"),
        (CrmLeadStageHistory, "from_stage_id"),
    ],
    "visit-places": [(CrmVisit, "visit_place_id")],
    "task-types": [(CrmVisit, "task_type_id")],
    "campaigns": [(CrmLead, "campaign_id"), (CrmFbLead, "campaign_id")],
    "projects": [
        (CrmLead, "project_id"),
        (CrmLeadRequirement, "project_id"),
        (CrmFbLead, "project_id"),
        (CrmLeadActivity, "property_project_id"),
    ],
    "price-ranges": [(CrmLeadRequirement, "price_range_id")],
    "requirement-types": [(CrmLeadRequirement, "requirement_type_id")],
    "visit-statuses": [(CrmVisit, "visit_status_id")],
    "offers": [],
}

EXTRA_FIELDS = {
    "communication-statuses": ["mapped_stage_id"],
    "lead-stages": ["probability", "funnel_order"],
    "campaigns": ["source_id", "facebook_form_id", "start_date", "end_date"],
    "price-ranges": ["min_amount", "max_amount"],
}


def _model(entity: str):
    model = LOOKUPS.get(entity)
    if model is None:
        raise not_found("CRM setting")
    return model


def _usage_count(db: Session, entity: str, record_id: str) -> int:
    total = 0
    for model, column in USAGE.get(entity, []):
        total += int(
            db.scalar(select(func.count()).select_from(model).where(getattr(model, column) == record_id)) or 0
        )
    return total


def _validate(db: Session, entity: str, payload: LookupPayload, record_id: str | None = None) -> None:
    model = _model(entity)
    name = payload.name.strip()
    if not name:
        raise AppError(422, "Please enter a name.", "invalid_name")
    clash = db.scalar(
        select(model.id).where(func.lower(model.name) == name.lower(), model.id != (record_id or ""))
    )
    if clash:
        raise AppError(409, f"“{name}” already exists in this list.", "duplicate_name")
    if entity == "campaigns":
        form_id = (payload.facebook_form_id or "").strip()
        if form_id:
            other = db.scalar(
                select(CrmCampaign).where(
                    CrmCampaign.facebook_form_id == form_id,
                    CrmCampaign.is_active.is_(True),
                    CrmCampaign.id != (record_id or ""),
                )
            )
            if other is not None and payload.is_active:
                raise AppError(
                    422,
                    f"This Facebook Form ID is already used by campaign {other.name}.",
                    "duplicate_form_id",
                )
    if entity == "lead-stages" and payload.funnel_order is not None:
        other_stage = db.scalar(
            select(CrmLeadStage).where(
                CrmLeadStage.funnel_order == payload.funnel_order,
                CrmLeadStage.id != (record_id or ""),
            )
        )
        if other_stage is not None:
            raise AppError(
                422,
                f"Funnel position {payload.funnel_order} is already used by the stage {other_stage.name}.",
                "duplicate_funnel_order",
            )
    if entity == "communication-statuses" and payload.mapped_stage_id:
        if db.get(CrmLeadStage, payload.mapped_stage_id) is None:
            raise AppError(422, "Please choose a valid mapped lead stage.", "invalid_stage")
    if entity == "campaigns" and payload.source_id:
        if db.get(CrmLeadSource, payload.source_id) is None:
            raise AppError(422, "Please choose a valid campaign source.", "invalid_source")
    if entity == "campaigns" and payload.start_date and payload.end_date:
        if payload.end_date < payload.start_date:
            raise AppError(
                422,
                "End date must be on or after the start date.",
                "invalid_campaign_duration",
            )
    if entity == "price-ranges":
        minimum = payload.min_amount or 0
        maximum = payload.max_amount or 0
        if maximum and maximum < minimum:
            raise AppError(422, "Maximum amount must be greater than the minimum.", "invalid_price_range")
    if entity == "lead-stages" and payload.probability is not None:
        if not 0 <= payload.probability <= 100:
            raise AppError(422, "Sales probability must be between 0 and 100.", "invalid_probability")


def _payload_values(entity: str, payload: LookupPayload) -> dict:
    values = {
        "name": payload.name.strip(),
        "description": payload.description,
        "is_active": payload.is_active,
        "sort_order": payload.sort_order,
    }
    for field in EXTRA_FIELDS.get(entity, []):
        values[field] = getattr(payload, field)
    if entity == "lead-stages" and values.get("probability") is None:
        values["probability"] = 0
    if entity == "campaigns":
        values["facebook_form_id"] = (payload.facebook_form_id or "").strip() or None
    if entity == "price-ranges":
        values["min_amount"] = payload.min_amount or 0
        values["max_amount"] = payload.max_amount or 0
    return values


def _serialize(db: Session, entity: str, row) -> dict:
    data = {
        "id": row.id,
        "name": row.name,
        "description": getattr(row, "description", None),
        "is_active": getattr(row, "is_active", True),
        "sort_order": getattr(row, "sort_order", 0),
        "created_at": getattr(row, "created_at", None),
    }
    if entity == "communication-statuses":
        stage = db.get(CrmLeadStage, row.mapped_stage_id) if row.mapped_stage_id else None
        data["mapped_stage_id"] = row.mapped_stage_id
        data["mapped_stage_name"] = stage.name if stage else None
    if entity == "lead-stages":
        data["probability"] = row.probability
        data["funnel_order"] = row.funnel_order
    if entity == "campaigns":
        source = db.get(CrmLeadSource, row.source_id) if row.source_id else None
        data["source_id"] = row.source_id
        data["source_name"] = source.name if source else None
        data["facebook_form_id"] = row.facebook_form_id
        data["start_date"] = row.start_date
        data["end_date"] = row.end_date
    if entity == "price-ranges":
        data["min_amount"] = float(row.min_amount or 0)
        data["max_amount"] = float(row.max_amount or 0)
    return data


@router.get("/config/{entity}", response_model=Page[LookupOut])
def list_lookup(
    entity: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    search: str | None = None,
    is_active: bool | None = None,
    sort: str | None = None,
    order: str = "asc",
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission(CONFIG_GROUP, "view")),
):
    model = _model(entity)
    stmt = select(model)
    if search:
        stmt = stmt.where(model.name.ilike(f"%{search.strip()}%"))
    if is_active is not None and hasattr(model, "is_active"):
        stmt = stmt.where(model.is_active.is_(is_active))
    total = count_query(db, stmt)
    default_sort = "sort_order"
    column_name = sort if sort and sort in model.__table__.columns else default_sort
    sort_column = getattr(model, column_name)
    stmt = stmt.order_by(sort_column.desc() if order == "desc" else sort_column.asc(), model.name.asc())
    rows = db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    return page_dict([_serialize(db, entity, row) for row in rows], total, page, page_size)


@router.get("/config/{entity}/options")
def list_lookup_options(
    entity: str,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission(CONFIG_GROUP, "view")),
):
    model = _model(entity)
    return lookup_options(db, model)


@router.post("/config/{entity}", response_model=LookupOut, status_code=201)
def create_lookup(
    entity: str,
    payload: LookupPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(CONFIG_GROUP, "edit")),
):
    model = _model(entity)
    _validate(db, entity, payload)
    values = _payload_values(entity, payload)
    if hasattr(model, "created_by"):
        values["created_by"] = user.id
        values["updated_by"] = user.id
    row = model(**values)
    db.add(row)
    db.flush()
    record_audit(db, user.id, "create", f"crm_{entity}", row.id, new_values=payload.model_dump(), request=request)
    db.commit()
    db.refresh(row)
    return _serialize(db, entity, row)


@router.put("/config/{entity}/{record_id}", response_model=LookupOut)
def update_lookup(
    entity: str,
    record_id: str,
    payload: LookupPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(CONFIG_GROUP, "edit")),
):
    model = _model(entity)
    row = get_or_404(db, model, record_id, "CRM setting")
    _validate(db, entity, payload, record_id)
    old = model_to_dict(row)
    for field, value in _payload_values(entity, payload).items():
        setattr(row, field, value)
    if hasattr(row, "updated_by"):
        row.updated_by = user.id
    record_audit(db, user.id, "update", f"crm_{entity}", row.id, old_values=old, new_values=payload.model_dump(), request=request)
    db.commit()
    db.refresh(row)
    return _serialize(db, entity, row)


@router.delete("/config/{entity}/{record_id}", response_model=MessageResponse)
def delete_lookup(
    entity: str,
    record_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(CONFIG_GROUP, "delete")),
):
    model = _model(entity)
    row = get_or_404(db, model, record_id, "CRM setting")
    used = _usage_count(db, entity, record_id)
    if used:
        raise AppError(
            409,
            f"This item is in use by {used} record{'s' if used != 1 else ''}. Set it to inactive instead of deleting it.",
            "in_use",
        )
    old = model_to_dict(row)
    db.delete(row)
    db.flush()
    record_audit(db, user.id, "delete", f"crm_{entity}", record_id, old_values=old, request=request)
    db.commit()
    return MessageResponse(message="CRM setting deleted.")


# --------------------------------------------------------------------------- #
# Teams
# --------------------------------------------------------------------------- #
def _team_payload(db: Session, team: CrmTeam, warnings: list[str] | None = None) -> dict:
    members = db.scalars(
        select(User)
        .join(CrmTeamMember, CrmTeamMember.user_id == User.id)
        .where(CrmTeamMember.team_id == team.id)
        .order_by(User.name)
    ).all()
    leader = db.get(User, team.leader_user_id) if team.leader_user_id else None
    return {
        "id": team.id,
        "name": team.name,
        "description": team.description,
        "is_active": team.is_active,
        "sort_order": team.sort_order,
        "leader_user_id": team.leader_user_id,
        "leader_name": leader.name if leader else None,
        "member_ids": [member.id for member in members],
        "member_names": [member.name for member in members],
        "warnings": warnings or [],
        "created_at": team.created_at,
    }


@router.get("/teams", response_model=Page[LookupOut])
def list_teams(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    search: str | None = None,
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission(CONFIG_GROUP, "view")),
):
    stmt = select(CrmTeam)
    if search:
        stmt = stmt.where(CrmTeam.name.ilike(f"%{search.strip()}%"))
    total = count_query(db, stmt)
    rows = db.scalars(
        stmt.order_by(CrmTeam.sort_order, CrmTeam.name).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return page_dict([_team_payload(db, row) for row in rows], total, page, page_size)


@router.post("/teams", response_model=LookupOut, status_code=201)
def create_team(
    payload: TeamPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(CONFIG_GROUP, "edit")),
):
    _check_team_users(db, payload)
    _check_team_name(db, payload.name)
    team = CrmTeam(
        name=payload.name.strip(),
        description=payload.description,
        leader_user_id=payload.leader_user_id,
        is_active=payload.is_active,
        sort_order=payload.sort_order,
    )
    db.add(team)
    db.flush()
    warnings = _set_members(db, team, payload.member_ids)
    db.flush()
    record_audit(db, user.id, "create", "crm_teams", team.id, new_values=payload.model_dump(), request=request)
    db.commit()
    db.refresh(team)
    return _team_payload(db, team, warnings)


@router.put("/teams/{team_id}", response_model=LookupOut)
def update_team(
    team_id: str,
    payload: TeamPayload,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(CONFIG_GROUP, "edit")),
):
    team = get_or_404(db, CrmTeam, team_id, "Team")
    _check_team_users(db, payload)
    _check_team_name(db, payload.name, team.id)
    old = model_to_dict(team)
    old["member_ids"] = _member_ids(db, team.id)
    team.name = payload.name.strip()
    team.description = payload.description
    team.leader_user_id = payload.leader_user_id
    team.is_active = payload.is_active
    team.sort_order = payload.sort_order
    warnings = _set_members(db, team, payload.member_ids)
    db.flush()
    record_audit(db, user.id, "update", "crm_teams", team.id, old_values=old, new_values=payload.model_dump(), request=request)
    db.commit()
    db.refresh(team)
    return _team_payload(db, team, warnings)


@router.delete("/teams/{team_id}", response_model=MessageResponse)
def delete_team(
    team_id: str,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(CONFIG_GROUP, "delete")),
):
    team = get_or_404(db, CrmTeam, team_id, "Team")
    used = int(db.scalar(select(func.count()).select_from(CrmLead).where(CrmLead.team_id == team.id)) or 0)
    if used:
        raise AppError(
            409,
            f"This team is in use by {used} lead{'s' if used != 1 else ''}. Set it to inactive instead of deleting it.",
            "in_use",
        )
    old = model_to_dict(team)
    old["member_ids"] = _member_ids(db, team.id)
    for member in db.scalars(select(CrmTeamMember).where(CrmTeamMember.team_id == team.id)).all():
        db.delete(member)
    db.delete(team)
    db.flush()
    record_audit(db, user.id, "delete", "crm_teams", team_id, old_values=old, request=request)
    db.commit()
    return MessageResponse(message="Team deleted.")


def _member_ids(db: Session, team_id: str) -> list[str]:
    return list(db.scalars(select(CrmTeamMember.user_id).where(CrmTeamMember.team_id == team_id)).all())


def _check_team_name(db: Session, name: str, team_id: str | None = None) -> None:
    clash = db.scalar(
        select(CrmTeam.id).where(func.lower(CrmTeam.name) == name.strip().lower(), CrmTeam.id != (team_id or ""))
    )
    if clash:
        raise AppError(409, f"A team named “{name.strip()}” already exists.", "duplicate_name")


def _check_team_users(db: Session, payload: TeamPayload) -> None:
    if payload.leader_user_id:
        leader = db.get(User, payload.leader_user_id)
        if leader is None or leader.status != "active":
            raise AppError(422, "Please choose an active user as the team leader.", "invalid_leader")
    for user_id in payload.member_ids:
        member = db.get(User, user_id)
        if member is None:
            raise AppError(422, "A selected team member no longer exists.", "invalid_member")
        if member.status != "active":
            raise AppError(422, f"{member.name} is not an active user and cannot join a team.", "invalid_member")


def _set_members(db: Session, team: CrmTeam, member_ids: list[str]) -> list[str]:
    """Make the team's members exactly ``member_ids``.

    A user belongs to one team at a time, so anyone already in another team is
    moved here. Returns plain-English warnings about moved users. A leader who
    is not in any team yet is added to their own team so their leads carry it.
    """
    wanted = list(dict.fromkeys(member_ids))
    if team.leader_user_id and team.leader_user_id not in wanted:
        leader_team = db.scalar(
            select(CrmTeamMember.team_id).where(CrmTeamMember.user_id == team.leader_user_id).limit(1)
        )
        if leader_team is None or leader_team == team.id:
            wanted.append(team.leader_user_id)

    # Remove people who were dropped from this team.
    for existing in db.scalars(select(CrmTeamMember).where(CrmTeamMember.team_id == team.id)).all():
        if existing.user_id not in wanted:
            db.delete(existing)
    db.flush()

    warnings: list[str] = []
    current = set(_member_ids(db, team.id))
    for user_id in wanted:
        if user_id in current:
            continue
        for other in db.scalars(
            select(CrmTeamMember).where(CrmTeamMember.user_id == user_id, CrmTeamMember.team_id != team.id)
        ).all():
            moved_from = db.get(CrmTeam, other.team_id)
            moved_user = db.get(User, user_id)
            warnings.append(
                f"{moved_user.name if moved_user else 'A user'} was moved from team "
                f"{moved_from.name if moved_from else 'another team'}."
            )
            db.delete(other)
        db.flush()
        db.add(CrmTeamMember(team_id=team.id, user_id=user_id))
    return warnings


# --------------------------------------------------------------------------- #
# Assignable users, scope and combined lookups
# --------------------------------------------------------------------------- #
@router.get("/assignable-users")
def assignable_users(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("crm", "view")),
):
    """Active users who can actually work CRM leads (CRM view permission).

    Contact details (email, Job ID, mobile) go only to managers; others see them for
    themselves only, so the list is not a staff directory of sign-in IDs.
    """
    manager = can_reassign_leads(db, _user)
    users = db.scalars(
        select(User).options(selectinload(User.employee)).where(User.status == "active").order_by(User.name)
    ).all()
    memberships = db.scalars(select(CrmTeamMember)).all()
    team_by_user = {row.user_id: row.team_id for row in memberships}
    teams = {team.id: team.name for team in db.scalars(select(CrmTeam)).all()}
    roles = {role.id: role for role in db.scalars(select(Role)).all()}
    crm_capable: dict[str, bool] = {}
    result = []
    for row in users:
        if row.role_id not in crm_capable:
            flags = get_permissions(db, row.role_id).get("crm") or {}
            crm_capable[row.role_id] = bool(flags.get("view") or flags.get("view_all"))
        if not crm_capable[row.role_id]:
            continue
        role = roles.get(row.role_id)
        show_contact = manager or row.id == _user.id
        result.append(
            {
                "id": row.id,
                "name": row.name,
                "email": row.email if show_contact else None,
                "role_id": row.role_id,
                "role_name": role.name if role else None,
                "role_slug": role.slug if role else None,
                "team_id": team_by_user.get(row.id),
                "team_name": teams.get(team_by_user.get(row.id, "")),
                "job_id": row.employee.employee_code if (row.employee and show_contact) else None,
                "phone": try_clean_mobile(row.employee.phone) if (row.employee and show_contact) else None,
            }
        )
    return result


@router.get("/me/scope")
def my_scope(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """What this user can see in the CRM: all, their team, or only their own leads."""
    info = scope_info(db, user)
    return {
        "scope": info["scope"],
        "label": info["label"],
        "team_ids": info["team_ids"],
        "can_reassign": can_reassign_leads(db, user),
    }


@router.get("/lookups")
def combined_lookups(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("crm", "view")),
):
    result = {}
    for entity, model in LOOKUPS.items():
        rows = db.scalars(
            select(model)
            .where(model.is_active.is_(True))
            .order_by(getattr(model, "sort_order", model.name), model.name)
        ).all()
        items = [{"id": row.id, "name": row.name} for row in rows]
        if entity == "lead-stages":
            for item, row in zip(items, rows):
                item["probability"] = row.probability
                item["sort_order"] = row.sort_order
                item["funnel_order"] = row.funnel_order
        if entity == "communication-statuses":
            for item, row in zip(items, rows):
                item["mapped_stage_id"] = row.mapped_stage_id
        if entity == "campaigns":
            for item, row in zip(items, rows):
                item["source_id"] = row.source_id
                item["facebook_form_id"] = row.facebook_form_id
        result[entity] = items
    return result


# --------------------------------------------------------------------------- #
# CRM settings (including Facebook auto-assignment configuration)
# --------------------------------------------------------------------------- #
@router.get("/settings")
def list_crm_settings(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission(CONFIG_GROUP, "view")),
):
    rows = db.scalars(select(CrmSetting).order_by(CrmSetting.key)).all()
    return [
        {
            "key": row.key,
            "value": row.value,
            "description": row.description,
            "updated_at": row.updated_at.isoformat() if row.updated_at else None,
        }
        for row in rows
    ]


def _validate_setting(db: Session, key: str, value: object) -> object:
    if key == "facebook_auto_assign_enabled":
        if not isinstance(value, bool):
            raise AppError(422, "Auto-assign must be set to on or off.", "invalid_setting")
        return value
    if key == "facebook_auto_assign_weights":
        if not isinstance(value, dict) or set(value) != {"conversion", "follow_up", "load"}:
            raise AppError(
                422,
                "Weights must include conversion, follow_up and load.",
                "invalid_setting",
            )
        cleaned: dict[str, float] = {}
        for name, weight in value.items():
            if isinstance(weight, bool) or not isinstance(weight, (int, float)) or weight < 0:
                raise AppError(422, "Each weight must be a number that is 0 or more.", "invalid_setting")
            cleaned[name] = float(weight)
        if sum(cleaned.values()) <= 0:
            raise AppError(422, "At least one weight must be greater than 0.", "invalid_setting")
        return cleaned
    if key == "facebook_eligible_user_ids":
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise AppError(422, "Eligible users must be a list of user ids.", "invalid_setting")
        ids = list(dict.fromkeys(value))
        found = set(db.scalars(select(User.id).where(User.id.in_(ids), User.status == "active")).all()) if ids else set()
        missing = [item for item in ids if item not in found]
        if missing:
            raise AppError(422, "Every eligible user must be an existing active user.", "invalid_setting")
        return ids
    if key == "workload_thresholds":
        if not isinstance(value, dict) or set(value) != {"amber", "red"}:
            raise AppError(422, "Thresholds must include amber and red.", "invalid_setting")
        amber, red = value.get("amber"), value.get("red")
        for number in (amber, red):
            if isinstance(number, bool) or not isinstance(number, int) or number < 1:
                raise AppError(422, "Each threshold must be a whole number of 1 or more.", "invalid_setting")
        if red <= amber:
            raise AppError(422, "The red threshold must be higher than amber.", "invalid_setting")
        return {"amber": amber, "red": red}
    if key == "workload_upcoming_days":
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 90:
            raise AppError(422, "Upcoming days must be a whole number from 1 to 90.", "invalid_setting")
        return value
    if key == "workload_rebalance_rules":
        wanted = {"upcoming_guard_hours", "min_age_days", "recent_move_days"}
        if not isinstance(value, dict) or set(value) != wanted:
            raise AppError(422, "Rebalance rules must include upcoming_guard_hours, min_age_days and recent_move_days.", "invalid_setting")
        limits = {"upcoming_guard_hours": (0, 720), "min_age_days": (0, 365), "recent_move_days": (0, 365)}
        cleaned = {}
        for name, (low, high) in limits.items():
            number = value.get(name)
            if isinstance(number, bool) or not isinstance(number, int) or not low <= number <= high:
                raise AppError(422, f"{name} must be a whole number from {low} to {high}.", "invalid_setting")
            cleaned[name] = number
        return cleaned
    if key == "workload_auto_assign_enabled":
        if not isinstance(value, bool):
            raise AppError(422, "Workload auto-assign must be set to on or off.", "invalid_setting")
        return value
    raise AppError(422, "This CRM setting is not recognised.", "unknown_setting")


@router.put("/settings/{key}")
def update_crm_setting(
    key: str,
    payload: CrmSettingUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(CONFIG_GROUP, "edit")),
):
    value = _validate_setting(db, key, payload.value)
    row = db.scalar(select(CrmSetting).where(CrmSetting.key == key))
    if row is None:
        row = CrmSetting(key=key, description="CRM setting")
        db.add(row)
        db.flush()
    old = row.value
    row.value = value
    row.updated_by = user.id
    db.flush()
    record_audit(db, user.id, "update", "crm_setting", row.id, old_values={"key": key, "value": old}, new_values={"key": key, "value": value}, request=request)
    db.commit()
    return {"key": row.key, "value": row.value}
