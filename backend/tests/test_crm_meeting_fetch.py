"""Pulling meetings from the Call Dashboard API (with a fake Dashboard)."""

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models import CrmMeeting
from app.services import meeting_fetch
from tests.conftest import auth_headers, create_user_with_permissions, job_id_for, login

URL = "https://callapi.example.test/api/v1/integrations/meetings"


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


def test_not_configured_by_default(client, monkeypatch):
    monkeypatch.setattr(settings, "call_dashboard_api_key", None)
    headers = auth_headers(login(client))
    status = client.get("/api/v1/crm/meetings/fetch-status", headers=headers).json()
    assert status["configured"] is False and status["status"] == "not_configured"
    assert client.post("/api/v1/crm/meetings/fetch", headers=headers).json()["status"] == "not_configured"


def test_fetch_follows_pages_and_upserts(client, db, dashboard):
    create_user_with_permissions(db, "se@example.com", "Sales Exec", {"crm": (False, True, True, False)})
    job = job_id_for("se@example.com")

    def first_run(request):
        assert request.headers["x-api-key"] == "test-key"
        if request.url.params.get("page") == "2":
            return httpx.Response(200, json={"data": [_meeting("2", job)], "page": 2, "total_pages": 2})
        return httpx.Response(200, json={"data": [_meeting("1", job), _meeting("bad", "NOPE")], "page": 1, "total_pages": 2})

    dashboard["handler"] = first_run
    headers = auth_headers(login(client))
    result = client.post("/api/v1/crm/meetings/fetch", headers=headers).json()
    assert result["status"] == "ok", result
    assert result["result"]["created"] == 2
    assert result["result"]["error_count"] == 1
    assert result["result"]["errors"][0] == {"external_id": "bad", "error": "job_id not found"}
    assert len(db.scalars(select(CrmMeeting)).all()) == 2
    assert client.get("/api/v1/crm/meetings", headers=headers).json()["total"] == 2

    # Next run asks only for changes and updates the changed meeting.
    def second_run(request):
        assert request.url.params.get("updated_since")
        return httpx.Response(
            200, json=[_meeting("1", job, status="cancelled", updated_at="2026-12-25T13:00:00+06:00"), _meeting("2", job)]
        )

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

    def no_dns(request):
        raise httpx.ConnectError("[Errno 11001] getaddrinfo failed", request=request)

    dashboard["handler"] = no_dns
    meeting_fetch.fetch_meetings(db, trigger="schedule")
    assert "Could not find callapi.example.test" in meeting_fetch.status(db)["error"]

    dashboard["handler"] = lambda request: httpx.Response(200, json={"hello": "world"})
    meeting_fetch.fetch_meetings(db, trigger="schedule")
    assert "without a list of meetings" in meeting_fetch.status(db)["error"]
