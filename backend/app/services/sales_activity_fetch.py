"""Pull sales activity from the Sunset Call Dashboard.

Two read-only feeds next to the meetings one (same base URL and ``X-API-Key``):

* ``GET .../lead-exchanges``: every time a lead moved from one employee to another;
* ``GET .../lead-dials``: every dial on a lead from the CRM (also after it left New Assignment);
* ``GET .../junk-leads``: leads marked junk, waiting or given out.

Real exchange row (Dec 2026): ``{"id", "crm_lead_id", "crm_lead_code", "kind": "team",
"from_job_id", "to_job_id", "by_admin_job_id", "at"}``. Dial and junk rows are not seen yet.

Both take ``date_from`` / ``date_to`` (at most 366 days), ``updated_since``, ``page`` and
``page_size`` and answer ``{"items": [...], "total", "page", "page_size"}``.

The Dashboard has not published the fields of a row yet, so each field is read from the
first of several likely names (``FIELDS``) and the whole row is kept in ``raw``. When the
real names are known, adjust ``FIELDS`` and call ``reparse_all`` to re-read stored rows.

Runs with the meeting fetch (every ``CALL_DASHBOARD_FETCH_MINUTES``) and on the Sales
Activity page's Refresh button.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.v1.crm.common import try_clean_mobile
from app.core.audit import record_audit
from app.core.clock import local_today
from app.core.config import settings
from app.core.database import now_utc
from app.models import CrmLead, CrmSalesActivity, CrmSetting, Employee, User
from app.services import meeting_fetch
from app.services.meeting_fetch import WINDOW_DAYS, FetchError, _parse_time, date_windows

log = logging.getLogger("app.sales_activity_fetch")

STATE_KEY = "sales_activity_fetch_state"
ENDPOINTS = {"exchange": "lead-exchanges", "dial": "lead-dials", "junk": "junk-leads"}
KINDS = tuple(ENDPOINTS)

# Likely field names, first match wins. "a.b" reads a nested object.
COMMON = {
    "external_id": ("external_id", "id", "uuid", "exchange_id", "dial_id", "call_id"),
    "crm_lead_id": ("crm_lead_id", "lead.crm_lead_id", "customer.crm_lead_id", "lead_id"),
    "lead_code": ("crm_lead_code", "lead_code", "lead.lead_code", "customer.lead_code"),
    "customer_name": ("customer_name", "lead_name", "name", "lead.name", "customer.name"),
    "customer_mobile": ("mobile", "customer_mobile", "lead_mobile", "phone", "number", "lead.mobile", "customer.mobile"),
    "note": ("note", "reason", "remarks", "comment"),
    "updated_at": ("updated_at", "modified_at"),
    "deleted": ("deleted", "is_deleted"),
}
FIELDS: dict[str, dict[str, tuple[str, ...]]] = {
    "exchange": {
        **COMMON,
        "job_id": ("to_job_id", "to_employee_id", "to.job_id", "to_employee.job_id", "new_job_id", "receiver_job_id"),
        "employee_name": ("to_name", "to_employee_name", "to.name", "to_employee.name", "receiver_name"),
        "from_job_id": ("from_job_id", "from_employee_id", "from.job_id", "from_employee.job_id", "old_job_id"),
        "from_name": ("from_name", "from_employee_name", "from.name", "from_employee.name"),
        "by_job_id": ("by_admin_job_id", "by_job_id", "admin_job_id", "by.job_id"),
        "by_name": ("by_admin_name", "by_name", "admin_name", "by.name"),
        "happened_at": ("exchanged_at", "moved_at", "transferred_at", "at", "time", "created_at"),
        "result": ("kind", "type", "status", "exchange_type"),
    },
    "junk": {
        **COMMON,
        "job_id": ("holder_job_id", "current_job_id", "to_job_id", "given_to_job_id", "assigned_job_id", "job_id"),
        "employee_name": ("holder_name", "current_name", "to_name", "given_to_name", "assigned_name", "employee_name"),
        "from_job_id": ("from_job_id", "junked_by_job_id", "marked_by_job_id", "owner_job_id", "previous_job_id"),
        "from_name": ("from_name", "junked_by_name", "marked_by_name", "owner_name", "previous_name"),
        "by_job_id": ("by_admin_job_id", "given_by_job_id", "by_job_id", "admin_job_id"),
        "by_name": ("by_admin_name", "given_by_name", "by_name", "admin_name"),
        "happened_at": ("junked_at", "marked_at", "at", "time", "created_at"),
        "result": ("status", "state", "kind"),
    },
    "dial": {
        **COMMON,
        "job_id": ("job_id", "caller_job_id", "employee_id", "caller.job_id", "employee.job_id"),
        "employee_name": ("employee_name", "caller_name", "caller.name", "employee.name"),
        "happened_at": ("dialed_at", "called_at", "call_time", "started_at", "dial_time", "at", "time", "created_at"),
        "duration_sec": ("duration_sec", "duration_seconds", "talk_time_sec", "duration", "talk_time"),
        "result": ("result", "status", "outcome", "call_status", "call_result"),
        "connected": ("connected", "is_connected", "answered", "received"),
    },
}
CONNECTED_WORDS = {"connected", "answered", "received", "success", "picked"}
NOT_CONNECTED_WORDS = {"not_connected", "no_answer", "unanswered", "missed", "busy", "not_received", "failed", "rejected", "switched_off"}

_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# State
# --------------------------------------------------------------------------- #
def _load_state(db: Session) -> dict[str, Any]:
    row = db.scalar(select(CrmSetting).where(CrmSetting.key == STATE_KEY))
    return dict(row.value) if row and isinstance(row.value, dict) else {}


def _save_state(db: Session, state: dict[str, Any]) -> None:
    row = db.scalar(select(CrmSetting).where(CrmSetting.key == STATE_KEY))
    if row is None:
        row = CrmSetting(key=STATE_KEY, description="Last pull of lead exchanges and dials from the Call Dashboard.")
        db.add(row)
    row.value = state


def status(db: Session) -> dict[str, Any]:
    state = _load_state(db)
    configured = meeting_fetch.configured()
    return {
        "configured": configured,
        "source": meeting_fetch.source_host(),
        "interval_minutes": settings.call_dashboard_fetch_minutes,
        "status": state.get("status") if configured else "not_configured",
        "last_attempt_at": state.get("last_attempt_at"),
        "last_success_at": state.get("last_success_at"),
        "error": state.get("error") if configured else None,
        "result": state.get("result"),
    }


# --------------------------------------------------------------------------- #
# Reading a Dashboard row
# --------------------------------------------------------------------------- #
def _get(raw: dict, path: str) -> Any:
    value: Any = raw
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _first(raw: dict, names: tuple[str, ...]) -> Any:
    for name in names:
        value = _get(raw, name)
        if value not in (None, ""):
            return value
    return None


def _text(value: Any, limit: int) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    return text[:limit] or None


def _seconds(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return max(0, int(value))
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if ":" in text:  # "01:25" or "00:01:25"
            try:
                parts = [int(part) for part in text.split(":")]
            except ValueError:
                return None
            total = 0
            for part in parts:
                total = total * 60 + part
            return total
        try:
            return max(0, int(float(text)))
        except ValueError:
            return None
    return None


def _connected(raw_flag: Any, result: str | None, duration: int | None) -> bool | None:
    if isinstance(raw_flag, bool):
        return raw_flag
    if isinstance(raw_flag, (int, str)) and str(raw_flag).strip().lower() in ("1", "true", "yes"):
        return True
    if isinstance(raw_flag, (int, str)) and str(raw_flag).strip().lower() in ("0", "false", "no"):
        return False
    word = (result or "").strip().lower().replace(" ", "_").replace("-", "_")
    if word in NOT_CONNECTED_WORDS:
        return False
    if word in CONNECTED_WORDS:
        return True
    return None if duration is None else duration > 0


def _utc_naive(value: Any) -> datetime | None:
    parsed = _parse_time(value)
    return parsed.replace(tzinfo=None, microsecond=0) if parsed else None


def parse(kind: str, raw: dict) -> dict[str, Any]:
    names = FIELDS[kind]
    got = {key: _first(raw, options) for key, options in names.items()}
    duration = _seconds(got.get("duration_sec"))
    result = _text(got.get("result"), 60)
    happened = _utc_naive(got.get("happened_at"))
    return {
        "external_id": _text(got["external_id"], 64),
        "crm_lead_id": _text(got["crm_lead_id"], 36),
        "lead_code": _text(got["lead_code"], 40),
        "customer_name": _text(got["customer_name"], 150),
        "customer_mobile": _text(got["customer_mobile"], 30),
        "job_id": _text(got.get("job_id"), 30),
        "employee_name": _text(got.get("employee_name"), 150),
        "from_job_id": _text(got.get("from_job_id"), 30),
        "from_name": _text(got.get("from_name"), 150),
        "by_job_id": _text(got.get("by_job_id"), 30),
        "by_name": _text(got.get("by_name"), 150),
        "happened_at": happened,
        "duration_sec": duration,
        "result": result,
        "connected": _connected(got.get("connected"), result, duration) if kind == "dial" else None,
        "note": _text(got["note"], 5000),
        "updated_at": _utc_naive(got["updated_at"]) or happened,
        "deleted": got["deleted"] is True or str(got["deleted"]).lower() == "true",
    }


# --------------------------------------------------------------------------- #
# Saving
# --------------------------------------------------------------------------- #
class _Lookup:
    def __init__(self, db: Session):
        self.db = db
        self.users: dict[str, User | None] = {}

    def user(self, job_id: str | None) -> User | None:
        if not job_id:
            return None
        key = job_id.strip().upper()
        if key not in self.users:
            self.users[key] = self.db.scalar(
                select(User).join(Employee, User.employee_id == Employee.id).where(func.upper(Employee.employee_code) == key)
            )
        return self.users[key]

    def lead(self, data: dict[str, Any]) -> CrmLead | None:
        if data["crm_lead_id"]:
            found = self.db.get(CrmLead, data["crm_lead_id"])
            if found:
                return found
        if data["lead_code"]:
            found = self.db.scalar(select(CrmLead).where(func.upper(CrmLead.lead_code) == data["lead_code"].upper()))
            if found:
                return found
        mobile = try_clean_mobile(data["customer_mobile"])
        if mobile:
            return self.db.scalar(
                select(CrmLead)
                .where(or_(CrmLead.mobile == mobile, CrmLead.secondary_phone == mobile))
                .order_by(CrmLead.is_deleted, CrmLead.created_at.desc())
                .limit(1)
            )
        return None


def _apply(row: CrmSalesActivity, data: dict[str, Any], raw: dict, lookup: _Lookup) -> None:
    lead = lookup.lead(data)
    user = lookup.user(data["job_id"])
    source = lookup.user(data["from_job_id"])
    admin = lookup.user(data["by_job_id"])
    row.lead_id = lead.id if lead else None
    row.lead_code = lead.lead_code if lead else data["lead_code"]
    row.customer_name = data["customer_name"] or (lead.name if lead else None)
    mobile = data["customer_mobile"]
    row.customer_mobile = (try_clean_mobile(mobile) or mobile)[:20] if mobile else (lead.mobile if lead else None)
    row.user_id = user.id if user else None
    row.job_id = user.employee.employee_code if user and user.employee else data["job_id"]
    row.employee_name = data["employee_name"] or (user.name if user else None)
    row.from_user_id = source.id if source else None
    row.from_job_id = source.employee.employee_code if source and source.employee else data["from_job_id"]
    row.from_name = data["from_name"] or (source.name if source else None)
    row.by_user_id = admin.id if admin else None
    row.by_job_id = admin.employee.employee_code if admin and admin.employee else data["by_job_id"]
    row.by_name = data["by_name"] or (admin.name if admin else None)
    row.happened_at = data["happened_at"]
    row.duration_sec = data["duration_sec"]
    row.result = data["result"]
    row.connected = data["connected"]
    row.note = data["note"]
    row.raw = raw
    row.is_deleted = data["deleted"]
    row.source_updated_at = data["updated_at"]


def upsert_activity(db: Session, kind: str, raws: list[Any]) -> dict[str, Any]:
    """Save Dashboard rows of one kind. Flushes but does not commit."""
    lookup = _Lookup(db)
    counts = {"received": len(raws), "created": 0, "updated": 0, "skipped": 0}
    errors: list[dict[str, Any]] = []
    for raw in raws:
        if not isinstance(raw, dict):
            errors.append({"external_id": None, "error": "not an object"})
            continue
        data = parse(kind, raw)
        if not data["external_id"]:
            errors.append({"external_id": None, "error": "no id"})
            continue
        row = db.scalar(
            select(CrmSalesActivity).where(CrmSalesActivity.kind == kind, CrmSalesActivity.external_id == data["external_id"])
        )
        if row is not None and (row.removed_at is not None or row.raw == raw):
            counts["skipped"] += 1
            continue
        if (
            row is not None
            and row.source_updated_at
            and data["updated_at"]
            and data["updated_at"] < row.source_updated_at
        ):
            counts["skipped"] += 1
            continue
        try:
            with db.begin_nested():
                created = row is None
                if row is None:
                    row = CrmSalesActivity(kind=kind, external_id=data["external_id"])
                    db.add(row)
                _apply(row, data, raw, lookup)
                db.flush()
            counts["created" if created else "updated"] += 1
        except Exception:
            log.exception("Sales activity %s %s could not be saved", kind, data["external_id"])
            errors.append({"external_id": data["external_id"], "error": "could not be saved"})
    return {**counts, "errors": errors}


def reparse_all(db: Session) -> int:
    """Re-read every stored row from its raw copy (after changing ``FIELDS``). Commits."""
    lookup = _Lookup(db)
    count = 0
    for row in db.scalars(select(CrmSalesActivity).where(CrmSalesActivity.removed_at.is_(None))).all():
        if isinstance(row.raw, dict):
            _apply(row, parse(row.kind, row.raw), row.raw, lookup)
            count += 1
    db.commit()
    return count


# --------------------------------------------------------------------------- #
# Fetch
# --------------------------------------------------------------------------- #
def fetch_activity(db: Session, *, trigger: str, actor_id: str | None = None) -> dict[str, Any]:
    """Pull and save lead exchanges and dials. Returns the same shape as ``status``."""
    if not meeting_fetch.configured():
        return status(db)
    if not _lock.acquire(blocking=False):
        return {**status(db), "status": "running"}
    try:
        state = _load_state(db)
        now = now_utc()
        if trigger == "manual" and state.get("last_attempt_at") and state.get("status") == "ok":
            last = datetime.fromisoformat(state["last_attempt_at"])
            if (now - last).total_seconds() < meeting_fetch.MANUAL_MIN_SECONDS:
                return status(db)
        state["last_attempt_at"] = now.isoformat(timespec="seconds")
        today = local_today(db)
        result: dict[str, Any] = {}
        downloads: dict[str, tuple[list[Any], datetime | None]] = {}
        try:
            for kind, endpoint in ENDPOINTS.items():
                kind_state = state.get(kind) or {}
                since = _parse_time(kind_state.get("cursor"))
                backfill = not kind_state.get("backfilled")
                start = settings.call_dashboard_history_from if backfill else today - timedelta(days=WINDOW_DAYS - 1)
                windows = date_windows(min(start, today), today + timedelta(days=1))
                downloads[kind] = meeting_fetch._download(
                    None if backfill or since is None else since - meeting_fetch.OVERLAP,
                    windows,
                    meeting_fetch.integrations_url(endpoint),
                )
        except FetchError as exc:
            state.update(status="error", error=str(exc))
            _save_state(db, state)
            db.commit()
            log.warning("Sales activity fetch failed: %s", exc)
            return status(db)

        for kind, (raws, newest) in downloads.items():
            part = upsert_activity(db, kind, raws)
            errors = part.pop("errors")
            result[kind] = {**part, "error_count": len(errors), "errors": errors[:10]}
            kind_state = dict(state.get(kind) or {})
            since = _parse_time(kind_state.get("cursor"))
            if newest and (since is None or newest > since):
                kind_state["cursor"] = newest.isoformat(timespec="seconds")
            kind_state["backfilled"] = True
            state[kind] = kind_state
        state.update(status="ok", error=None, last_success_at=now.isoformat(timespec="seconds"), result=result)
        _save_state(db, state)
        if any(result[k]["created"] or result[k]["updated"] for k in result):
            record_audit(
                db, actor_id, "sales_activity_fetch", "crm_sales_activity", None,
                new_values={k: {x: v[x] for x in ("received", "created", "updated", "skipped")} for k, v in result.items()}
                | {"trigger": trigger},
            )
        db.commit()
        return status(db)
    except Exception:
        db.rollback()
        log.exception("Sales activity fetch crashed")
        raise
    finally:
        _lock.release()
