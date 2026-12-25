"""Pulling meetings from the Call Dashboard API (with a fake Dashboard)."""

from datetime import date

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models import CrmMeeting
from app.services import meeting_fetch
from tests.conftest import auth_headers, create_user_with_permissions, job_id_for, login

URL = "https://callapi.example.test/api/v1/integrations/meetings"
EMPTY = {"items": [], "total": 0, "page": 1, "page_size": 500}


def _meeting(external_id, job_id, updated_at="2026-12-25T11:50:00+06:00", **extra):
    return {
        "external_id": external_id,
        "job_id": job_id,
        "meeting_date": "2026-12-25",
        "type": "indoor",
        "status": "done",
        "customer": {"name": "Rahim Uddin", "mobile": "01712345678", "stage": "hp"},
        "updated_at": updated_at,
        **extra,
    }


def _covers(request, day="2026-12-25"):
    params = request.url.params
    return params.get("date_from", "") <= day <= params.get("date_to", "9999")


@pytest.fixture()
def dashboard(monkeypatch):
    """A fake Dashboard: set ``state['handler']`` to answer requests; ``state['requests']`` records them."""
    state: dict = {"requests": []}

    def handle(request: httpx.Request) -> httpx.Response:
        state["requests"].append(request)
        return state["handler"](request)

    real_client = httpx.Client
    monkeypatch.setattr(meeting_fetch.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handle), **kw))
    monkeypatch.setattr(settings, "call_dashboard_meetings_url", URL)
    monkeypatch.setattr(settings, "call_dashboard_api_key", "test-key")
    return state


def test_date_windows_respect_the_366_day_limit():
    spans = meeting_fetch.date_windows(date(2024, 1, 1), date(2027, 12, 31))
    assert spans[0][0] == date(2024, 1, 1) and spans[-1][1] == date(2027, 12, 31)
    assert all((end - start).days <= 365 for start, end in spans)
    assert all(spans[i][1].toordinal() + 1 == spans[i + 1][0].toordinal() for i in range(len(spans) - 1))


def test_not_configured_by_default(client, monkeypatch):
    monkeypatch.setattr(settings, "call_dashboard_api_key", None)
    headers = auth_headers(login(client))
    status = client.get("/api/v1/crm/meetings/fetch-status", headers=headers).json()
    assert status["configured"] is False and status["status"] == "not_configured"
    assert client.post("/api/v1/crm/meetings/fetch", headers=headers).json()["status"] == "not_configured"


def test_real_dashboard_format(client, db, dashboard):
    """The shape the Sunset Call Dashboard actually returns (extra fields, null counts)."""
    create_user_with_permissions(db, "abu@example.com", "Abu Jafar", {"crm": (False, True, True, False)})
    job = job_id_for("abu@example.com")
    item = {
        "external_id": "1", "job_id": job, "employee_name": "Abu Jafar",
        "designation": "Asst. Manager (Sales & Marketing)", "meeting_date": "2026-12-27", "type": "indoor",
        "title": "Test Lead", "fair_name": None, "start_time": "12:15", "end_time": "12:45", "duration_min": 30,
        "status": "done", "cancel_reason": None, "purpose": "new_share",
        "customer": {"crm_lead_id": None, "lead_code": None, "name": "Test Lead", "mobile": "01300000000",
                     "stage": "hp", "category": "fb_lead", "onboarded": True},
        "clients": 1, "guests": None, "extra_clients": None, "extra_guests": None, "note": None,
        "created_at": "2026-12-25T06:26:37.414814+00:00", "updated_at": "2026-12-25T06:26:37.414814+00:00",
    }

    def handler(request):
        assert request.url.params["page_size"] == "500"
        if not _covers(request, "2026-12-27"):
            return httpx.Response(200, json=EMPTY)
        return httpx.Response(200, json={"items": [item], "total": 1, "page": 1, "page_size": 500})

    dashboard["handler"] = handler
    result = meeting_fetch.fetch_meetings(db, trigger="schedule")
    assert result["status"] == "ok", result
    assert result["result"]["created"] == 1 and result["result"]["error_count"] == 0
    row = db.scalar(select(CrmMeeting))
    assert (row.meeting_date, row.guests, row.purpose, row.customer_stage) == (date(2026, 12, 27), 0, "new_share", "hp")
    # Every request stays within the Dashboard's 366-day limit.
    for request in dashboard["requests"]:
        start = date.fromisoformat(request.url.params["date_from"])
        end = date.fromisoformat(request.url.params["date_to"])
        assert (end - start).days <= 365


def test_fetch_follows_pages_and_upserts(client, db, dashboard):
    create_user_with_permissions(db, "se@example.com", "Sales Exec", {"crm": (False, True, True, False)})
    job = job_id_for("se@example.com")

    def first_run(request):
        assert request.headers["x-api-key"] == "test-key"
        assert "updated_since" not in request.url.params  # the first pull reads everything
        if not _covers(request):
            return httpx.Response(200, json=EMPTY)
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json={"items": [_meeting("2", job)], "total": 3, "page": 2, "page_size": 2})
        return httpx.Response(200, json={"items": [_meeting("1", job), _meeting("bad", "NOPE")], "total": 3, "page": 1, "page_size": 2})

    dashboard["handler"] = first_run
    headers = auth_headers(login(client))
    result = client.post("/api/v1/crm/meetings/fetch", headers=headers).json()
    assert result["status"] == "ok", result
    assert result["result"]["created"] == 2
    assert result["result"]["error_count"] == 1
    assert result["result"]["errors"][0] == {"external_id": "bad", "error": "job_id not found"}
    assert client.get("/api/v1/crm/meetings", headers=headers).json()["total"] == 2

    # Next run asks only for changes and updates the changed meeting.
    def second_run(request):
        assert request.url.params.get("updated_since")
        if not _covers(request):
            return httpx.Response(200, json=EMPTY)
        return httpx.Response(200, json=[_meeting("1", job, status="cancelled", updated_at="2026-12-25T13:00:00+06:00"), _meeting("2", job)])

    dashboard["handler"] = second_run
    meeting_fetch.fetch_meetings(db, trigger="schedule")
    status = meeting_fetch.status(db)
    assert status["result"]["updated"] == 1 and status["result"]["skipped"] == 1
    db.expire_all()
    assert db.scalar(select(CrmMeeting).where(CrmMeeting.external_id == "1")).status == "cancelled"


def test_fetch_reports_errors(client, db, dashboard):
    headers = auth_headers(login(client))

    dashboard["handler"] = lambda request: httpx.Response(401, json={"detail": "bad key"})
    result = client.post("/api/v1/crm/meetings/fetch", headers=headers).json()
    assert result["status"] == "error" and "refused the API key" in result["error"]

    dashboard["handler"] = lambda request: httpx.Response(422, json={"detail": "Ask for at most 366 days at a time."})
    meeting_fetch.fetch_meetings(db, trigger="schedule")
    assert "(422): Ask for at most 366 days" in meeting_fetch.status(db)["error"]

    def no_dns(request):
        raise httpx.ConnectError("[Errno 11001] getaddrinfo failed", request=request)

    dashboard["handler"] = no_dns
    meeting_fetch.fetch_meetings(db, trigger="schedule")
    assert "Could not find callapi.example.test" in meeting_fetch.status(db)["error"]

    dashboard["handler"] = lambda request: httpx.Response(200, json={"hello": "world"})
    meeting_fetch.fetch_meetings(db, trigger="schedule")
    assert "without a list of meetings" in meeting_fetch.status(db)["error"]
