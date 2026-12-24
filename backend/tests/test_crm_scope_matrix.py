"""Part F: one fixture, every list and detail endpoint, five kinds of user.

SE A sees A's leads only, SE B sees B's only, the Team Leader sees the team (A) plus
their own, the Customer Representative sees leads assigned to them as CR, and the
CRM Admin sees everything. Guessing another user's ids is a 404.
"""

from datetime import timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook

from app.core.clock import local_now
from tests.test_crm import (
    _create_lead,
    _create_seeded_role_user,
    _lookup_options,
    _user_token,
    auth_headers,
    login,
)

API = "/api/v1"
CRM = f"{API}/crm"
WHO = ("a", "b", "tl", "cr", "admin")


@pytest.fixture()
def world(client, db):
    admin = auth_headers(login(client))
    lookups = _lookup_options(client, admin)
    users = {
        "a": _create_seeded_role_user(db, "scope.a@example.com", "Scope A", "sales_executive"),
        "b": _create_seeded_role_user(db, "scope.b@example.com", "Scope B", "sales_executive"),
        "tl": _create_seeded_role_user(db, "scope.tl@example.com", "Scope TL", "team_leader"),
        "cr": _create_seeded_role_user(db, "scope.cr@example.com", "Scope CR", "customer_representative"),
        "root": _create_seeded_role_user(db, "scope.admin@example.com", "Scope CRM Admin", "crm_admin"),
    }
    headers = {
        "a": _user_token(client, "scope.a@example.com"),
        "b": _user_token(client, "scope.b@example.com"),
        "tl": _user_token(client, "scope.tl@example.com"),
        "cr": _user_token(client, "scope.cr@example.com"),
        "admin": _user_token(client, "scope.admin@example.com"),
    }
    team = client.post(
        f"{CRM}/teams", headers=admin,
        json={"name": "Matrix Team", "leader_user_id": users["tl"].id, "member_ids": [users["a"].id], "is_active": True},
    )
    assert team.status_code == 201, team.text

    leads = {
        "a1": _create_lead(client, admin, name="Alpha One", mobile="01710000001", assigned_sr_id=users["a"].id),
        "a2": _create_lead(client, admin, name="Alpha Two", mobile="01710000002", assigned_sr_id=users["a"].id),
        "b1": _create_lead(client, admin, name="Bravo One", mobile="01720000001", assigned_sr_id=users["b"].id),
        "b2": _create_lead(client, admin, name="Bravo Two", mobile="01720000002", assigned_sr_id=users["b"].id),
        "tl1": _create_lead(client, admin, name="Leader One", mobile="01730000001", assigned_sr_id=users["tl"].id),
        "cr1": _create_lead(client, admin, name="Rep One", mobile="01740000001", assigned_cr_id=users["cr"].id),
    }
    expected = {
        "a": {"a1", "a2"},
        "b": {"b1", "b2"},
        "tl": {"a1", "a2", "tl1"},
        "cr": {"cr1"},
        "admin": set(leads),
    }

    # Activity on every lead: a follow-up (also a call log), a visit, an SMS and a note.
    status = next(item for item in lookups["communication-statuses"] if item["name"] == "Call Received")
    place = lookups["visit-places"][0]["id"]
    when = local_now(db) + timedelta(days=2)
    for key, lead in leads.items():
        follow = client.post(
            f"{CRM}/leads/{lead['id']}/follow-ups", headers=admin,
            json={
                "communication_status_id": status["id"],
                "comment": f"Spoke to {key}",
                "activity_type": "call",
                "call_type": "outgoing",
                "duration_seconds": 30,
                "next_activity_type": "follow_up",
                "next_activity_at": when.isoformat(timespec="seconds"),
            },
        )
        assert follow.status_code == 200, follow.text
        visit = client.post(
            f"{CRM}/visits", headers=admin,
            json={
                "lead_id": lead["id"], "visit_place_id": place,
                "visit_date": when.date().isoformat(), "visit_time": "11:00",
                "assigned_user_id": users["root"].id,
            },
        )
        assert visit.status_code == 201, visit.text
        sms = client.post(
            f"{CRM}/sms/send", headers=admin,
            json={"lead_ids": [lead["id"]], "body": "Hello {customer_name}", "wish_type": "none"},
        )
        assert sms.status_code == 200, sms.text
        note = client.post(
            f"{API}/attachments", headers=admin,
            data={"entity_type": "crm_lead", "entity_id": lead["id"]},
            files={"file": (f"{key}.txt", b"hello", "text/plain")},
        )
        assert note.status_code == 201, note.text

    # Two customers: one from an A lead, one from a B lead.
    customers = {}
    for key, name, mobile, sr in (("ca", "Customer Alpha", "01750000001", "a"), ("cb", "Customer Bravo", "01760000001", "b")):
        lead = _create_lead(client, admin, name=name, mobile=mobile, assigned_sr_id=users[sr].id)
        converted = client.post(f"{CRM}/leads/{lead['id']}/convert", headers=admin, json={"allow_duplicate": False})
        assert converted.status_code == 200, converted.text
        customers[key] = converted.json()["customer_id"]
        leads[f"{key}_lead"] = lead
        expected[sr].add(f"{key}_lead")
        expected["admin"].add(f"{key}_lead")
        if sr == "a":
            expected["tl"].add(f"{key}_lead")
    return {"users": users, "headers": headers, "leads": leads, "expected": expected, "customers": customers, "admin": admin}


def _ids(world, who):
    return {world["leads"][key]["id"] for key in world["expected"][who]}


def _all_ids(world):
    return {lead["id"] for lead in world["leads"].values()}


def _pages(client, url, headers, params=None):
    items, page = [], 1
    while True:
        response = client.get(url, headers=headers, params={**(params or {}), "page": page, "page_size": 100})
        assert response.status_code == 200, f"{url}: {response.text}"
        data = response.json()
        items.extend(data["items"])
        if len(items) >= data["total"]:
            return items, data["total"]
        page += 1


@pytest.mark.parametrize("who", WHO)
def test_lead_list_and_detail(client, world, who):
    headers = world["headers"][who]
    items, total = _pages(client, f"{CRM}/leads", headers, {"status": ""} if False else None)
    got = {item["id"] for item in items}
    wanted = _ids(world, who)
    assert got == wanted and total == len(wanted)
    for lead_id in wanted:
        assert client.get(f"{CRM}/leads/{lead_id}", headers=headers).status_code == 200
    for lead_id in _all_ids(world) - wanted:
        assert client.get(f"{CRM}/leads/{lead_id}", headers=headers).status_code in (403, 404)


@pytest.mark.parametrize("who", WHO)
def test_lead_export_respects_scope(client, world, who):
    response = client.get(f"{CRM}/leads/export", headers=world["headers"][who])
    assert response.status_code == 200
    sheet = load_workbook(BytesIO(response.content)).active
    rows = list(sheet.iter_rows(values_only=True))
    header = list(rows[0])
    codes = {row[header.index("Lead code")] for row in rows[1:] if row[0]}
    wanted = {world["leads"][key]["lead_code"] for key in world["expected"][who]}
    assert codes == wanted


@pytest.mark.parametrize("who", WHO)
def test_visits_calls_sms_follow_ups_and_attachments(client, world, who):
    headers = world["headers"][who]
    wanted = _ids(world, who)
    all_ids = _all_ids(world)

    visits, _ = _pages(client, f"{CRM}/visits", headers)
    assert {item["lead_id"] for item in visits} == wanted & {
        item["lead_id"] for item in _pages(client, f"{CRM}/visits", world["admin"])[0]
    }
    # Every seeded lead except the two converted ones has exactly one visit.
    visit_leads = {world["leads"][key]["id"] for key in world["leads"] if not key.endswith("_lead")}
    assert {item["lead_id"] for item in visits} == (wanted & visit_leads)

    calls, _ = _pages(client, f"{CRM}/call-logs", headers)
    assert {item["lead_id"] for item in calls} == wanted & visit_leads

    logs, _ = _pages(client, f"{CRM}/sms/logs", headers)
    assert {item["lead_id"] for item in logs} == wanted & visit_leads

    transfers, _ = _pages(client, f"{CRM}/transfers", headers)
    assert {item["lead_id"] for item in transfers} <= wanted

    summary = client.get(f"{CRM}/visits/summary", headers=headers).json()
    month = (local_now_date(client, world)).strftime("%Y-%m")
    calendar = client.get(f"{CRM}/visits/calendar", headers=headers, params={"month": month}).json()
    expected_visits = len(wanted & visit_leads)
    assert sum(row["total"] for row in summary) == expected_visits
    visit_days = sum(row["total"] for row in calendar)
    next_month = (local_now_date(client, world) + timedelta(days=40)).strftime("%Y-%m")
    if next_month != month:
        calendar += client.get(f"{CRM}/visits/calendar", headers=headers, params={"month": next_month}).json()
        visit_days = sum(row["total"] for row in calendar)
    assert visit_days == expected_visits

    # Follow-up queue only holds leads the user may see.
    for bucket in ("due_today", "upcoming", "overdue", "completed"):
        queue = client.get(f"{CRM}/follow-ups/queue", headers=headers, params={"bucket": bucket, "page_size": 100})
        assert queue.status_code == 200, queue.text
        key = "lead_id" if bucket == "completed" else "id"
        assert {item[key] for item in queue.json()["items"]} <= wanted
    upcoming = client.get(f"{CRM}/follow-ups/queue", headers=headers, params={"bucket": "upcoming", "page_size": 100})
    assert {item["id"] for item in upcoming.json()["items"]} == wanted & visit_leads

    # Attachments follow lead visibility.
    for lead_id in all_ids:
        response = client.get(f"{API}/attachments", headers=headers, params={"entity_type": "crm_lead", "entity_id": lead_id})
        if lead_id in wanted:
            assert response.status_code == 200
            if lead_id in visit_leads:
                assert response.json()["total"] == 1
        else:
            assert response.status_code in (403, 404)


def local_now_date(client, world):
    from app.core.database import SessionLocal

    with SessionLocal() as session:
        return local_now(session).date() + timedelta(days=2)


@pytest.mark.parametrize("who", WHO)
def test_customers_scope(client, world, who):
    headers = world["headers"][who]
    items, _ = _pages(client, f"{CRM}/customers", headers)
    got = {item["id"] for item in items}
    wanted = set()
    for key, customer_id in world["customers"].items():
        if f"{key}_lead" in world["expected"][who]:
            wanted.add(customer_id)
    assert got == wanted
    for customer_id in world["customers"].values():
        response = client.get(f"{CRM}/customers/{customer_id}", headers=headers)
        assert response.status_code == (200 if customer_id in wanted else 404)


@pytest.mark.parametrize("who", WHO)
def test_dashboard_and_user_wise_report_count_only_visible_leads(client, world, who):
    headers = world["headers"][who]
    wanted = len(world["expected"][who])
    dashboard = client.get(f"{CRM}/dashboard", headers=headers)
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["totals"]["total"] == wanted

    report = client.get(f"{CRM}/reports/user-wise", headers=headers)
    assert report.status_code == 200, report.text
    data = report.json()
    leads_column = next(col["key"] for col in data["columns"] if col["key"] in ("leads", "total_leads"))
    total = sum(int(row.get(leads_column) or 0) for row in data["rows"])
    assert total == wanted


def test_a_guessing_bs_ids_everywhere_is_blocked(client, world):
    a = world["headers"]["a"]
    b_lead = world["leads"]["b1"]["id"]
    assert client.get(f"{CRM}/leads/{b_lead}", headers=a).status_code in (403, 404)
    assert client.put(f"{CRM}/leads/{b_lead}", headers=a, json={"name": "Hijack", "mobile": "01720000001"}).status_code in (403, 404)
    assert client.post(f"{CRM}/leads/{b_lead}/notes", headers=a, json={"note": "x"}).status_code in (403, 404)
    assert client.post(f"{CRM}/leads/{b_lead}/junk", headers=a, json={"reason": "no"}).status_code in (403, 404)
    assert client.delete(f"{CRM}/leads/{b_lead}", headers=a).status_code in (403, 404)
    assert client.get(f"{CRM}/leads", headers=a, params={"search": "Bravo"}).json()["total"] == 0
    b_visit = next(
        item for item in _pages(client, f"{CRM}/visits", world["admin"])[0] if item["lead_id"] == b_lead
    )
    assert client.put(f"{CRM}/visits/{b_visit['id']}", headers=a, json={"note": "x"}).status_code in (403, 404)
    assert client.post(f"{CRM}/visits/{b_visit['id']}/missed", headers=a).status_code in (403, 404)
    assert client.get(f"{CRM}/negotiations", headers=a).status_code == 404
    assert client.post(
        f"{CRM}/leads/bulk/assign", headers=a,
        json={"lead_ids": [b_lead], "user_id": world["users"]["a"].id},
    ).json().get("updated", 0) == 0
