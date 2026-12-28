"""CRM users for Supabase staff: created at first sign-in or by the one-off import."""

from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.core.errors import AppError
from app.core.security import generate_opaque_token, hash_password
from app.models import Employee, Role, User
from app.services.employees import create_employee_for_user, find_employee_by_code
from app.services.sales_chain import level_for_supabase_role, sync_groups
from app.services.supabase_auth import SupabaseAccount

# Supabase profiles.role -> CRM role slug. Anything else gets the lowest role.
ROLE_BY_SUPABASE_ROLE = {
    "ADMIN": "admin",
    "GL": "group_leader",
    "CO": "coordinator",
    "TL": "team_leader",
    "CR": "customer_representative",
    "EMPLOYEE": "sales_executive",
}
DEFAULT_ROLE = "customer_representative"


def crm_role_slug(account: SupabaseAccount) -> str:
    return ROLE_BY_SUPABASE_ROLE.get(account.role, DEFAULT_ROLE)


def create_crm_user(
    db: Session,
    account: SupabaseAccount,
    employee: Employee | None,
    actor_id: str | None = None,
    *,
    sync: bool = True,
) -> User:
    """Add the CRM user (and employee, if missing) for a Supabase login. Raises AppError on a clash."""
    email = (account.email or (employee.email if employee else None) or "").strip().lower()
    if not email:
        raise AppError(403, "Your Supabase profile has no email. Please contact your administrator.", "no_email")
    if db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise AppError(
            409,
            "Another CRM user already has this email. Please contact your administrator.",
            "email_in_use",
        )
    slug = crm_role_slug(account)
    role = db.scalar(select(Role).where(Role.slug == slug))
    if role is None:
        raise AppError(500, "A CRM role is missing. Please run the seed.", "role_missing")
    user = User(
        name=account.full_name,
        email=email,
        # Never used: the password is checked in Supabase.
        password_hash=hash_password(generate_opaque_token()),
        role_id=role.id,
        branch_id=employee.branch_id if employee else None,
        status="active" if account.active else "inactive",
        created_by=actor_id,
        updated_by=actor_id,
    )
    db.add(user)
    db.flush()
    if employee is None:
        employee = create_employee_for_user(db, user, code=account.job_id, actor_id=actor_id)
        employee.phone = (account.phone or "")[:20] or None
        employee.joining_date = account.joining_date
    else:
        user.employee_id = employee.id
    # Level from the Supabase role, only for someone whose level was never set.
    if employee.level == "employee":
        employee.level = level_for_supabase_role(account.role)
    if sync:
        sync_groups(db)
    record_audit(
        db, actor_id or user.id, "create", "user", user.id,
        new_values={"source": "supabase", "job_id": account.job_id, "role": slug},
    )
    return user


@dataclass
class ImportResult:
    created: list[str] = field(default_factory=list)
    already_in_crm: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)


def _problem(db: Session, account: SupabaseAccount, employee: Employee | None, emails: set[str]) -> str | None:
    """Why this login cannot be added, or None. Mirrors the checks in create_crm_user."""
    email = (account.email or (employee.email if employee else None) or "").strip().lower()
    if not email:
        return "no email in Supabase."
    if email in emails or db.scalar(select(User.id).where(func.lower(User.email) == email)):
        return f"another CRM user already has the email {email}."
    if db.scalar(select(Role.id).where(Role.slug == crm_role_slug(account))) is None:
        return "its CRM role is missing; run the seed."
    emails.add(email)
    return None


def import_accounts(db: Session, accounts: list[SupabaseAccount], apply: bool = True) -> ImportResult:
    """Add a CRM user for every Supabase login that has none. Never changes existing users.

    With apply=False nothing is written: it only reports what would be added.
    """
    result = ImportResult()
    emails: set[str] = set()
    for account in accounts:
        employee = find_employee_by_code(db, account.job_id)
        if employee is not None and db.scalar(select(User.id).where(User.employee_id == employee.id)):
            result.already_in_crm.append(account.job_id)
            continue
        problem = _problem(db, account, employee, emails)
        if problem:
            result.skipped.append((account.job_id, problem))
            continue
        if apply:
            create_crm_user(db, account, employee, sync=False)
        result.created.append(account.job_id)
    if apply:
        sync_groups(db)
        db.commit()
    return result
