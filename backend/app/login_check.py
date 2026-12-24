"""Read-only sign-in diagnostics for one or more Job IDs.

    python -m app.login_check 20260001 20260002

Prints why each Job ID would be accepted or refused by the sign-in endpoint.
No passwords or password hashes are printed, and nothing is written anywhere.
"""

import argparse
import sys

from sqlalchemy import func, select

from app.core.database import SessionLocal
from app.models import User
from app.services import supabase_auth
from app.services.employees import find_employee_by_code
from app.services.supabase_users import crm_role_slug


def _hash_state(value: str) -> str:
    if not value:
        return "empty (no password set, e.g. invite/OAuth user)"
    if value.startswith(("$2a$", "$2b$", "$2y$")):
        return f"bcrypt ({value[:4]})"
    return "unexpected format (not bcrypt)"


def _check(session, raw_job_id: str) -> list[str]:
    job_id = (raw_job_id or "").strip().upper()
    lines: list[str] = [f"=== {job_id or '(empty)'} ==="]
    blockers: list[str] = []

    employee = find_employee_by_code(session, job_id)
    if employee is None:
        lines.append("CRM employee: not found")
        crm_users = []
    else:
        lines.append(
            f"CRM employee: {employee.employee_code} | {employee.full_name} | "
            f"status={employee.status} | email={employee.email or '-'}"
        )
        crm_users = session.scalars(select(User).where(User.employee_id == employee.id)).all()

    if crm_users:
        for user in crm_users:
            lines.append(
                f"CRM user: {user.email} | role={user.role.slug if user.role else '-'} | "
                f"status={user.status} | failed_attempts={user.failed_login_attempts} | "
                f"locked_until={user.locked_until.isoformat(sep=' ') if user.locked_until else '-'} "
                f"| last_login={user.last_login_at.isoformat(sep=' ') if user.last_login_at else '-'}"
            )
            if user.status != "active":
                blockers.append(f"CRM user {user.email} is {user.status}")
    else:
        lines.append("CRM user: none (first sign-in would create one)")

    if not supabase_auth.enabled():
        blockers.append("SUPABASE_DB_URL is not set; sign-in uses CRM passwords")
        lines.extend(f"BLOCKER: {item}" for item in blockers)
        return lines

    try:
        matches = supabase_auth.lookup_accounts(job_id)
    except supabase_auth.SupabaseUnavailable as exc:
        blockers.append(f"Supabase unavailable/error: {exc}")
        lines.extend(f"BLOCKER: {item}" for item in blockers)
        return lines

    if not matches:
        blockers.append("no Supabase profile joins auth.users for this Job ID")
    elif len(matches) > 1:
        blockers.append(f"{len(matches)} Supabase profiles share this Job ID (sign-in refuses duplicates)")

    for account in matches:
        lines.append(
            f"Supabase account: {account.job_id} | {account.full_name} | email={account.email or '-'} | "
            f"role={account.role or '-'} -> {crm_role_slug(account)} | "
            f"profile_active={account.profile_active} | banned={account.banned} | deleted={account.deleted} | "
            f"password_hash={_hash_state(account.password_hash)}"
        )
        if not account.profile_active:
            blockers.append("Supabase profiles.is_active is false or NULL")
        if account.banned:
            blockers.append("Supabase auth user is banned")
        if account.deleted:
            blockers.append("Supabase auth user is deleted")
        if not account.email:
            blockers.append("Supabase profile has no email")
            continue
        existing = session.scalar(select(User).where(func.lower(User.email) == account.email))
        if existing is not None and existing.id not in {user.id for user in crm_users}:
            code = existing.employee.employee_code if existing.employee else "-"
            blockers.append(
                f"email {account.email} already belongs to CRM user {existing.email} "
                f"(Job ID {code}, status={existing.status})"
            )
        if not account.password_hash:
            blockers.append("Supabase password hash is empty")

    # If no Supabase match was found, check whether the email matches another Job ID.
    if not matches:
        emails = {user.email.lower() for user in crm_users if user.email}
        if employee is not None and employee.email:
            emails.add(employee.email.strip().lower())
        for email in sorted(emails):
            try:
                by_email = supabase_auth.find_accounts_by_email(email)
            except supabase_auth.SupabaseUnavailable as exc:
                lines.append(f"Supabase email lookup failed: {exc}")
                break
            for account in by_email:
                lines.append(
                    f"Supabase profile with the same email {email} uses Job ID "
                    f"{account.job_id} (email={account.email or '-'})"
                )

    if blockers:
        lines.extend(f"BLOCKER: {item}" for item in blockers)
    else:
        lines.append("RESULT: account looks eligible; if login still fails the password is wrong")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Sunset CRM login diagnostics.")
    parser.add_argument("job_ids", nargs="+", help="Job ID(s) to check")
    args = parser.parse_args(argv)

    session = SessionLocal()
    try:
        for job_id in args.job_ids:
            for line in _check(session, job_id):
                print(line)
            print()
    finally:
        session.rollback()
        session.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
