"""Small in-memory limiter for sign-in endpoints.

The backend runs as one uvicorn process, so a process-local store is enough. If it is
ever scaled to several workers, move this to Redis or limit at nginx instead.
"""

import threading
import time
from collections import deque

from fastapi import Request

from app.core.config import settings
from app.core.errors import AppError


class _Window:
    """Counts events per key inside a sliding time window."""

    def __init__(self) -> None:
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, window: float, now: float) -> deque[float]:
        events = self._events.setdefault(key, deque())
        while events and events[0] <= now - window:
            events.popleft()
        return events

    def count(self, key: str, window: float) -> int:
        with self._lock:
            events = self._prune(key, window, time.monotonic())
            if not events:
                self._events.pop(key, None)
            return len(events)

    def add(self, key: str, window: float) -> int:
        with self._lock:
            now = time.monotonic()
            events = self._prune(key, window, now)
            events.append(now)
            if len(self._events) > 50_000:  # keep memory bounded
                for stale in [k for k, v in self._events.items() if not v][:10_000]:
                    self._events.pop(stale, None)
            return len(events)

    def clear(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._events.clear()
            else:
                self._events.pop(key, None)


_failures = _Window()
_requests = _Window()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _too_many(minutes: int) -> AppError:
    return AppError(
        429,
        f"Too many attempts. Please try again in {minutes} minute(s).",
        "rate_limited",
    )


def check_login_allowed(request: Request) -> None:
    """Refuse when this IP has failed too often recently."""
    limit = settings.login_ip_max_failures
    window = settings.login_rate_window_minutes * 60
    if limit > 0 and _failures.count(f"ip:{client_ip(request)}", window) >= limit:
        raise _too_many(settings.login_rate_window_minutes)


def check_job_id_allowed(job_id: str) -> None:
    """Lock for Job IDs that have no CRM user yet (Supabase sign-in), which have no counter of their own."""
    limit = settings.login_max_attempts
    if limit > 0 and _failures.count(f"job:{job_id.strip().lower()}", settings.login_lock_minutes * 60) >= limit:
        raise AppError(
            429,
            f"Too many failed attempts. Please try again in {settings.login_lock_minutes} minutes.",
            "account_locked",
        )


def record_login_failure(request: Request, job_id: str) -> None:
    _failures.add(f"ip:{client_ip(request)}", settings.login_rate_window_minutes * 60)
    _failures.add(f"job:{job_id.strip().lower()}", settings.login_lock_minutes * 60)


def clear_job_failures(job_id: str) -> None:
    _failures.clear(f"job:{job_id.strip().lower()}")


def check_request_rate(request: Request, scope: str, limit: int, window_seconds: int) -> None:
    """Plain per-IP request limit for endpoints such as forgot-password."""
    if limit <= 0:
        return
    if _requests.add(f"{scope}:{client_ip(request)}", window_seconds) > limit:
        raise _too_many(max(1, window_seconds // 60))


def allow_event(request: Request, scope: str, limit: int, window_seconds: int) -> bool:
    """True while this IP is under ``limit`` events in the window (used to cap audit noise)."""
    return _requests.add(f"{scope}:{client_ip(request)}", window_seconds) <= limit


def reset_all() -> None:
    """Tests only."""
    _failures.clear()
    _requests.clear()
