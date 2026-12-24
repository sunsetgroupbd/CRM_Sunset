from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, File, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.deps import bearer_scheme, get_current_user, me_payload
from app.api.utils import commit_or_conflict
from app.core import rate_limit
from app.core.config import settings
from app.core.database import get_db, now_utc
from app.core.audit import record_audit
from app.core.errors import AppError
from app.core.security import (
    burn_password_check,
    create_access_token,
    generate_opaque_token,
    hash_password,
    hash_token,
    refresh_expiry,
    reset_expiry,
    verify_password,
)
from app.services import supabase_auth
from app.services.account import (
    AVATAR_MIME_TYPES,
    avatar_file_path,
    delete_avatar,
    get_avatar_attachment,
    has_avatar,
    read_avatar_upload,
    save_avatar,
    unlink_avatar_files,
)
from app.services.employees import find_employee_by_code
from app.services.sessions import end_all_sessions
from app.services.supabase_users import create_crm_user
from app.models import Employee, PasswordResetToken, RefreshToken, User
from app.schemas.auth import (
    AccountEmployeeOut,
    AccountOut,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LoginRequest,
    LogoutRequest,
    MessageResponse,
    RefreshRequest,
    ResetPasswordRequest,
    TokenResponse,
    UserMe,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])

# Two tabs can refresh with the same cookie a moment apart; only a later replay counts as theft.
REUSE_GRACE = timedelta(seconds=30)


def _issue_tokens(db: Session, user: User, request: Request) -> TokenResponse:
    access_token, expires_in = create_access_token(user.id, token_version=user.token_version)
    raw_refresh = generate_opaque_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_token(raw_refresh),
            expires_at=refresh_expiry(),
            user_agent=(request.headers.get("user-agent") or "")[:255],
            ip_address=request.client.host if request.client else None,
        )
    )
    db.commit()
    return TokenResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        expires_in=expires_in,
        user=me_payload(db, user),
    )


def _locked_error(user: User, now: datetime) -> AppError | None:
    if user.locked_until and user.locked_until > now:
        minutes = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
        return AppError(
            429,
            f"Too many failed attempts. Please try again in {minutes} minute(s).",
            "account_locked",
        )
    return None


def _record_failure(db: Session, user: User | None, now: datetime) -> None:
    """Count a wrong password; lock the account after too many in a row."""
    if user is None:
        return
    user.failed_login_attempts += 1
    if user.failed_login_attempts >= settings.login_max_attempts:
        user.locked_until = now + timedelta(minutes=settings.login_lock_minutes)
        user.failed_login_attempts = 0
        db.commit()
        raise AppError(
            429,
            f"Too many failed attempts. Please try again in {settings.login_lock_minutes} minutes.",
            "account_locked",
        )
    db.commit()


def _crm_user_for(db: Session, employee: Employee | None) -> User | None:
    if employee is None:
        return None
    accounts = db.scalars(select(User).where(User.employee_id == employee.id)).all()
    # An employee has at most one active login; older inactive ones only explain a refusal.
    return next((account for account in accounts if account.status == "active"), accounts[0] if accounts else None)


INACTIVE_ERROR = ("This account is not active. Please contact your administrator.", "account_inactive")


def _failed_login(db: Session, request: Request, payload: LoginRequest, user: User | None, now: datetime) -> AppError:
    """Count the failure (IP, Job ID and account), audit it, and return the generic error."""
    rate_limit.record_login_failure(request, payload.job_id)
    record_audit(
        db,
        user.id if user else None,
        "login_failed",
        "auth",
        user.id if user else None,
        new_values={"job_id": payload.job_id.strip()[:30]},
        request=request,
    )
    _record_failure(db, user, now)  # commits; raises "locked" on the last allowed attempt
    if user is None:
        db.commit()
    return AppError(401, "Job ID or password is incorrect.", "invalid_credentials")


def _supabase_login(payload: LoginRequest, request: Request, db: Session) -> TokenResponse:
    now = now_utc()
    employee = find_employee_by_code(db, payload.job_id)
    user = _crm_user_for(db, employee)
    if user is not None:
        locked = _locked_error(user, now)
        if locked:
            raise locked
    else:
        rate_limit.check_job_id_allowed(payload.job_id)

    try:
        account = supabase_auth.find_account(payload.job_id)
    except supabase_auth.SupabaseUnavailable:
        raise AppError(503, "Sign-in is unavailable right now. Please try again shortly.", "auth_unavailable")

    if account is None:
        burn_password_check(payload.password)
        raise _failed_login(db, request, payload, user, now)
    if not verify_password(payload.password, account.password_hash):
        raise _failed_login(db, request, payload, user, now)
    # Only a caller with the right password learns that the account is inactive.
    if not account.active or (user is not None and user.status != "active"):
        raise AppError(403, *INACTIVE_ERROR)

    if user is None:
        user = create_crm_user(db, account, employee)
    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    rate_limit.clear_job_failures(payload.job_id)
    record_audit(db, user.id, "login", "auth", user.id, request=request)
    return _issue_tokens(db, user, request)


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    rate_limit.check_login_allowed(request)
    if supabase_auth.enabled():
        return _supabase_login(payload, request, db)

    now = now_utc()
    user = _crm_user_for(db, find_employee_by_code(db, payload.job_id))
    if user is None:
        burn_password_check(payload.password)
        raise _failed_login(db, request, payload, None, now)

    locked = _locked_error(user, now)
    if locked:
        raise locked
    if not verify_password(payload.password, user.password_hash):
        raise _failed_login(db, request, payload, user, now)
    if user.status != "active":
        raise AppError(403, *INACTIVE_ERROR)

    user.failed_login_attempts = 0
    user.locked_until = None
    user.last_login_at = now
    rate_limit.clear_job_failures(payload.job_id)
    record_audit(db, user.id, "login", "auth", user.id, request=request)
    return _issue_tokens(db, user, request)


@router.post("/refresh", response_model=TokenResponse)
def refresh(payload: RefreshRequest, request: Request, db: Session = Depends(get_db)):
    token_hash = hash_token(payload.refresh_token)
    row = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == token_hash))
    now = now_utc()
    expired = AppError(401, "Your session has expired. Please sign in again.", "invalid_refresh_token")
    if row is None or row.expires_at <= now:
        raise expired
    user = db.get(User, row.user_id)
    if row.revoked_at is not None:
        # A rotated token used again means it was copied: end every session of this user.
        if user is not None and (now - row.revoked_at) > REUSE_GRACE:
            end_all_sessions(db, user)
            record_audit(db, user.id, "refresh_reuse", "auth", user.id, request=request)
            db.commit()
        raise expired
    if user is None or user.status != "active":
        raise AppError(401, *INACTIVE_ERROR)

    # Atomic claim: when the same token arrives twice at once, only one request wins.
    claimed = db.execute(
        update(RefreshToken)
        .where(RefreshToken.id == row.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
        .execution_options(synchronize_session=False)
    )
    if claimed.rowcount != 1:
        db.rollback()
        raise expired
    access_token, expires_in = create_access_token(user.id, token_version=user.token_version)
    raw_refresh = generate_opaque_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=hash_token(raw_refresh),
            expires_at=refresh_expiry(),
            user_agent=(request.headers.get("user-agent") or "")[:255],
            ip_address=request.client.host if request.client else None,
        )
    )
    db.commit()
    return TokenResponse(
        access_token=access_token,
        refresh_token=raw_refresh,
        expires_in=expires_in,
        user=me_payload(db, user),
    )


@router.post("/logout", response_model=MessageResponse)
def logout(
    payload: LogoutRequest,
    request: Request,
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
):
    """Sign out. The refresh token alone is enough, so an expired access token still signs out."""
    now = now_utc()
    if payload.refresh_token:
        row = db.scalar(
            select(RefreshToken).where(RefreshToken.token_hash == hash_token(payload.refresh_token))
        )
        if row is None:
            return MessageResponse(message="You have been signed out.")
        if row.revoked_at is None:
            row.revoked_at = now
        record_audit(db, row.user_id, "logout", "auth", row.user_id, request=request)
        db.commit()
        return MessageResponse(message="You have been signed out.")

    # No refresh token: sign out everywhere, which needs a valid access token.
    current_user = get_current_user(credentials, db)
    end_all_sessions(db, current_user)
    record_audit(db, current_user.id, "logout", "auth", current_user.id, request=request)
    db.commit()
    return MessageResponse(message="You have been signed out.")


def _refuse_if_supabase() -> None:
    if supabase_auth.enabled():
        raise AppError(400, "Passwords are changed in Supabase, not in the CRM.", "password_managed_in_supabase")


@router.post("/forgot-password", response_model=ForgotPasswordResponse)
def forgot_password(payload: ForgotPasswordRequest, request: Request, db: Session = Depends(get_db)):
    _refuse_if_supabase()
    rate_limit.check_request_rate(request, "forgot", settings.forgot_password_per_ip, 600)
    email = str(payload.email).strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    reset_token: str | None = None
    if user is not None and user.status == "active":
        reset_token = generate_opaque_token()
        db.add(
            PasswordResetToken(
                user_id=user.id,
                token_hash=hash_token(reset_token),
                expires_at=reset_expiry(),
            )
        )
        record_audit(db, user.id, "password_reset_requested", "auth", user.id)
        db.commit()

    response = ForgotPasswordResponse(
        message="If this email is registered, a password reset link has been sent."
    )
    # Email delivery is not connected yet. In development the token is returned so the
    # reset flow can be tested; production never exposes it.
    if not settings.is_production and reset_token:
        response.reset_token = reset_token
    return response


@router.post("/reset-password", response_model=MessageResponse)
def reset_password(payload: ResetPasswordRequest, request: Request, db: Session = Depends(get_db)):
    _refuse_if_supabase()
    row = db.scalar(
        select(PasswordResetToken).where(PasswordResetToken.token_hash == hash_token(payload.token))
    )
    now = now_utc()
    if row is None or row.used_at is not None or row.expires_at <= now:
        raise AppError(400, "This reset link is invalid or has expired. Please request a new one.", "invalid_reset_token")
    user = db.get(User, row.user_id)
    if user is None or user.status != "active":
        raise AppError(400, "This account is not active. Please contact your administrator.", "account_inactive")

    user.password_hash = hash_password(payload.new_password)
    user.failed_login_attempts = 0
    user.locked_until = None
    # This link and any other open reset links of the user are used up.
    db.execute(
        update(PasswordResetToken)
        .where(PasswordResetToken.user_id == user.id, PasswordResetToken.used_at.is_(None))
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    )
    row.used_at = now
    end_all_sessions(db, user)
    record_audit(db, user.id, "password_reset", "auth", user.id, request=request)
    commit_or_conflict(db)
    return MessageResponse(message="Your password has been updated. You can sign in now.")


@router.get("/me", response_model=UserMe)
def me(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return me_payload(db, current_user)


@router.get("/me/account", response_model=AccountOut)
def my_account(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Read-only details of the signed-in user and their linked employee record."""
    employee = current_user.employee
    branch = current_user.branch or (employee.branch if employee is not None else None)
    employee_payload: AccountEmployeeOut | None = None
    if employee is not None:
        employee_payload = AccountEmployeeOut(
            employee_code=employee.employee_code,
            full_name=employee.full_name,
            phone=employee.phone,
            email=employee.email,
            department=employee.department.name if employee.department else None,
            designation=employee.designation.name if employee.designation else None,
            branch=branch.name if branch else None,
            joining_date=employee.joining_date,
            date_of_birth=employee.date_of_birth,
            gender=employee.gender,
            address=employee.address,
            total_experience_years=(
                float(employee.total_experience_years)
                if employee.total_experience_years is not None
                else None
            ),
            real_estate_experience_years=(
                float(employee.real_estate_experience_years)
                if employee.real_estate_experience_years is not None
                else None
            ),
            basic_salary=float(employee.basic_salary or 0),
            status=employee.status,
        )
    return AccountOut(
        id=current_user.id,
        name=current_user.name,
        email=current_user.email,
        job_id=current_user.job_id,
        role_name=current_user.role.name if current_user.role else "",
        status=current_user.status,
        branch=branch.name if branch else None,
        last_login_at=current_user.last_login_at,
        created_at=current_user.created_at,
        has_avatar=has_avatar(db, current_user.id),
        employee=employee_payload,
    )


@router.get("/me/avatar")
def my_avatar(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    attachment = get_avatar_attachment(db, current_user.id)
    if attachment is None:
        raise AppError(404, "No profile picture uploaded.", "not_found")
    path = avatar_file_path(attachment.stored_name)
    if attachment.mime_type not in AVATAR_MIME_TYPES or not path.exists():
        raise AppError(404, "The profile picture file is missing. Please upload it again.", "file_missing")
    return FileResponse(
        path,
        media_type=attachment.mime_type,
        headers={
            "Cache-Control": "private, no-cache",
            "Content-Disposition": 'inline; filename="avatar"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/me/avatar", response_model=UserMe)
async def upload_my_avatar(
    request: Request,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    old_names: list[str] = []
    new_name: str | None = None
    try:
        data = await read_avatar_upload(file)
        attachment, old_names = save_avatar(db, current_user.id, file, data)
        new_name = attachment.stored_name
        record_audit(
            db,
            current_user.id,
            "update",
            "user_avatar",
            current_user.id,
            new_values={"filename": attachment.filename, "size_bytes": attachment.size_bytes},
            request=request,
        )
        db.commit()
    except Exception:
        db.rollback()
        if new_name:
            unlink_avatar_files([new_name])
        raise
    finally:
        await file.close()
    unlink_avatar_files(old_names)
    db.refresh(current_user)
    return me_payload(db, current_user)


@router.delete("/me/avatar", response_model=UserMe)
def delete_my_avatar(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    old_names = delete_avatar(db, current_user.id)
    if old_names:
        record_audit(
            db,
            current_user.id,
            "delete",
            "user_avatar",
            current_user.id,
            request=request,
        )
        db.commit()
        unlink_avatar_files(old_names)
    return me_payload(db, current_user)
