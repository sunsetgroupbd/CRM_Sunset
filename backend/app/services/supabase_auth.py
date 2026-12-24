"""Sign-in check against the Supabase project (SUPABASE_DB_URL).

Only reads: the Job ID is `public.profiles.employee_id` and the password hash is in
`auth.users.encrypted_password` (bcrypt, same id as the profile). Nothing is written to Supabase.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings


class SupabaseUnavailable(Exception):
    """Supabase could not be reached or answered with an error."""


@dataclass
class SupabaseAccount:
    job_id: str
    full_name: str
    email: str | None
    phone: str | None
    password_hash: str
    active: bool
    role: str = ""
    joining_date: date | None = None
    profile_active: bool = True
    banned: bool = False
    deleted: bool = False


_SELECT = """
    select p.employee_id, p.full_name, coalesce(p.email, u.email) as email, p.mobile_phone,
           u.encrypted_password, p.is_active, u.banned_until, u.deleted_at, p.role, p.joining_date
    from public.profiles p
    join auth.users u on u.id = p.id
"""
_LOOKUP = text(_SELECT + " where upper(trim(p.employee_id)) = :job_id limit 2")
_LOOKUP_ALL = text(_SELECT + " where upper(trim(p.employee_id)) = :job_id order by p.employee_id")
_LOOKUP_EMAIL = text(
    _SELECT + " where lower(coalesce(p.email, u.email)) = :email order by p.employee_id limit 10"
)
_ALL = text(_SELECT + " where coalesce(trim(p.employee_id), '') <> '' order by p.employee_id")

_engine: Engine | None = None


def enabled() -> bool:
    return bool((settings.supabase_db_url or "").strip())


def _clean_url(url: str) -> str:
    """psycopg2 rejects Supabase's `pgbouncer=true` hint, so drop it."""
    parts = urlsplit(url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query) if k.lower() != "pgbouncer"]
    scheme = "postgresql+psycopg2" if parts.scheme in {"postgres", "postgresql"} else parts.scheme
    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _get_engine() -> Engine:
    global _engine
    if _engine is None:
        timeout = settings.supabase_timeout_seconds
        _engine = create_engine(
            _clean_url(settings.supabase_db_url or ""),
            pool_pre_ping=True,
            pool_size=2,
            max_overflow=3,
            pool_recycle=300,
            connect_args={
                "connect_timeout": timeout,
                "options": f"-c statement_timeout={timeout * 1000} -c default_transaction_read_only=on",
            },
        )
    return _engine


def find_account(job_id: str) -> SupabaseAccount | None:
    """The Supabase login for this Job ID, or None. Raises SupabaseUnavailable on any failure."""
    value = (job_id or "").strip().upper()
    if not value:
        return None
    try:
        with _get_engine().connect() as conn:
            rows = conn.execute(_LOOKUP, {"job_id": value}).all()
    except SQLAlchemyError as exc:
        raise SupabaseUnavailable(str(exc.__class__.__name__)) from exc
    if len(rows) != 1:
        # No login, or the same Job ID on two profiles: never guess which person it is.
        return None
    return _account(rows[0])


def list_accounts() -> list[SupabaseAccount]:
    """Every Supabase login that has a Job ID. Raises SupabaseUnavailable on any failure."""
    try:
        with _get_engine().connect() as conn:
            rows = conn.execute(_ALL).all()
    except SQLAlchemyError as exc:
        raise SupabaseUnavailable(str(exc.__class__.__name__)) from exc
    return [_account(row) for row in rows]


def lookup_accounts(job_id: str) -> list[SupabaseAccount]:
    """All Supabase logins for a Job ID (for diagnostics). Read-only."""
    value = (job_id or "").strip().upper()
    if not value:
        return []
    try:
        with _get_engine().connect() as conn:
            rows = conn.execute(_LOOKUP_ALL, {"job_id": value}).all()
    except SQLAlchemyError as exc:
        raise SupabaseUnavailable(str(exc.__class__.__name__)) from exc
    return [_account(row) for row in rows]


def find_accounts_by_email(email: str) -> list[SupabaseAccount]:
    """Supabase logins using this email (for diagnostics). Read-only."""
    value = (email or "").strip().lower()
    if not value:
        return []
    try:
        with _get_engine().connect() as conn:
            rows = conn.execute(_LOOKUP_EMAIL, {"email": value}).all()
    except SQLAlchemyError as exc:
        raise SupabaseUnavailable(str(exc.__class__.__name__)) from exc
    return [_account(row) for row in rows]


def _account(row) -> SupabaseAccount:
    now = datetime.now(timezone.utc)
    profile_active = bool(row.is_active)
    banned = row.banned_until is not None and _aware(row.banned_until) > now
    deleted = row.deleted_at is not None
    return SupabaseAccount(
        job_id=str(row.employee_id).strip(),
        full_name=(row.full_name or "").strip() or str(row.employee_id).strip(),
        email=(row.email or "").strip().lower() or None,
        phone=(row.mobile_phone or "").strip() or None,
        password_hash=row.encrypted_password or "",
        active=profile_active and not banned and not deleted,
        role=(row.role or "").strip().upper(),
        joining_date=row.joining_date,
        profile_active=profile_active,
        banned=banned,
        deleted=deleted,
    )


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
