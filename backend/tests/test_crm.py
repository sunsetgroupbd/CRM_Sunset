import io
import uuid
from datetime import date, datetime, timedelta

from openpyxl import Workbook

from tests.conftest import auth_headers, create_user_with_permissions, login

EDIT = (False, True, True, False)
VIEW = (False, True, False, False)


def _lookup(client, headers, entity):
    response = client.get(f"/api/v1/crm/config/{entity}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _lookup_options(client, headers):
    response = client.get("/api/v1/crm/lookups", headers=headers)
    assert response.status_code == 200, response.text
    if not response.json()["projects"]:
        # Projects are not seeded; tests that need one get "Test Project".
        admin = auth_headers(login(client))
        created = client.post("/api/v1/crm/config/projects", headers=admin, json={"name": "Test Project"})
        assert created.status_code in (200, 201), created.text
        response = client.get("/api/v1/crm/lookups", headers=headers)
    return response.json()


def _lead_payload(name="Demo Lead", mobile="01712345678", **overrides):
    payload = {
        "name": name,
        "mobile": mobile,
        "email": f"{name.lower().replace(' ', '.')}@example.com",
        "address": "House 1, Road 2, Dhanmondi, Dhaka",
    }
    payload.update(overrides)
    return payload


def _create_lead(client, headers, **overrides):
    response = client.post("/api/v1/crm/leads", headers=headers, json=_lead_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


def _user_token(client, email):
    return auth_headers(login(client, email=email, password="TestPass123"))


def _create_sales_user(db, email, name, slug=None, permissions=None):
    return create_user_with_permissions(
        db,
        email=email,
        name=name,
        permission_flags=permissions or {"crm": EDIT, "crm_config": VIEW, "crm_reports": VIEW},
        role_slug=slug,
    )


def _create_seeded_role_user(db, email, name, role_slug):
    from sqlalchemy import select

    from app.core.security import hash_password
    from app.models import Role, User

    role = db.scalar(select(Role).where(Role.slug == role_slug))
    assert role is not None
    user = User(
        name=name,
        email=email,
        password_hash=hash_password("TestPass123"),
        role_id=role.id,
        status="active",
    )
    db.add(user)
    db.flush()
    from app.services.employees import create_employee_for_user

    employee = create_employee_for_user(db, user)
    employee.phone = "01700000000"
    db.commit()
    db.refresh(user)
    return user


def test_crm_config_is_seeded_and_audited(client):
    headers = auth_headers(login(client))
    stages = _lookup(client, headers, "lead-stages")
    assert len(stages) == 17
    assert any(item["name"] == "Sold" and item["probability"] == 100 for item in stages)

    statuses = _lookup(client, headers, "communication-statuses")
    assert len(statuses) == 20
    assert sum(1 for item in statuses if item["mapped_stage_id"]) == 5

    created = client.post(
        "/api/v1/crm/config/areas",
        headers=headers,
        json={"name": "Test Area", "description": "Added by test", "is_active": True},
    )
    assert created.status_code == 201, created.text
    area = created.json()
    updated = client.put(
        f"/api/v1/crm/config/areas/{area['id']}",
        headers=headers,
        json={"name": "Test Area Updated", "is_active": False, "sort_order": 5},
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Test Area Updated"

    logs = client.get("/api/v1/audit-logs?entity_type=crm_areas", headers=headers).json()
    assert logs["total"] >= 2


def test_lead_follow_up_auto_stage_and_journey(client):
    headers = auth_headers(login(client))
    lookups = _lookup_options(client, headers)
    lead = _create_lead(
        client,
        headers,
        stage_id=lookups["lead-stages"][0]["id"],
        lead_source_id=lookups["lead-sources"][0]["id"],
    )
    assert lead["lead_code"].startswith("L") and not lead["lead_code"].startswith("LEAD")
    assert lead["stage_name"] == lookups["lead-stages"][0]["name"]

    duplicate = client.post(
        "/api/v1/crm/leads", headers=headers, json=_lead_payload(name="Second Lead")
    )
    assert duplicate.status_code == 201
    assert "already use this mobile" in duplicate.json()["duplicate_warning"]

    mapped = next(
        item
        for item in lookups["communication-statuses"]
        if item["name"] == "Token Money"
    )
    follow_up = client.post(
        f"/api/v1/crm/leads/{lead['id']}/follow-ups",
        headers=headers,
        json={
            "communication_status_id": mapped["id"],
            "comment": "Client is negotiating the final price.",
            "sales_possibility": 75,
            "next_activity_type": "follow_up",
            "next_activity_at": (datetime.now() + timedelta(days=1)).isoformat(),
        },
    )
    assert follow_up.status_code == 200, follow_up.text
    data = follow_up.json()
    assert data["stage_changed_to"] == "Token"
    assert "automatically" in data["message"]

    detail = client.get(f"/api/v1/crm/leads/{lead['id']}", headers=headers).json()
    assert detail["stage_name"] == "Token"
    assert len(detail["stage_journey"]) >= 2
    assert detail["activities"][0]["communication_status_name"] == "Token Money"
    assert detail["next_activity_at"] is not None

    queue = client.get("/api/v1/crm/follow-ups/queue?bucket=upcoming", headers=headers)
    assert queue.status_code == 200, queue.text
    assert queue.json()["total"] >= 1
    assert set(queue.json()["counts"]) == {
        "due_today",
        "overdue",
        "upcoming",
        "completed",
        "untouched",
    }


def test_lead_scope_blocks_guessed_ids(client, db):
    headers = auth_headers(login(client))
    _create_sales_user(db, "sales.a@example.com", "Sales A", slug="sales_a")
    _create_sales_user(db, "sales.b@example.com", "Sales B", slug="sales_b")
    token_a = _user_token(client, "sales.a@example.com")
    token_b = _user_token(client, "sales.b@example.com")

    lead = _create_lead(client, headers, assigned_sr_id=None)
    # Assign through the API so the assignment history is exercised too.
    assigned = client.post(
        "/api/v1/crm/leads/bulk/assign",
        headers=headers,
        json={"lead_ids": [lead["id"]], "user_id": _user_id(db, "sales.a@example.com")},
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["updated"] == 1

    assert client.get(f"/api/v1/crm/leads/{lead['id']}", headers=token_a).status_code == 200
    guessed = client.get(f"/api/v1/crm/leads/{lead['id']}", headers=token_b)
    assert guessed.status_code == 404

    list_a = client.get("/api/v1/crm/leads", headers=token_a).json()
    list_b = client.get("/api/v1/crm/leads", headers=token_b).json()
    assert any(item["id"] == lead["id"] for item in list_a["items"])
    assert all(item["id"] != lead["id"] for item in list_b["items"])

    admin_list = client.get("/api/v1/crm/leads", headers=headers).json()
    assert admin_list["total"] >= 1


def _user_id(db, email):
    from sqlalchemy import select

    from app.models import User

    return db.scalar(select(User.id).where(User.email == email))


def test_team_leader_scope_and_customer_representative_scope(client, db):
    headers = auth_headers(login(client))
    leader = _create_seeded_role_user(db, "leader@example.com", "Team Leader", "team_leader")
    member = _create_sales_user(db, "member@example.com", "Team Member", slug="team_member")
    cr = _create_seeded_role_user(
        db, "cr@example.com", "Customer Rep", "customer_representative"
    )
    leader_token = _user_token(client, "leader@example.com")
    member_token = _user_token(client, "member@example.com")
    cr_token = _user_token(client, "cr@example.com")

    from tests.conftest import make_group

    assert make_group(db, leader, [member])

    member_lead = _create_lead(
        client, headers, name="Member Lead", mobile="01812345678", assigned_sr_id=member.id
    )
    assert member_lead["team_name"] == "Team Leader (T.L)"
    leader_list = client.get("/api/v1/crm/leads", headers=leader_token).json()
    assert any(item["id"] == member_lead["id"] for item in leader_list["items"])
    assert client.get(f"/api/v1/crm/leads/{member_lead['id']}", headers=leader_token).status_code == 200

    cr_lead = _create_lead(
        client, headers, name="CR Lead", mobile="01912345678", assigned_cr_id=cr.id
    )
    assert client.get(f"/api/v1/crm/leads/{cr_lead['id']}", headers=cr_token).status_code == 200
    assert client.get(f"/api/v1/crm/leads/{cr_lead['id']}", headers=member_token).status_code == 404


def test_bulk_transfer_shuffle_junk_and_restore(client, db):
    headers = auth_headers(login(client))
    user = _create_sales_user(db, "bulk@example.com", "Bulk User", slug="bulk_user")
    leads = [
        _create_lead(client, headers, name=f"Bulk {index}", mobile=f"0170000000{index}")
        for index in range(1, 4)
    ]
    ids = [item["id"] for item in leads]

    transferred = client.post(
        "/api/v1/crm/leads/bulk/transfer",
        headers=headers,
        json={"lead_ids": ids, "to_user_id": user.id, "note": "Round robin"},
    )
    assert transferred.status_code == 200, transferred.text
    assert transferred.json()["updated"] == 3

    preview = client.post(
        "/api/v1/crm/leads/bulk/shuffle",
        headers=headers,
        json={"lead_ids": ids, "user_ids": [user.id], "dry_run": True},
    )
    assert preview.status_code == 200
    assert preview.json()["total"] == 3
    assert preview.json()["dry_run"] is True
    assert client.get("/api/v1/crm/leads", headers=headers).json()["total"] == 3

    junked = client.post(
        "/api/v1/crm/leads/bulk/junk",
        headers=headers,
        json={"lead_ids": ids[:2], "reason": "Bulk test junk"},
    )
    assert junked.json()["updated"] == 2
    junk = client.get("/api/v1/crm/leads?status=junk", headers=headers).json()
    assert junk["total"] == 2

    restored = client.post(f"/api/v1/crm/leads/{ids[0]}/restore", headers=headers)
    assert restored.status_code == 200
    assert client.get(f"/api/v1/crm/leads/{ids[0]}", headers=headers).json()["status"] == "active"

    history = client.get("/api/v1/crm/transfers?type=transfer", headers=headers).json()
    assert history["total"] >= 3


def test_visit_convert_and_sold(client, db):
    headers = auth_headers(login(client))
    lookups = _lookup_options(client, headers)
    lead = _create_lead(client, headers, name="Visit Lead", mobile="01612345678")
    place = lookups["visit-places"][0]["id"]

    visit = client.post(
        "/api/v1/crm/visits",
        headers=headers,
        json={
            "lead_id": lead["id"],
            "visit_place_id": place,
            "visit_date": (date.today() + timedelta(days=2)).isoformat(),
            "visit_time": "11:30",
            "note": "First project visit",
        },
    )
    assert visit.status_code == 201, visit.text
    visit_id = visit.json()["id"]
    completed = client.post(
        f"/api/v1/crm/visits/{visit_id}/complete",
        headers=headers,
        json={"outcome": "Client liked the project", "next_activity_type": "stop"},
    )
    assert completed.status_code == 200
    summary = client.get("/api/v1/crm/visits/summary", headers=headers).json()
    assert summary and summary[0]["total"] == 1

    converted = client.post(
        f"/api/v1/crm/leads/{lead['id']}/convert",
        headers=headers,
        json={"allow_duplicate": False},
    )
    assert converted.status_code == 200, converted.text
    customer_id = converted.json()["customer_id"]
    assert client.get(f"/api/v1/crm/customers/{customer_id}", headers=headers).status_code == 200

    duplicate_lead = _create_lead(
        client, headers, name="Duplicate Customer", mobile="01612345678"
    )
    blocked = client.post(
        f"/api/v1/crm/leads/{duplicate_lead['id']}/convert",
        headers=headers,
        json={"allow_duplicate": False},
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "duplicate_customer_mobile"
    forced = client.post(
        f"/api/v1/crm/leads/{duplicate_lead['id']}/convert",
        headers=headers,
        json={"allow_duplicate": True},
    )
    assert forced.status_code == 200

    sold = client.post(
        f"/api/v1/crm/leads/{lead['id']}/sold",
        headers=headers,
        json={"sold_amount": 4800000, "note": "Booking done"},
    )
    assert sold.status_code == 200
    assert sold.json()["sold_amount"] == 4800000


def test_excel_and_fair_csv_import(client, db):
    headers = auth_headers(login(client))
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Name", "Mobile", "Email", "Area", "Lead Source", "Remarks"])
    sheet.append(["Excel One", "01755555555", "one@example.com", "Dhanmondi", "Facebook", "Test"])
    sheet.append(["Excel Duplicate", "01755555555", "dup@example.com", "Gulshan", "Facebook", "Dup"])
    sheet.append(["Bad Mobile", "12345", "", "", "", "Bad"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    buffer.seek(0)

    imported = client.post(
        "/api/v1/crm/imports/leads",
        headers=headers,
        data={"duplicate_mode": "skip"},
        files={
            "file": (
                "leads.xlsx",
                buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert imported.status_code == 200, imported.text
    result = imported.json()
    assert result["success"] == 1
    assert result["skipped"] == 1
    assert result["failed"] == 1

    jobs = client.get("/api/v1/import-jobs", headers=headers).json()
    assert any(job["import_type"] == "crm_leads_excel" for job in jobs["items"])

    employee = client.post(
        "/api/v1/employees",
        headers=headers,
        json={"employee_code": "20260001", "full_name": "Fair Executive", "phone": "01700000001"},
    ).json()
    user = client.post(
        "/api/v1/users",
        headers=headers,
        json={
            "name": "Fair Executive Login",
            "email": "fair.exec@example.com",
            "password": "TestPass123",
            "role_id": _role_id(db, "sales_executive"),
            "employee_id": employee["id"],
        },
    )
    assert user.status_code == 201, user.text

    preview = client.post(
        "/api/v1/crm/imports/fair/preview",
        headers=headers,
        files={"file": ("20260001_fair.csv", b"Name,Mobile\nFair Lead,01766666666\n", "text/csv")},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["executive_name"] == "Fair Executive"
    assert preview.json()["rows"] == 1

    fair = client.post(
        "/api/v1/crm/imports/fair",
        headers=headers,
        files={"file": ("20260001_fair.csv", b"Name,Mobile\nFair Lead,01766666666\n", "text/csv")},
    )
    assert fair.status_code == 200, fair.text
    assert fair.json()["success"] == 1
    lead = client.get("/api/v1/crm/leads?search=Fair%20Lead", headers=headers).json()["items"][0]
    assert lead["assigned_sr_name"] == "Fair Executive Login"
    assert lead["lead_source_id"] is not None


def _role_id(db, slug):
    from sqlalchemy import select

    from app.models import Role

    return db.scalar(select(Role.id).where(Role.slug == slug))


def test_sms_queue_is_disabled_but_logged(client):
    headers = auth_headers(login(client))
    lead = _create_lead(client, headers, name="SMS Lead", mobile="01788888888")
    queued = client.post(
        "/api/v1/crm/sms/send",
        headers=headers,
        json={
            "lead_ids": [lead["id"]],
            "body": "Dear {customer_name}, thank you.",
            "wish_type": "none",
        },
    )
    assert queued.status_code == 200, queued.text
    assert queued.json()["queued"] == 1
    assert queued.json()["status"] == "disabled"
    assert "not connected" in queued.json()["message"]

    logs = client.get("/api/v1/crm/sms/logs", headers=headers).json()
    assert logs["total"] == 1
    assert logs["items"][0]["status"] == "disabled"


def test_reports_catalog_dashboard_and_exports(client):
    headers = auth_headers(login(client))
    lead = _create_lead(client, headers, name="Report Lead", mobile="01799999999")
    lookups = _lookup_options(client, headers)
    mapped = next(item for item in lookups["communication-statuses"] if item["name"] == "Booking Done")
    client.post(
        f"/api/v1/crm/leads/{lead['id']}/follow-ups",
        headers=headers,
        json={
            "communication_status_id": mapped["id"],
            "comment": "Deal closed.",
            "next_activity_type": "stop",
        },
    )

    catalog = client.get("/api/v1/crm/reports", headers=headers).json()
    assert len(catalog) == 14
    dashboard = client.get("/api/v1/crm/dashboard", headers=headers)
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["totals"]["total"] >= 1
    assert dashboard.json()["stage_cards"]

    funnel = client.get("/api/v1/crm/reports/funnel", headers=headers)
    assert funnel.status_code == 200, funnel.text
    conversions = [
        row["step_pct"] for row in funnel.json()["rows"] if isinstance(row["step_pct"], (int, float))
    ]
    assert all(value <= 100 for value in conversions)

    for slug in ("call", "user-wise", "source-wise", "team", "requirements", "missed"):
        response = client.get(f"/api/v1/crm/reports/{slug}", headers=headers)
        assert response.status_code == 200, (slug, response.text)

    excel = client.get(
        "/api/v1/crm/reports/source-wise/export?format=xlsx", headers=headers
    )
    assert excel.status_code == 200
    assert excel.content[:2] == b"PK"
    pdf = client.get("/api/v1/crm/reports/source-wise/export?format=pdf", headers=headers)
    assert pdf.status_code == 200
    assert pdf.content[:4] == b"%PDF"

    export_leads = client.get("/api/v1/crm/leads/export", headers=headers)
    assert export_leads.status_code == 200
    assert export_leads.content[:2] == b"PK"
    logs = client.get("/api/v1/audit-logs?action=export", headers=headers).json()
    assert logs["total"] >= 2


def test_employee_mobile_is_required_before_assigning_leads(client, db):
    headers = auth_headers(login(client))
    rep = _create_sales_user(db, "no.phone.rep@example.com", "No Phone Rep", slug="no_phone_rep")

    from app.models import Employee

    employee = db.get(Employee, rep.employee_id)
    assert employee is not None
    employee.phone = None
    db.commit()

    blocked = client.post(
        "/api/v1/crm/leads",
        headers=headers,
        json=_lead_payload(name="Blocked Assignment", mobile="01770000101", assigned_sr_id=rep.id),
    )
    assert blocked.status_code == 422, blocked.text
    assert blocked.json()["code"] == "employee_phone_required"
    assert "Add a mobile number" in blocked.json()["detail"]

    lead = _create_lead(client, headers, name="Waiting Lead", mobile="01770000102")
    bulk = client.post(
        "/api/v1/crm/leads/bulk/assign",
        headers=headers,
        json={"lead_ids": [lead["id"]], "user_id": rep.id},
    )
    assert bulk.status_code == 422, bulk.text
    assert bulk.json()["code"] == "employee_phone_required"


def test_new_assignment_stage_shows_assigned_leads_and_employee_details(client, db):
    headers = auth_headers(login(client))
    lookups = _lookup_options(client, headers)
    stage = next(item for item in lookups["lead-stages"] if item["name"] == "New Assignment")
    other_stage = next(item for item in lookups["lead-stages"] if item["id"] != stage["id"])
    rep = _create_seeded_role_user(db, "new.assignment.rep@example.com", "Assignment Rep", "sales_executive")

    assigned = _create_lead(
        client,
        headers,
        name="Assigned New Lead",
        mobile="01770000201",
        stage_id=stage["id"],
        assigned_sr_id=rep.id,
    )
    unassigned = _create_lead(
        client,
        headers,
        name="Unassigned New Lead",
        mobile="01770000202",
        stage_id=stage["id"],
    )
    other = _create_lead(
        client,
        headers,
        name="Other Stage Lead",
        mobile="01770000203",
        stage_id=other_stage["id"],
        assigned_sr_id=rep.id,
    )

    response = client.get("/api/v1/crm/leads", headers=headers, params={"stage_id": stage["id"]})
    assert response.status_code == 200, response.text
    body = response.json()
    ids = {item["id"] for item in body["items"]}
    assert assigned["id"] in ids
    assert unassigned["id"] not in ids
    assert other["id"] not in ids

    row = next(item for item in body["items"] if item["id"] == assigned["id"])
    assert row["assigned_sr_job_id"] == rep.employee.employee_code
    assert row["assigned_sr_phone"] == rep.employee.phone

    employee_leads = body["assignee_leads"][rep.id]
    employee_lead_ids = {item["id"] for item in employee_leads}
    assert assigned["id"] in employee_lead_ids
    assert other["id"] in employee_lead_ids
    assert unassigned["id"] not in employee_lead_ids

    dashboard = client.get("/api/v1/crm/dashboard", headers=headers).json()
    card = next(item for item in dashboard["stage_cards"] if item["stage_id"] == stage["id"])
    assert card["count"] == 1


def test_new_assignment_dedicated_endpoint_matches_stage_filter(client, db):
    headers = auth_headers(login(client))
    stage = next(item for item in _lookup_options(client, headers)["lead-stages"] if item["name"] == "New Assignment")
    other_stage = next(item for item in _lookup_options(client, headers)["lead-stages"] if item["id"] != stage["id"])
    rep = _create_seeded_role_user(db, "dedicated.na.rep@example.com", "Dedicated Rep", "sales_executive")

    assigned = _create_lead(
        client, headers, name="Dedicated Assigned", mobile="01770000301",
        stage_id=stage["id"], assigned_sr_id=rep.id,
    )
    unassigned = _create_lead(
        client, headers, name="Dedicated Unassigned", mobile="01770000302", stage_id=stage["id"],
    )
    other = _create_lead(
        client, headers, name="Dedicated Other", mobile="01770000303",
        stage_id=other_stage["id"], assigned_sr_id=rep.id,
    )

    response = client.get("/api/v1/crm/leads/new-assignment", headers=headers, params={"page_size": 25})
    assert response.status_code == 200, response.text
    body = response.json()
    ids = {item["id"] for item in body["items"]}
    assert assigned["id"] in ids
    assert unassigned["id"] not in ids
    assert other["id"] not in ids
    assert unassigned["id"] not in {item["id"] for item in body["assignee_leads"][rep.id]}
    assert other["id"] in {item["id"] for item in body["assignee_leads"][rep.id]}
    row = next(item for item in body["items"] if item["id"] == assigned["id"])
    assert row["assigned_sr_job_id"] == rep.employee.employee_code

    filtered = client.get(
        "/api/v1/crm/leads", headers=headers, params={"stage_id": stage["id"], "page_size": 25}
    ).json()
    assert {item["id"] for item in filtered["items"]} == ids

    searched = client.get(
        "/api/v1/crm/leads/new-assignment", headers=headers, params={"search": "Dedicated Assigned"}
    ).json()
    assert [item["id"] for item in searched["items"]] == [assigned["id"]]

    # A stage_id query parameter cannot point the endpoint at another stage.
    forced = client.get(
        "/api/v1/crm/leads/new-assignment", headers=headers, params={"stage_id": other_stage["id"]}
    ).json()
    assert {item["id"] for item in forced["items"]} == ids


def test_new_assignment_endpoint_needs_the_stage(client, db):
    headers = auth_headers(login(client))
    from sqlalchemy import select

    from app.models import CrmLeadStage

    stage = db.scalar(select(CrmLeadStage).where(CrmLeadStage.name == "New Assignment"))
    stage.name = "Renamed Stage"
    db.commit()
    response = client.get("/api/v1/crm/leads/new-assignment", headers=headers)
    assert response.status_code == 404, response.text



def test_assigned_leads_feed_reports_changes_and_removals(client, db):
    headers = auth_headers(login(client))
    rep = _create_seeded_role_user(db, "assigned.feed.rep@example.com", "Feed Rep", "sales_executive")
    newer = _create_lead(
        client, headers, name="Feed Newer", mobile="01770000401", assigned_sr_id=rep.id, lead_date="2026-05-02"
    )
    older = _create_lead(
        client, headers, name="Feed Older", mobile="01770000402", assigned_sr_id=rep.id, lead_date="2024-01-15"
    )
    never = _create_lead(client, headers, name="Feed Never Assigned", mobile="01770000403")

    def feed(**params):
        response = client.get("/api/v1/crm/leads/assigned", headers=headers, params=params)
        assert response.status_code == 200, response.text
        return response.json()

    body = feed()
    ids = [item["id"] for item in body["items"]]
    assert ids == [older["id"], newer["id"]]
    assert never["id"] not in ids
    assert body["items"][0]["assigned_sr_job_id"] == rep.employee.employee_code
    assert body["items"][0]["is_active"] is True
    assert "New Assignment" in body["stage_names"] and "Lead Fair" in body["source_names"]
    assert [item["id"] for item in feed(page=2, page_size=1)["items"]] == [newer["id"]]

    since = body["server_time"]
    assert feed(updated_since=since)["items"] == []

    assert client.delete(f"/api/v1/crm/leads/{older['id']}", headers=headers).status_code == 200
    unassigned = client.put(
        f"/api/v1/crm/leads/{newer['id']}",
        headers=headers,
        json={"name": "Feed Newer", "mobile": "01770000401", "assigned_sr_id": None},
    )
    assert unassigned.status_code == 200, unassigned.text

    changed = {item["id"]: item for item in feed(updated_since=since)["items"]}
    assert set(changed) == {older["id"], newer["id"]}
    assert changed[older["id"]]["deleted"] is True
    assert changed[older["id"]]["is_active"] is False
    assert changed[newer["id"]]["deleted"] is False
    assert changed[newer["id"]]["is_active"] is False
    assert changed[newer["id"]]["assigned_sr_job_id"] is None

    # The same moment written in Dhaka time gives the same rows.
    from datetime import datetime, timedelta, timezone

    dhaka = datetime.fromisoformat(since.replace("Z", "+00:00")).astimezone(timezone(timedelta(hours=6)))
    assert {item["id"] for item in feed(updated_since=dhaka.isoformat())["items"]} == set(changed)


def test_assigned_leads_feed_follows_lead_scope(client, db):
    headers = auth_headers(login(client))
    mine = _create_seeded_role_user(db, "feed.scope.mine@example.com", "Scope Mine", "sales_executive")
    other = _create_seeded_role_user(db, "feed.scope.other@example.com", "Scope Other", "sales_executive")
    own = _create_lead(client, headers, name="Scope Own", mobile="01770000411", assigned_sr_id=mine.id)
    _create_lead(client, headers, name="Scope Hidden", mobile="01770000412", assigned_sr_id=other.id)

    rep_headers = auth_headers(login(client, mine.email, "TestPass123"))
    response = client.get("/api/v1/crm/leads/assigned", headers=rep_headers)
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["items"]] == [own["id"]]


def test_sr_filter_any_lists_only_assigned_leads(client, db):
    headers = auth_headers(login(client))
    rep = _create_seeded_role_user(db, "any.filter.rep@example.com", "Any Rep", "sales_executive")
    assigned = _create_lead(client, headers, name="Any Assigned", mobile="01770000421", assigned_sr_id=rep.id)
    _create_lead(client, headers, name="Any Unassigned", mobile="01770000422")

    response = client.get("/api/v1/crm/leads", headers=headers, params={"sr_id": "any"})
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["items"]] == [assigned["id"]]
