from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permission
from app.api.utils import (
    commit_or_conflict,
    count_query,
    get_or_404,
    page_dict,
    search_clause,
    sort_statement,
)
from app.core.audit import model_to_dict, record_audit
from app.core.database import get_db, now_utc
from app.core.errors import AppError
from app.core.permissions import can_view_all
from app.core.security import hash_password
from app.models import Branch, Employee, Role, User
from app.schemas.common import Page
from app.services.employees import find_employee_by_code, next_employee_code
from app.services.sales_chain import sync_groups
from app.services.sessions import end_all_sessions
from app.schemas.core import MessageResponse, UserCreate, UserOption, UserOut, UserUpdate

router = APIRouter(prefix="/users", tags=["Users"])
GROUP = "user_management"


def _validate_refs(
    db: Session,
    role_id: str,
    branch_id: str | None,
    employee_id: str | None,
    account_id: str | None = None,
) -> None:
    if db.get(Role, role_id) is None:
        raise AppError(422, "Please choose a valid role.", "invalid_role")
    if branch_id and db.get(Branch, branch_id) is None:
        raise AppError(422, "Please choose a valid branch.", "invalid_branch")
    if employee_id:
        employee = db.get(Employee, employee_id)
        if employee is None:
            raise AppError(422, "Please choose a valid employee.", "invalid_employee")
        stmt = select(User).where(User.employee_id == employee_id, User.status == "active")
        if account_id:
            stmt = stmt.where(User.id != account_id)
        if db.scalar(stmt):
            raise AppError(409, "This employee already has a login account.", "employee_has_user")


SUPER_ADMIN_SLUG = "super_admin"


def _is_super_admin_role(db: Session, role_id: str | None) -> bool:
    role = db.get(Role, role_id) if role_id else None
    return role is not None and role.slug == SUPER_ADMIN_SLUG


def _guard_super_admin(db: Session, actor: User, *role_ids: str | None) -> None:
    """Only a Super Admin may grant, remove or manage the Super Admin role."""
    if _is_super_admin_role(db, actor.role_id):
        return
    if any(_is_super_admin_role(db, role_id) for role_id in role_ids):
        raise AppError(403, "Only a Super Admin can manage Super Admin accounts.", "super_admin_only")


def _employee_for_new_user(db: Session, payload: UserCreate, actor_id: str) -> Employee:
    """Use the employee with the given code if it is free, otherwise create one for this user."""
    if payload.employee_code:
        found = find_employee_by_code(db, payload.employee_code)
        if found is not None:
            _validate_refs(db, payload.role_id, payload.branch_id, found.id)
            return found
    employee = Employee(
        employee_code=payload.employee_code or next_employee_code(db),
        full_name=payload.name,
        email=str(payload.email).strip().lower(),
        branch_id=payload.branch_id,
        status=payload.status,
        created_by=actor_id,
        updated_by=actor_id,
    )
    db.add(employee)
    db.flush()
    return employee


@router.get("", response_model=Page[UserOut])
def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=200),
    search: str | None = None,
    role_id: str | None = None,
    status: str | None = None,
    sort: str | None = None,
    order: str = "desc",
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "view")),
):
    stmt = select(User)
    if not can_view_all(db, user, GROUP):
        stmt = stmt.where(User.id == user.id)
    clause = search_clause([User.name, User.email], search)
    if clause is not None:
        stmt = stmt.where(clause)
    if role_id:
        stmt = stmt.where(User.role_id == role_id)
    if status:
        stmt = stmt.where(User.status == status)
    total = count_query(db, stmt)
    stmt = sort_statement(stmt, User, sort, order, {"name", "email", "created_at", "last_login_at"})
    items = db.scalars(stmt.offset((page - 1) * page_size).limit(page_size)).all()
    return page_dict(items, total, page, page_size)


@router.get("/options", response_model=list[UserOption])
def user_options(
    db: Session = Depends(get_db),
    _user: User = Depends(require_permission("approvals", "view")),
):
    users = db.scalars(select(User).where(User.status == "active").order_by(User.name)).all()
    return [UserOption(id=item.id, name=item.name, email=item.email) for item in users]


@router.post("", response_model=UserOut, status_code=201)
def create_user(
    payload: UserCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(require_permission(GROUP, "edit")),
):
    _guard_super_admin(db, user, payload.role_id)
    _validate_refs(db, payload.role_id, payload.branch_id, payload.employee_id)
    employee_id = payload.employee_id or _employee_for_new_user(db, payload, user.id).id
    account = User(
        name=payload.name,
        email=str(payload.email).strip().lower(),
        password_hash=hash_password(payload.password),
        role_id=payload.role_id,
        branch_id=payload.branch_id,
        employee_id=employee_id,
        status=payload.status,
        created_by=user.id,
        updated_by=user.id,
    )
    db.add(account)
    try:
        db.flush()
    except Exception as exc:
        db.rollback()
        from sqlalchemy.exc import IntegrityError

        if isinstance(exc, IntegrityError):
            raise AppError(409, "A user with this email or employee already exists.", "duplicate_record") from exc
        raise
    record_audit(
        db,
        user.id,
        "create",
        "user",
        account.id,
        new_values={"name": payload.name, "email": payload.email, "role_id": payload.role_id},
        request=request,
    )
    sync_groups(db)
    commit_or_conflict(db, "A user with this email or employee already exists.")
    db.refresh(account)
    return account


@router.put("/{user_id}", response_model=UserOut)
def update_user(
    user_id: str,
    payload: UserUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission(GROUP, "edit")),
):
    account = get_or_404(db, User, user_id, "User")
    if account.id == current_user.id and payload.role_id != account.role_id:
        raise AppError(403, "You cannot change your own role.", "cannot_change_own_role")
    _guard_super_admin(db, current_user, account.role_id, payload.role_id)
    if not payload.employee_id:
        raise AppError(
            422,
            "Choose the user's linked employee. Users sign in with that employee's Job ID.",
            "employee_required",
        )
    _validate_refs(db, payload.role_id, payload.branch_id, payload.employee_id, account.id)
    if account.id == current_user.id and payload.status != "active":
        raise AppError(422, "You cannot deactivate your own account.", "cannot_deactivate_self")
    old = model_to_dict(account)
    was_active = account.status == "active"
    account.name = payload.name
    account.email = str(payload.email).strip().lower()
    account.role_id = payload.role_id
    account.branch_id = payload.branch_id
    account.employee_id = payload.employee_id
    account.status = payload.status
    account.updated_by = current_user.id
    if payload.password:
        account.password_hash = hash_password(payload.password)
    if payload.password or (was_active and payload.status != "active"):
        # A new password or deactivation ends every open session of that user.
        end_all_sessions(db, account)
    record_audit(
        db,
        current_user.id,
        "update",
        "user",
        account.id,
        old_values=old,
        new_values={
            "name": payload.name,
            "email": payload.email,
            "role_id": payload.role_id,
            "status": payload.status,
            "password_changed": bool(payload.password),
        },
        request=request,
    )
    sync_groups(db)
    commit_or_conflict(db, "Another user already uses this email or employee.")
    db.refresh(account)
    return account


@router.delete("/{user_id}", response_model=MessageResponse)
def deactivate_user(
    user_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission(GROUP, "delete")),
):
    if user_id == current_user.id:
        raise AppError(422, "You cannot deactivate your own account.", "cannot_deactivate_self")
    account = get_or_404(db, User, user_id, "User")
    _guard_super_admin(db, current_user, account.role_id)
    old = model_to_dict(account)
    account.status = "inactive"
    account.updated_by = current_user.id
    end_all_sessions(db, account)
    record_audit(db, current_user.id, "deactivate", "user", account.id, old_values=old, new_values={"status": "inactive"}, request=request)
    sync_groups(db)
    db.commit()
    return MessageResponse(message="User account deactivated.")
