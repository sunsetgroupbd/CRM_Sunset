"""Sales activity (lead exchanges and dials) pulled from the Call Dashboard (fake Dashboard)."""

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models import CrmSalesActivity
from app.services import sales_activity_fetch
from tests.conftest import auth_headers, create_user_with_permissions, job_id_for, login

URL = "https://callapi.example.test/api/v1/integrations/meetings"
LIST = "/api/v1/crm/sales-activity"
EMPTY = {"items": [], "total": 0, "page": 1, "page_size": 500}
CRM_EDIT = {"crm": (False, True, True, False)}


@pytest.fixture()
def dashboard(monkeypatch):
    state: dict = {"requests": [], "exchange": [], "dial": [], "junk": []}

    def handle(request: httpx.Request) -> httpx.Response:
        state["requests"].append(request)
        assert request.headers["x-api-key"] == "test-key"
        path = request.url.path
        kind = {"/lead-exchanges": "exchange", "/lead-dials": "dial", "/junk-leads": "junk"}.get(path[path.rfind("/"):])
        if kind is None:
            return httpx.Response(404, json={"detail": "Not Found"})
        if request.url.params.get("date_from", "") > "2026-12-26" or request.url.params.get("date_to", "9") < "2026-12-20":
            return httpx.Response(200, json=EMPTY)
        items = state[kind]
        return httpx.Response(200, json={"items": items, "total": len(items), "page": 1, "page_size": 500})

    real_client = httpx.Client
    monkeypatch.setattr(sales_activity_fetch.meeting_fetch.httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handle), **kw))
    monkeypatch.setattr(settings, "call_dashboard_meetings_url", URL)
    monkeypatch.setattr(settings, "call_dashboard_api_key", "test-key")
    return state


def test_parse_reads_likely_field_names():
    row = sales_activity_fetch.parse(
        "dial",
        {"id": 7, "caller": {"job_id": "20240057", "name": "Abu"}, "lead": {"crm_lead_id": "x", "mobile": "01712345678"},
         "called_at": "2026-12-25T10:00:00+06:00", "duration": "01:05", "status": "No Answer"},
    )
    assert (row["external_id"], row["job_id"], row["employee_name"], row["crm_lead_id"]) == ("7", "20240057", "Abu", "x")
    assert row["happened_at"].isoformat() == "2026-12-25T04:00:00"
    assert (row["duration_sec"], row["connected"]) == (65, False)
    assert sales_activity_fetch.parse("dial", {"id": 1, "duration_sec": 30})["connected"] is True


def test_fetch_saves_and_scopes(client, db, dashboard):
    admin = auth_headers(login(client))
    se = create_user_with_permissions(db, "se@example.com", "Sales One", CRM_EDIT)
    other = create_user_with_permissions(db, "other@example.com", "Sales Two", CRM_EDIT)
    se_job, other_job = job_id_for("se@example.com"), job_id_for("other@example.com")
    lead = client.post("/api/v1/crm/leads", headers=admin, json={"name": "Rahim", "mobile": "01712345678"}).json()

    dashboard["dial"] = [
        {"id": "d1", "job_id": se_job, "crm_lead_id": lead["id"], "dialed_at": "2026-12-25T10:00:00+06:00",
         "duration_sec": 40, "result": "connected", "updated_at": "2026-12-25T10:01:00+06:00"},
        {"id": "d2", "job_id": other_job, "mobile": "01799999999", "dialed_at": "2026-12-25T11:00:00+06:00",
         "duration_sec": 0, "result": "no_answer"},
    ]
    dashboard["exchange"] = [
        {"id": "x1", "crm_lead_id": lead["id"], "from_job_id": other_job, "to_job_id": se_job,
         "exchanged_at": "2026-12-24T09:00:00+06:00", "reason": "Shuffle"},
    ]
    result = client.post(f"{LIST}/fetch", headers=admin).json()
    assert result["status"] == "ok", result
    assert result["result"]["dial"]["created"] == 2 and result["result"]["exchange"]["created"] == 1
    paths = {request.url.path for request in dashboard["requests"]}
    assert paths == {
        "/api/v1/integrations/lead-dials", "/api/v1/integrations/lead-exchanges", "/api/v1/integrations/junk-leads",
    }

    row = db.scalar(select(CrmSalesActivity).where(CrmSalesActivity.external_id == "x1"))
    assert (row.user_id, row.from_user_id, row.lead_id, row.note) == (se.id, other.id, lead["id"], "Shuffle")
    assert row.raw["reason"] == "Shuffle"

    dials = client.get(LIST, headers=admin, params={"kind": "dial"}).json()
    assert dials["total"] == 2 and dials["summary"] == {"total": 2, "connected": 1, "not_connected": 1}
    assert client.get(LIST, headers=admin, params={"kind": "dial", "connected": "false"}).json()["total"] == 1
    assert client.get(LIST, headers=admin, params={"kind": "dial", "date_from": "2026-12-26"}).json()["total"] == 0

    # A salesperson sees only their own rows (and rows on leads they can see).
    se_headers = auth_headers(login(client, "se@example.com", "TestPass123"))
    mine = client.get(LIST, headers=se_headers, params={"kind": "dial"}).json()
    assert [item["external_id"] for item in mine["items"]] == ["d1"]
    exchanges = client.get(LIST, headers=se_headers, params={"kind": "exchange"}).json()
    assert exchanges["items"][0]["from_name"] == "Sales Two" and exchanges["items"][0]["employee_name"] == "Sales One"

    # Fetching the same rows again changes nothing; an edited row updates.
    dashboard["dial"][1] = {**dashboard["dial"][1], "result": "connected", "duration_sec": 12}
    sales_activity_fetch.fetch_activity(db, trigger="schedule")
    status = sales_activity_fetch.status(db)["result"]["dial"]
    assert (status["skipped"], status["updated"], status["created"]) == (1, 1, 0)
    assert db.scalar(select(CrmSalesActivity).where(CrmSalesActivity.external_id == "d2")).connected is True


def test_real_exchange_shape_and_junk(client, db, dashboard):
    """The exchange row exactly as the Dashboard sent it (Dec 2026), plus a junk lead."""
    admin = auth_headers(login(client))
    create_user_with_permissions(db, "abu@example.com", "Abu Jafar", CRM_EDIT)
    create_user_with_permissions(db, "mou@example.com", "Momtaz Parvin Mou", CRM_EDIT)
    abu, mou, boss = job_id_for("abu@example.com"), job_id_for("mou@example.com"), job_id_for("admin@example.com")
    lead = client.post("/api/v1/crm/leads", headers=admin, json={"name": "Test", "mobile": "01760000000"}).json()
    dashboard["exchange"] = [
        {"id": 1, "crm_lead_id": "not-in-this-crm", "crm_lead_code": lead["lead_code"], "kind": "team",
         "from_job_id": abu, "to_job_id": mou, "by_admin_job_id": boss, "at": "2026-12-26T19:48:44.706879+00:00"},
    ]
    dashboard["junk"] = [
        {"id": 5, "crm_lead_id": lead["id"], "status": "waiting", "from_job_id": abu, "junked_at": "2026-12-25T09:00:00+06:00",
         "reason": "Wrong number"},
    ]
    assert sales_activity_fetch.fetch_activity(db, trigger="schedule")["status"] == "ok"

    [move] = client.get(LIST, headers=admin, params={"kind": "exchange"}).json()["items"]
    assert move["lead_id"] == lead["id"]  # found by crm_lead_code when the id is unknown
    assert (move["from_name"], move["employee_name"], move["by_name"]) == ("Abu Jafar", "Momtaz Parvin Mou", "System Administrator")
    assert (move["result"], move["happened_at"]) == ("team", "2026-12-26T19:48:44")
    assert client.get(LIST, headers=admin, params={"kind": "exchange", "job_id": boss}).json()["total"] == 1

    [junk] = client.get(LIST, headers=admin, params={"kind": "junk"}).json()["items"]
    assert (junk["result"], junk["from_name"], junk["note"], junk["lead_id"]) == ("waiting", "Abu Jafar", "Wrong number", lead["id"])


def test_not_configured_and_errors(client, db, monkeypatch, dashboard):
    headers = auth_headers(login(client))
    monkeypatch.setattr(settings, "call_dashboard_api_key", None)
    assert client.get(f"{LIST}/fetch-status", headers=headers).json()["status"] == "not_configured"
    monkeypatch.setattr(settings, "call_dashboard_api_key", "test-key")
    dashboard["dial"] = [{"duration_sec": 5}]  # no id
    result = sales_activity_fetch.fetch_activity(db, trigger="schedule")
    assert result["status"] == "ok" and result["result"]["dial"]["error_count"] == 1


def test_delete_stays_deleted(client, db, dashboard):
    admin = auth_headers(login(client))
    create_user_with_permissions(db, "se@example.com", "Sales One", CRM_EDIT)
    dashboard["dial"] = [
        {"id": f"d{n}", "mobile": "01799999999", "dialed_at": f"2026-12-25T1{n}:00:00+06:00", "duration_sec": n}
        for n in range(3)
    ]
    sales_activity_fetch.fetch_activity(db, trigger="schedule")
    rows = client.get(LIST, headers=admin, params={"kind": "dial"}).json()["items"]
    one = {"kind": "dial", "ids": [rows[0]["id"]]}

    se_headers = auth_headers(login(client, "se@example.com", "TestPass123"))
    assert client.post(f"{LIST}/delete", headers=se_headers, json=one).status_code == 403
    assert client.post(f"{LIST}/delete", headers=admin, json={"kind": "dial"}).status_code == 422

    assert client.post(f"{LIST}/delete", headers=admin, json=one).json() == {"deleted": 1}
    assert client.get(LIST, headers=admin, params={"kind": "dial"}).json()["total"] == 2
    everything = {"kind": "dial", "all": True, "connected": True}
    assert client.post(f"{LIST}/delete", headers=admin, json=everything).json() == {"deleted": 1}

    # The Dashboard sends them again (also changed): deleted rows do not come back.
    dashboard["dial"] = [{**row, "note": "again"} for row in dashboard["dial"]]
    sales_activity_fetch.fetch_activity(db, trigger="schedule")
    sales_activity_fetch.reparse_all(db)
    assert client.get(LIST, headers=admin, params={"kind": "dial"}).json()["total"] == 1
