"""Ending a user's sessions (password change, reset, deactivation, token reuse)."""

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.database import now_utc
from app.models import RefreshToken, User


def end_all_sessions(db: Session, user: User) -> None:
    """Revoke every refresh token and invalidate every access token of ``user`` (caller commits)."""
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now_utc())
        .execution_options(synchronize_session=False)
    )
    user.token_version = int(user.token_version or 0) + 1
