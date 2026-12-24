"""Regression tests for the December 2026 security review fixes."""

import io

from sqlalchemy import select

from app.models import AuditLog, CrmLead, CrmTeam, CrmTeamMember, Role, User
from tests.conftest import auth_headers, create_user_with_permissions, job_id_for, login

CRM_EDIT = {"crm": (False, True, True, False)}


def _sales_user(db, email, name):
    return create_user_with_permissions(db, email, name, CRM_EDIT)


def _lead(client, headers, mobile="01711111111", **extra):
    response = client.post("/api/v1/crm/leads", headers=headers, json={"name": "Test Lead", "mobile": mobile, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def test_audit_log_never_stores_password_hashes(client, db):
    headers = auth_headers(login(client))
    role = db.scalar(select(Role).where(Role.slug == "admin"))
    created = client.post(
        "/api/v1/users",
        headers=headers,
        json={"name": "Audit Person", "email": "audit@example.com", "password": "Secret12345", "role_id": role.id},
    )
    assert created.status_code == 201, created.text
    rows = db.scalars(select(AuditLog).where(AuditLog.entity_type == "user")).all()
    assert rows
    for row in rows:
        for values in (row.old_values or {}, row.new_values or {}):
            assert "password_hash" not in values
            assert "password" not in values


def test_only_super_admin_manages_super_admins(client, db):
    admin_role = db.scalar(select(Role).where(Role.slug == "admin"))
    super_role = db.scalar(select(Role).where(Role.slug == "super_admin"))
    manager = create_user_with_permissions(
        db, "manager@example.com", "User Manager", {"user_management": (True, True, True, True)}
    )
    headers = auth_headers(login(client, "manager@example.com", "TestPass123"))

    escalate = client.post(
        "/api/v1/users",
        headers=headers,
        json={"name": "Sneaky", "email": "sneaky@example.com", "password": "Secret12345", "role_id": super_role.id},
    )
    assert escalate.status_code == 403
    assert escalate.json()["code"] == "super_admin_only"

    self_promote = client.put(
        f"/api/v1/users/{manager.id}",
        headers=headers,
        json={"name": manager.name, "email": manager.email, "role_id": super_role.id, "employee_id": manager.employee_id},
    )
    assert self_promote.status_code in (403, 422)

    super_admin = db.scalar(select(User).where(User.email == "admin@example.com"))
    demote = client.put(
        f"/api/v1/users/{super_admin.id}",
        headers=headers,
        json={
            "name": super_admin.name,
            "email": super_admin.email,
            "role_id": admin_role.id,
            "employee_id": super_admin.employee_id,
        },
    )
    assert demote.status_code == 403


def test_admin_password_change_ends_sessions(client, db):
    target = _sales_user(db, "victim@example.com", "Victim")
    victim_tokens = login(client, "victim@example.com", "TestPass123")
    admin_headers = auth_headers(login(client))
    changed = client.put(
        f"/api/v1/users/{target.id}",
        headers=admin_headers,
        json={
            "name": target.name,
            "email": target.email,
            "role_id": target.role_id,
            "employee_id": target.employee_id,
            "password": "NewSecret123",
        },
    )
    assert changed.status_code == 200, changed.text
    assert client.get("/api/v1/auth/me", headers=auth_headers(victim_tokens)).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": victim_tokens["refresh_token"]}).status_code == 401


def test_logout_all_invalidates_access_tokens(client):
    tokens = login(client)
    other = login(client)
    # No refresh token in the body + a bearer token = sign out everywhere.
    response = client.post("/api/v1/auth/logout", headers=auth_headers(tokens), json={})
    assert response.status_code == 200, response.text
    assert client.get("/api/v1/auth/me", headers=auth_headers(other)).status_code == 401


def test_logout_without_bearer_revokes_refresh_token(client):
    tokens = login(client)
    response = client.post("/api/v1/auth/logout", json={"refresh_token": tokens["refresh_token"]})
    assert response.status_code == 200
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401


def test_ip_rate_limit_on_failed_logins(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "login_ip_max_failures", 3)
    for attempt in range(3):
        response = client.post("/api/v1/auth/login", json={"job_id": f"NOBODY{attempt}", "password": "WrongPass123"})
        assert response.status_code == 401
    blocked = client.post("/api/v1/auth/login", json={"job_id": job_id_for("admin@example.com"), "password": "AdminDemo2026"})
    assert blocked.status_code == 429
    assert blocked.json()["code"] == "rate_limited"


def test_sales_executive_cannot_reassign_leads(client, db):
    se = _sales_user(db, "se@example.com", "Sales Exec")
    other = _sales_user(db, "other@example.com", "Other Exec")
    headers = auth_headers(login(client, "se@example.com", "TestPass123"))

    assert client.get("/api/v1/crm/me/scope", headers=headers).json()["can_reassign"] is False

    # Creating a lead for someone else is refused; for yourself it is fine.
    refused = client.post(
        "/api/v1/crm/leads", headers=headers, json={"name": "Lead X", "mobile": "01722222222", "assigned_sr_id": other.id}
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == "reassign_not_allowed"
    lead = _lead(client, headers, assigned_sr_id=se.id)

    moved = client.put(
        f"/api/v1/crm/leads/{lead['id']}",
        headers=headers,
        json={"name": lead["name"], "mobile": lead["mobile"], "assigned_sr_id": other.id},
    )
    assert moved.status_code == 403
    # Saving without touching the assignee still works.
    renamed = client.put(
        f"/api/v1/crm/leads/{lead['id']}", headers=headers, json={"name": "Renamed Lead", "mobile": lead["mobile"]}
    )
    assert renamed.status_code == 200, renamed.text

    for action, body in (
        ("assign", {"lead_ids": [lead["id"]], "user_id": other.id, "role": "sr"}),
        ("transfer", {"lead_ids": [lead["id"]], "to_user_id": other.id, "role": "sr"}),
        ("shuffle", {"lead_ids": [lead["id"]], "user_ids": [other.id], "role": "sr"}),
    ):
        response = client.post(f"/api/v1/crm/leads/bulk/{action}", headers=headers, json=body)
        assert response.status_code in (403, 422), (action, response.text)
        if response.status_code == 422:
            continue
        assert response.json()["code"] == "reassign_not_allowed"


def test_team_leader_can_reassign_team_leads(client, db):
    tl = _sales_user(db, "tl@example.com", "Team Lead")
    member = _sales_user(db, "member@example.com", "Member")
    team = CrmTeam(name="Alpha", leader_user_id=tl.id)
    db.add(team)
    db.flush()
    db.add(CrmTeamMember(team_id=team.id, user_id=member.id))
    db.commit()
    headers = auth_headers(login(client, "tl@example.com", "TestPass123"))
    assert client.get("/api/v1/crm/me/scope", headers=headers).json()["can_reassign"] is True
    lead = _lead(client, headers, assigned_sr_id=tl.id)
    response = client.post(
        "/api/v1/crm/leads/bulk/assign",
        headers=headers,
        json={"lead_ids": [lead["id"]], "user_id": member.id, "role": "sr"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["updated"] == 1


def test_bulk_by_filter_skips_deleted_leads(client, db):
    headers = auth_headers(login(client))
    kept = _lead(client, headers, mobile="01733333333")
    gone = _lead(client, headers, mobile="01744444444")
    assert client.post("/api/v1/crm/leads/bulk/delete", headers=headers, json={"lead_ids": [gone["id"]]}).status_code == 200
    response = client.post("/api/v1/crm/leads/bulk/junk", headers=headers, json={"filters": {}})
    assert response.status_code == 200, response.text
    db.expire_all()
    assert db.get(CrmLead, kept["id"]).status == "junk" or db.get(CrmLead, kept["id"]).is_junk
    deleted = db.get(CrmLead, gone["id"])
    assert deleted.is_deleted
    assert not getattr(deleted, "is_junk", False) and deleted.status != "junk"


def test_attachment_type_and_content_checks(client):
    headers = auth_headers(login(client))
    lead = _lead(client, headers, mobile="01755555555")

    def upload(name, content, entity_type="crm_lead"):
        return client.post(
            "/api/v1/attachments",
            headers=headers,
            data={"entity_type": entity_type, "entity_id": lead["id"]},
            files={"file": (name, io.BytesIO(content), "application/octet-stream")},
        )

    assert upload("page.html", b"<script>alert(1)</script>").status_code == 422
    assert upload("fake.png", b"<svg onload=alert(1)>").status_code == 422
    assert upload("empty.pdf", b"").status_code == 422
    assert upload("me.png", b"\x89PNG\r\n\x1a\n" + b"0" * 20, entity_type="user_avatar").status_code == 422
    ok = upload("plan.pdf", b"%PDF-1.4\n%test\n")
    assert ok.status_code == 201, ok.text
    download = client.get(f"/api/v1/attachments/{ok.json()['id']}/download", headers=headers)
    assert download.status_code == 200
    assert download.headers["x-content-type-options"] == "nosniff"
    assert download.headers["content-disposition"].startswith("attachment")


def test_import_rejects_over_long_fields(client):
    headers = auth_headers(login(client))
    csv_text = "Name,Mobile,Address\n" + ("A" * 400) + ",01766666666,Dhaka\n"
    response = client.post(
        "/api/v1/crm/imports/leads/preview",
        headers=headers,
        files={"file": ("leads.csv", io.BytesIO(csv_text.encode()), "text/csv")},
    )
    assert response.status_code in (200, 422), response.text
    if response.status_code == 200:
        body = response.json()
        assert body.get("valid", body.get("valid_count", 0)) in (0, [])


def test_broken_workbook_is_422(client):
    headers = auth_headers(login(client))
    response = client.post(
        "/api/v1/crm/imports/leads/preview",
        headers=headers,
        files={"file": ("leads.xlsx", io.BytesIO(b"PK\x03\x04 not really a workbook"), "application/octet-stream")},
    )
    assert response.status_code == 422


def test_call_logs_date_filter_works(client):
    headers = auth_headers(login(client))
    response = client.get("/api/v1/crm/call-logs?date_from=2026-01-01&date_to=2026-12-31", headers=headers)
    assert response.status_code == 200, response.text


def test_huge_money_value_is_422_not_500(client):
    headers = auth_headers(login(client))
    lead = _lead(client, headers, mobile="01777777777")
    response = client.post(
        f"/api/v1/crm/leads/{lead['id']}/requirements",
        headers=headers,
        json={"budget_min": 1e30, "budget_max": 1e31},
    )
    assert response.status_code == 422


def test_security_headers_on_api(client):
    response = client.get("/api/v1/health")
    assert response.headers.get("x-content-type-options") == "nosniff"
    assert response.headers.get("x-frame-options") == "DENY"


def test_facebook_webhook_rejects_oversized_body(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "webhook_max_bytes", 1000)
    response = client.post(
        "/api/v1/crm/facebook/webhook",
        content=b"{" + b" " * 5000 + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413
