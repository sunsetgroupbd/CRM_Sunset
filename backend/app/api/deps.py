from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.errors import AppError
from app.core.permissions import ensure_permission, get_permissions
from app.core.security import decode_access_token
from app.models import Module, User
from app.schemas.auth import UserMe
from app.services.account import has_avatar

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or not credentials.credentials:
        raise AppError(401, "Please sign in to continue.", "not_authenticated")
    try:
        payload = decode_access_token(credentials.credentials)
    except Exception:
        raise AppError(401, "Your session has expired. Please sign in again.", "invalid_token")
    user = db.get(User, payload["sub"])
    if user is None or user.status != "active":
        raise AppError(401, "This account is not active. Please contact your administrator.", "account_inactive")
    # Tokens issued before a password change or reset carry an older version.
    if int(payload.get("tv", 0)) != int(user.token_version or 0):
        raise AppError(401, "Your session has expired. Please sign in again.", "invalid_token")
    return user


def require_permission(group: str, action: str):
    def dependency(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> User:
        ensure_permission(db, user, group, action)
        return user

    return dependency


def me_payload(db: Session, user: User) -> UserMe:
    permissions = get_permissions(db, user.role_id)
    enabled_modules = db.query(Module.code).filter(Module.is_enabled.is_(True)).all()
    return UserMe(
        id=user.id,
        name=user.name,
        email=user.email,
        role_id=user.role_id,
        role_name=user.role.name if user.role else "",
        branch_id=user.branch_id,
        employee_id=user.employee_id,
        status=user.status,
        permissions=permissions,
        modules=[row[0] for row in enabled_modules],
        has_avatar=has_avatar(db, user.id),
    )
