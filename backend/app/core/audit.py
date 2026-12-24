from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import Request
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.models import AuditLog


def to_serializable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, dict):
        return {k: to_serializable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_serializable(v) for v in value]
    return value


# Columns that must never be copied into an audit row (secrets and login counters).
SENSITIVE_KEYS = frozenset(
    {
        "password_hash",
        "token_hash",
        "encrypted_value",
        "failed_login_attempts",
        "locked_until",
        "token_version",
    }
)


def model_to_dict(obj: Any) -> dict[str, Any]:
    mapper = inspect(obj).mapper
    return {
        column.key: to_serializable(getattr(obj, column.key))
        for column in mapper.column_attrs
        if column.key not in SENSITIVE_KEYS
    }


def _redact(values: Any) -> Any:
    if isinstance(values, dict):
        return {key: _redact(value) for key, value in values.items() if key not in SENSITIVE_KEYS}
    return values


def record_audit(
    db: Session,
    user_id: str | None,
    action: str,
    entity_type: str,
    entity_id: str | None = None,
    old_values: dict | None = None,
    new_values: dict | None = None,
    request: Request | None = None,
) -> AuditLog:
    log = AuditLog(
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        old_values=_redact(to_serializable(old_values)) if old_values else None,
        new_values=_redact(to_serializable(new_values)) if new_values else None,
        ip_address=(request.client.host if request and request.client else None),
        user_agent=(request.headers.get("user-agent", "")[:255] if request else None),
    )
    db.add(log)
    return log
