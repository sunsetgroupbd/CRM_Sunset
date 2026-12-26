"""Pull meetings from the Sunset Call Dashboard API.

``GET CALL_DASHBOARD_MEETINGS_URL`` with the ``X-API-Key`` header. Each meeting uses the
same fields as the push API (``docs/meeting-sync-api.md``) and is saved by the same upsert:
no duplicates, older copies skipped, ``deleted: true`` hides.

Runs every ``CALL_DASHBOARD_FETCH_MINUTES`` from the app's lifespan, and on demand from the
Meetings page's Refresh button. Off (``not_configured``) while no API key is set.

The response may be a list of meetings or an object holding them under ``meetings``,
``items``, ``data`` or ``results``. Further pages are followed through ``next`` /
``next_url`` / ``links.next``, ``next_cursor`` or ``page`` + ``total_pages``.
``updated_since`` (ISO time) is sent so the Dashboard can return only changes; if it
ignores it, the full list is fetched and unchanged meetings are simply skipped.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.core.clock import local_today
from app.core.config import settings
from app.core.database import SessionLocal, now_utc
from app.models import CrmSetting

log = logging.getLogger("app.meeting_fetch")

STATE_KEY = "meeting_fetch_state"
BATCH = 200
MAX_PAGES = 100
OVERLAP = timedelta(minutes=10)  # re-read a little before the last change, in case clocks differ
MANUAL_MIN_SECONDS = 15
WINDOW_DAYS = 366
PAGE_SIZE = 500
LIST_KEYS = ("meetings", "items", "data", "results")

_lock = threading.Lock()


class FetchError(Exception):
    pass


def configured() -> bool:
    return bool((settings.call_dashboard_api_key or "").strip() and settings.call_dashboard_meetings_url)


def source_host() -> str | None:
    return urlparse(settings.call_dashboard_meetings_url).hostname if settings.call_dashboard_meetings_url else None


def _load_state(db: Session) -> dict[str, Any]:
    row = db.scalar(select(CrmSetting).where(CrmSetting.key == STATE_KEY))
    return dict(row.value) if row and isinstance(row.value, dict) else {}


def _save_state(db: Session, state: dict[str, Any]) -> None:
    row = db.scalar(select(CrmSetting).where(CrmSetting.key == STATE_KEY))
    if row is None:
        row = CrmSetting(key=STATE_KEY, description="Last pull of meetings from the Call Dashboard.")
        db.add(row)
    row.value = state


def status(db: Session) -> dict[str, Any]:
    state = _load_state(db)
    return {
        "configured": configured(),
        "source": source_host(),
        "interval_minutes": settings.call_dashboard_fetch_minutes,
        "status": state.get("status") if configured() else "not_configured",
        "last_attempt_at": state.get("last_attempt_at"),
        "last_success_at": state.get("last_success_at"),
        "error": state.get("error") if configured() else None,
        "result": state.get("result"),
    }


def _extract(body: Any) -> tuple[list[Any], Any]:
    """Meetings in one response, plus the raw object (for paging)."""
    if isinstance(body, list):
        return body, None
    if isinstance(body, dict):
        for key in LIST_KEYS:
            value = body.get(key)
            if isinstance(value, list):
                return value, body
            if isinstance(value, dict):  # e.g. {"data": {"meetings": [...]}}
                for inner in LIST_KEYS:
                    if isinstance(value.get(inner), list):
                        return value[inner], {**body, **value}
    raise FetchError("The Call Dashboard sent a response without a list.")


def _next_request(body: Any, url: str, params: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    if not isinstance(body, dict):
        return None
    links = body.get("links") if isinstance(body.get("links"), dict) else {}
    next_url = body.get("next") or body.get("next_url") or links.get("next")
    if isinstance(next_url, str) and next_url:
        return urljoin(url, next_url), {}
    cursor = body.get("next_cursor") or body.get("cursor_next")
    if cursor:
        return url, {**params, "cursor": cursor}
    page, pages = body.get("page"), body.get("total_pages") or body.get("pages")
    if isinstance(page, int) and isinstance(pages, int) and page < pages:
        return url, {**params, "page": page + 1}
    if body.get("has_more") is True and isinstance(page, int):
        return url, {**params, "page": page + 1}
    total, size = body.get("total"), body.get("page_size")
    if isinstance(page, int) and isinstance(total, int) and isinstance(size, int) and size > 0 and page * size < total:
        return url, {**params, "page": page + 1}
    return None


def date_windows(start: date, end: date) -> list[tuple[date, date]]:
    """Split start..end into spans the Dashboard accepts (it allows at most 366 days per request)."""
    spans = []
    while start <= end:
        stop = min(end, start + timedelta(days=WINDOW_DAYS - 1))
        spans.append((start, stop))
        start = stop + timedelta(days=1)
    return spans


def _parse_time(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone(timedelta(hours=6)))
    return parsed.astimezone(timezone.utc)


def _error_detail(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    return f": {detail.strip().rstrip('.')}" if isinstance(detail, str) and detail.strip() else ""


def integrations_url(endpoint: str) -> str:
    """Another Dashboard integration endpoint next to the meetings one (e.g. ``lead-dials``)."""
    return settings.call_dashboard_meetings_url.rstrip("/").rsplit("/", 1)[0] + "/" + endpoint


def _download(
    since: datetime | None, windows: list[tuple[date, date]], url: str | None = None
) -> tuple[list[Any], datetime | None]:
    base_url = url or settings.call_dashboard_meetings_url
    headers = {"X-API-Key": (settings.call_dashboard_api_key or "").strip(), "Accept": "application/json"}
    base: dict[str, Any] = {"page_size": PAGE_SIZE}
    if since is not None:
        base["updated_since"] = since.isoformat(timespec="seconds").replace("+00:00", "Z")
    meetings: list[Any] = []
    newest: datetime | None = None
    host = source_host()
    try:
        with httpx.Client(timeout=settings.call_dashboard_timeout_seconds, follow_redirects=True) as client:
            for date_from, date_to in windows:
                url = base_url
                params = {**base, "date_from": date_from.isoformat(), "date_to": date_to.isoformat()}
                for _ in range(MAX_PAGES):
                    response = client.get(url, headers=headers, params=params or None)
                    if response.status_code in (401, 403):
                        raise FetchError(f"The Call Dashboard refused the API key ({response.status_code}).")
                    if response.status_code >= 400:
                        raise FetchError(
                            f"The Call Dashboard answered with an error ({response.status_code}){_error_detail(response)}."
                        )
                    try:
                        body = response.json()
                    except ValueError:
                        raise FetchError("The Call Dashboard did not send JSON.") from None
                    items, raw = _extract(body)
                    meetings.extend(items)
                    for item in items:
                        changed = _parse_time(item.get("updated_at")) if isinstance(item, dict) else None
                        if changed and (newest is None or changed > newest):
                            newest = changed
                    following = _next_request(raw, url, params)
                    if following is None or not items:
                        break
                    url, params = following
    except FetchError:
        raise
    except httpx.ConnectError as exc:
        text = str(exc).lower()
        dns_signs = ("getaddrinfo", "name or service not known", "nodename", "could not be resolved", "name resolution")
        if any(sign in text for sign in dns_signs):
            raise FetchError(f"Could not find {host}. Check the Call Dashboard address.") from None
        raise FetchError(f"Could not connect to {host}.") from None
    except httpx.TimeoutException:
        raise FetchError(f"{host} did not answer in time.") from None
    except httpx.HTTPError:
        raise FetchError(f"Could not reach {host}.") from None
    return meetings, newest


def fetch_meetings(db: Session, *, trigger: str, actor_id: str | None = None) -> dict[str, Any]:
    """Pull and save meetings. Returns the same shape as ``status``."""
    from app.api.v1.crm.meetings import upsert_meetings  # avoid an import cycle

    if not configured():
        return status(db)
    if not _lock.acquire(blocking=False):
        return {**status(db), "status": "running"}
    try:
        state = _load_state(db)
        now = now_utc()
        if trigger == "manual" and state.get("last_attempt_at"):
            last = datetime.fromisoformat(state["last_attempt_at"])
            if (now - last).total_seconds() < MANUAL_MIN_SECONDS and state.get("status") == "ok":
                return status(db)

        since = _parse_time(state.get("cursor"))
        state["last_attempt_at"] = now.isoformat(timespec="seconds")
        today = local_today(db)
        # First run: every meeting date from the history start; later runs: changes within a
        # year either side of today (the Dashboard filters by meeting date, 366 days at a time).
        backfill = not state.get("backfilled")
        start = settings.call_dashboard_history_from if backfill else today - timedelta(days=WINDOW_DAYS - 1)
        windows = date_windows(min(start, today), today + timedelta(days=WINDOW_DAYS - 1))
        try:
            raws, newest = _download(None if backfill or since is None else since - OVERLAP, windows)
        except FetchError as exc:
            state.update(status="error", error=str(exc))
            _save_state(db, state)
            db.commit()
            log.warning("Meeting fetch failed: %s", exc)
            return status(db)

        keys = ("received", "created", "updated", "skipped", "leads_created", "leads_updated")
        totals: dict[str, Any] = {**dict.fromkeys(keys, 0), "errors": []}
        for start in range(0, len(raws), BATCH):
            part = upsert_meetings(db, raws[start:start + BATCH], actor_id)
            for key in keys:
                totals[key] += part[key]
            totals["errors"].extend(part["errors"])
        errors = totals["errors"]
        totals["error_count"] = len(errors)
        totals["errors"] = errors[:20]
        if newest and (since is None or newest > since):
            state["cursor"] = newest.isoformat(timespec="seconds")
        state.update(status="ok", error=None, last_success_at=now.isoformat(timespec="seconds"), result=totals, backfilled=True)
        _save_state(db, state)
        if totals["created"] or totals["updated"]:
            record_audit(
                db, actor_id, "meeting_fetch", "crm_meeting", None,
                new_values={k: totals[k] for k in (*keys, "error_count")} | {"trigger": trigger},
            )
        db.commit()
        return status(db)
    except Exception:
        db.rollback()
        log.exception("Meeting fetch crashed")
        raise
    finally:
        _lock.release()


def _scheduled_run() -> None:
    from app.services import sales_activity_fetch

    with SessionLocal() as db:
        fetch_meetings(db, trigger="schedule")
    with SessionLocal() as db:
        sales_activity_fetch.fetch_activity(db, trigger="schedule")


async def run_schedule() -> None:
    """Background loop started from the app lifespan when an API key is set."""
    await asyncio.sleep(15)
    while True:
        try:
            await asyncio.to_thread(_scheduled_run)
        except Exception:  # keep the loop alive; the error is logged
            log.exception("Scheduled meeting fetch failed")
        await asyncio.sleep(max(1, settings.call_dashboard_fetch_minutes) * 60)
