"""People: one screen for the employee record, the sales chain and the sign-in account.

A person is an employee. They may have one CRM user (their sign-in, role and status). The
employee keeps the Job ID, contact and job details, the level (Admin / G.L / C.O / T.L /
Employee) and the optional G.L / C.O / T.L links. Saving rebuilds the automatic CRM groups.
"""

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import require_permission
from app.api.utils import commit_or_conflict, count_query, page_dict, search_clause
from app.api.v1.employees import _apply_sales_targets
from app.api.v1.users import _guard_super_admin
from app.core.audit import model_to_dict, record_audit
from app.core.database import get_db
from app.core.errors import AppError, not_found
from app.core.permissions import can_view_all
from app.core.security import generate_opaque_token, hash_password
from app.models import Branch, Department, Designation, Employee, Role, User
from app.schemas.common import Page
from app.schemas.core import (
    BoardPersonOut,
    ChainPersonOut,
    ChainUpdate,
    MessageResponse,
    PersonOut,
    PersonPayload,
)
from app.services import supabase_auth
from app.services.employees import find_employee_by_code, next_employee_code
from app.services.sales_chain import (
    LEADER_LEVELS,
    LEVEL_LABELS,
    apply_chain,
    cascade_down,
    clear_broken_links,
    sync_groups,
    validate_chain,
)
from app.services.sessions import end_all_sessions

router = APIRouter(prefix="/people", tags=["People"])
GROUP = "user_management"

EMPLOYEE_FIELDS = (
    "full_name",
    "department_id",
    "designation_id",
    "branch_id",
    "phone",
    "email",
    "joining_date",
    "date_of_birth",
    "gender",
    "address",
    "basic_salary",
    "total_experience_years",
    "real_estate_experience_years",
    "status",
)


def _account_of(db: Session, employee_id: str) -> User | None:
    """The person's sign-in account (an active one first)."""
    return db.scalar(
        select(User)
        .where(User.employee_id == employee_id)
        .order_by((User.status == "active").desc(), User.created_at.desc())
        .limit(1)
    )


def _serialize(db: Session, rows: list[Employee]) -> list[dict]:
    ids = [row.id for row in rows]
    link_ids = {value for row in rows for value in (row.gl_employee_id, row.co_employee_id, row.tl_employee_id) if value}
    names = (
        {item.id: item.full_name for item in db.scalars(select(Employee).where(Employee.id.in_(link_ids))).all()}
        if link_ids
        else {}
    )
    accounts: dict[str, User] = {}
    if ids:
        for account in db.scalars(select(User).where(User.employee_id.in_(ids))).all():
            current = accounts.get(account.employee_id)
            if current is None or (current.status != "active" and account.status == "active"):
                accounts[account.employee_id] = account
    roles = {role.id: role.name for role in db.scalars(select(Role)).all()}
    result = []
    for row in rows:
        account = accounts.get(row.id)
        data = PersonOut.model_validate(
            {
                **{column: getattr(row, column) for column in PersonOut.model_fields if hasattr(row, column)},
                "sales_targets": list(row.sales_targets),
                "job_id": row.employee_code,
                # Older employee records may lack the email their sign-in has.
                "email": row.email or (account.email if account else None),
                "name": row.full_name,
                "level_label": LEVEL_LABELS.get(row.level, row.level),
                "gl_name": names.get(row.gl_employee_id or ""),
                "co_name": names.get(row.co_employee_id or ""),
                "tl_name": names.get(row.tl_employee_id or ""),
                "user_id": account.id if account else None,
                "role_id": account.role_id if account else None,
                "role_name": roles.get(account.role_id) if account else None,
                "last_login_at": account.last_login_at if account else None,
            }
        )
        result.append(data.model_dump())
    return result


def _get_employee(db: Session, employee_id: str) -> Employee:
    employee = db.get(Employee, employee_id)
    if employee is None:
        raise not_found("Person")
    return employee


def _validate_refs(db: Session, payload: PersonPayload) -> None:
    checks = [
        (payload.department_id, Department, "Please choose a valid department."),
        (payload.designation_id, Designation, "Please choose a valid job title."),
        (payload.branch_id, Branch, "Please choose a valid branch."),
    ]
    for value, model, message in checks:
        if value and db.get(model, value) is None:
            raise AppError(422, message, "invalid_reference")
    if payload.role_id and db.get(Role, payload.role_id) is None:
        raise AppError(422, "Please choose a valid role.", "invalid_role")


def _links(payload: PersonPayload) -> dict[str, str | None]:
    return {"gl": payload.gl_employee_id, "co": payload.co_employee_id, "tl": payload.tl_employee_id}


def _login_email(db: Session, payload: PersonPayload, account: User | None) -> str:
    email = str(payload.email or "").strip().lower() or (account.email if account else "")
    account_id = account.id if account else None
    if not email:
        raise AppError(422, "Add an email. A person who signs in needs one.", "email_required")
    clash = select(User.id).where(func.lower(User.email) == email)
    if account_id:
        clash = clash.where(User.id != account_id)
    if db.scalar(clash):
        raise AppError(409, "Another user already has this email.", "duplicate_record")
    return email


def _new_password_hash(payload: PersonPayload) -> str:
    if supabase_auth.enabled():
        # Passwords are checked in Supabase; this one is never used.
        return hash_password(payload.password or generate_opaque_token())
    if not payload.password:
        raise AppError(422, "Add a password (at least 8 characters) so this person can sign in.", "password_required")
    return hash_password(payload.password)


def _create_account(db: Session, employee: Employee, payload: PersonPayload, actor: User) -> User:
    _guard_super_admin(db, actor, payload.role_id)
    account = User(
        name=employee.full_name,
        email=_login_email(db, payload, None),
        password_hash=_new_password_hash(payload),
        role_id=payload.role_id,
        branch_id=employee.branch_id,
        employee_id=employee.id,
        status=employee.status,
        created_by=actor.id,
        updated_by=actor.id,
    )
    db.add(account)
    db.flush()
    return account


@router.get("", response_model=Page[PersonOut])
def list_people(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    search: str | None = None,
    level: str | None = None,
    role_id: str | None = None,
    status: str | None = None,
    sort: str | None = None,
    order: str = "asc",
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    stmt = select(Employee).options(selectinload(Employee.sales_targets))
    if not can_view_all(db, user, GROUP):
        stmt = stmt.where(Employee.id == (user.employee_id or ""))
    clause = search_clause([Employee.full_name, Employee.employee_code, Employee.phone, Employee.email], search)
    if clause is not None:
        stmt = stmt.where(clause)
    if level:
        stmt = stmt.where(Employee.level == level)
    if status:
        stmt = stmt.where(Employee.status == status)
    if role_id:
        stmt = stmt.where(Employee.id.in_(select(User.employee_id).where(User.role_id == role_id)))
    total = count_query(db, stmt)
    columns = {"full_name": Employee.full_name, "employee_code": Employee.employee_code, "created_at": Employee.created_at}
    column = columns.get(sort or "full_name", Employee.full_name)
    stmt = stmt.order_by(column.desc() if order == "desc" else column.asc(), Employee.id)
    rows = list(db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all())
    return page_dict(_serialize(db, rows), total, page, page_size)


@router.get("/chain", response_model=list[ChainPersonOut])
def chain_people(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission(GROUP, "view")),
):
    """Active G.L, C.O and T.L, with their own links, for the G.L / C.O / T.L dropdowns."""
    rows = db.scalars(
        select(Employee)
        .where(Employee.level.in_(LEADER_LEVELS), Employee.status == "active")
        .order_by(Employee.full_name)
    ).all()
    return [
        ChainPersonOut(
            id=row.id,
            name=row.full_name,
            job_id=row.employee_code,
            level=row.level,
            gl_employee_id=row.gl_employee_id,
            co_employee_id=row.co_employee_id,
            tl_employee_id=row.tl_employee_id,
        )
        for row in rows
    ]


@router.get("/board", response_model=list[BoardPersonOut])
def chain_board(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission(GROUP, "view")),
):
    """Every active person except Admins, with their links, for the drag-and-drop Assign page."""
    rows = db.scalars(
        select(Employee).where(Employee.status == "active", Employee.level != "admin").order_by(Employee.full_name)
    ).all()
    with_login = set(
        db.scalars(select(User.employee_id).where(User.employee_id.is_not(None), User.status == "active")).all()
    )
    return [
        BoardPersonOut(
            id=row.id,
            name=row.full_name,
            job_id=row.employee_code,
            level=row.level,
            gl_employee_id=row.gl_employee_id,
            co_employee_id=row.co_employee_id,
            tl_employee_id=row.tl_employee_id,
            has_login=row.id in with_login,
        )
        for row in rows
    ]


@router.put("/{employee_id}/chain")
def move_person(
    employee_id: str,
    payload: ChainUpdate,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission(GROUP, "edit")),
):
    """Set only the G.L / C.O / T.L of one person (the Assign page). Everyone below them follows."""
    employee = _get_employee(db, employee_id)
    if employee.status != "active":
        raise AppError(422, "This person is inactive.", "inactive_person")
    links = validate_chain(
        db,
        employee.id,
        employee.level,
        {"gl": payload.gl_employee_id, "co": payload.co_employee_id, "tl": payload.tl_employee_id},
    )
    old = {slot: getattr(employee, f"{slot}_employee_id") for slot in ("gl", "co", "tl")}
    apply_chain(employee, employee.level, links)
    employee.updated_by = actor.id
    followed = cascade_down(db, employee)
    sync_groups(db)
    record_audit(
        db,
        actor.id,
        "assign_chain",
        "person",
        employee.id,
        old_values=old,
        new_values={**links, "people_below_moved": len(followed)},
        request=request,
    )
    db.commit()
    return {
        "message": f"{employee.full_name} saved."
        + (f" {len(followed)} people under them moved too." if followed else ""),
        "moved_below": len(followed),
    }


@router.post("", response_model=PersonOut, status_code=201)
def create_person(
    payload: PersonPayload,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission(GROUP, "edit")),
):
    _validate_refs(db, payload)
    links = validate_chain(db, None, payload.level, _links(payload))
    code = payload.employee_code or next_employee_code(db)
    if find_employee_by_code(db, code) is not None:
        raise AppError(409, "Another person already has this Job ID.", "duplicate_record")
    employee = Employee(employee_code=code, created_by=actor.id, updated_by=actor.id)
    for field in EMPLOYEE_FIELDS:
        setattr(employee, field, getattr(payload, field))
    employee.email = str(payload.email).strip().lower() if payload.email else None
    apply_chain(employee, payload.level, links)
    _apply_sales_targets(employee, payload, actor.id)
    db.add(employee)
    db.flush()
    account = _create_account(db, employee, payload, actor) if payload.role_id else None
    sync_groups(db)
    record_audit(
        db,
        actor.id,
        "create",
        "person",
        employee.id,
        new_values={
            **payload.model_dump(exclude={"password", "sales_targets"}, mode="json"),
            "employee_code": code,
            "user_id": account.id if account else None,
        },
        request=request,
    )
    commit_or_conflict(db, "Another person already uses this Job ID or email.")
    db.refresh(employee)
    return _serialize(db, [employee])[0]


@router.put("/{employee_id}", response_model=PersonOut)
def update_person(
    employee_id: str,
    payload: PersonPayload,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission(GROUP, "edit")),
):
    employee = _get_employee(db, employee_id)
    account = _account_of(db, employee.id)
    _validate_refs(db, payload)
    links = validate_chain(db, employee.id, payload.level, _links(payload))
    code = payload.employee_code or employee.employee_code
    clash = find_employee_by_code(db, code)
    if clash is not None and clash.id != employee.id:
        raise AppError(409, "Another person already has this Job ID.", "duplicate_record")
    if account is not None:
        if not payload.role_id:
            raise AppError(422, "Choose a role. This person has a sign-in account.", "role_required")
        if account.id == actor.id and payload.role_id != account.role_id:
            raise AppError(403, "You cannot change your own role.", "cannot_change_own_role")
        if account.id == actor.id and payload.status != "active":
            raise AppError(422, "You cannot deactivate your own account.", "cannot_deactivate_self")
        _guard_super_admin(db, actor, account.role_id, payload.role_id)

    old = model_to_dict(employee)
    old_level, old_status = employee.level, employee.status
    employee.employee_code = code
    for field in EMPLOYEE_FIELDS:
        setattr(employee, field, getattr(payload, field))
    employee.email = str(payload.email).strip().lower() if payload.email else None
    apply_chain(employee, payload.level, links)
    _apply_sales_targets(employee, payload, actor.id)
    employee.updated_by = actor.id
    cleared = 0
    if employee.level != old_level or employee.status != old_status:
        cleared = clear_broken_links(db, employee)

    if account is not None:
        was_active = account.status == "active"
        account.name = employee.full_name
        account.email = _login_email(db, payload, account)
        if not employee.email:
            employee.email = account.email
        account.role_id = payload.role_id
        account.branch_id = employee.branch_id
        account.status = employee.status
        account.updated_by = actor.id
        if payload.password:
            account.password_hash = hash_password(payload.password)
        if payload.password or (was_active and account.status != "active"):
            end_all_sessions(db, account)
    elif payload.role_id:
        account = _create_account(db, employee, payload, actor)

    sync_groups(db)
    record_audit(
        db,
        actor.id,
        "update",
        "person",
        employee.id,
        old_values=old,
        new_values={
            **payload.model_dump(exclude={"password", "sales_targets"}, mode="json"),
            "password_changed": bool(payload.password),
            "links_cleared": cleared,
        },
        request=request,
    )
    commit_or_conflict(db, "Another person already uses this Job ID or email.")
    db.refresh(employee)
    return _serialize(db, [employee])[0]


@router.delete("/{employee_id}", response_model=MessageResponse)
def deactivate_person(
    employee_id: str,
    request: Request,
    db: Session = Depends(get_db),
    actor: User = Depends(require_permission(GROUP, "delete")),
):
    employee = _get_employee(db, employee_id)
    accounts = db.scalars(select(User).where(User.employee_id == employee.id)).all()
    for account in accounts:
        if account.id == actor.id:
            raise AppError(422, "You cannot deactivate your own account.", "cannot_deactivate_self")
        _guard_super_admin(db, actor, account.role_id)
    old = model_to_dict(employee)
    employee.status = "inactive"
    employee.updated_by = actor.id
    for account in accounts:
        if account.status == "active":
            account.status = "inactive"
            account.updated_by = actor.id
            end_all_sessions(db, account)
    clear_broken_links(db, employee)
    sync_groups(db)
    record_audit(db, actor.id, "deactivate", "person", employee.id, old_values=old, new_values={"status": "inactive"}, request=request)
    db.commit()
    return MessageResponse(message="Person deactivated.")

