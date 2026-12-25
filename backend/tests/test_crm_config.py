"""Part A: seed, master settings, teams, scope helpers and the demo seed."""

from datetime import date

import pytest
from sqlalchemy import func, select

from app.api.v1.crm.exports import safe_cell
from app.core.clock import utc_bounds_for_local_dates
from app.models import (
    AuditLog,
    CrmCampaign,
    CrmCommunicationStatus,
    CrmLead,
    CrmLeadSource,
    CrmLeadStage,
    CrmTeam,
    CrmTeamMember,
    DocumentSequence,
    Module,
    PermissionGroup,
    Role,
    RolePermission,
    SmsTemplate,
    User,
)
from app.seed import seed
from tests.conftest import auth_headers, create_user_with_permissions, login

EDIT = (False, True, True, False)
VIEW = (False, True, False, False)

BRIEF_STAGES = [
    ("New Assignment", 5),
    ("New Lead", 10),
    ("Not Interested", 0),
    ("Not Received", 5),
    ("Cancel", 0),
    ("Hold", 10),
    ("EMI", 60),
    ("Booking", 80),
    ("Token", 70),
    ("High Potential", 75),
    ("Potential", 50),
    ("Follow Up", 30),
    ("EXCHANGE", 40),
    ("Sold", 100),
    ("Interested", 40),
    ("Token Lead", 65),
    ("Registration & Handover", 100),
]

BRIEF_STATUSES = [
    "Call Received", "Call Not Received", "Busy", "Switched Off", "Wrong Number", "Interested",
    "Not Interested", "Call Back Later", "Visit Scheduled", "Visit Done", "Meeting Fixed",
    "Price Negotiation", "Token Money", "Booking Done", "WhatsApp Sent", "SMS Sent", "Email Sent",
    "Number Collected", "Decision Pending", "Will Visit Later",
]


def _admin(client):
    return auth_headers(login(client))


def _items(client, headers, entity, **params):
    response = client.get(f"/api/v1/crm/config/{entity}", headers=headers, params={"page_size": 200, **params})
    assert response.status_code == 200, response.text
    return response.json()["items"]


def _user(db, email, name, slug, flags=None):
    return create_user_with_permissions(
        db, email=email, name=name, permission_flags=flags or {"crm": EDIT, "crm_config": VIEW}, role_slug=slug
    )


# --------------------------------------------------------------------------- #
# Seed
# --------------------------------------------------------------------------- #
def test_stages_match_brief_in_order_with_probabilities(client):
    stages = _items(client, _admin(client), "lead-stages")
    assert [(row["name"], row["probability"]) for row in stages] == BRIEF_STAGES
    assert [row["sort_order"] for row in stages] == sorted(row["sort_order"] for row in stages)
    funnel = {row["name"]: row["funnel_order"] for row in stages}
    assert funnel["New Lead"] == 2 and funnel["Sold"] == 10 and funnel["Registration & Handover"] == 11
    assert funnel["Cancel"] is None and funnel["EMI"] is None and funnel["Hold"] is None


def test_communication_statuses_have_exactly_five_default_mappings(client):
    headers = _admin(client)
    statuses = _items(client, headers, "communication-statuses")
    assert [row["name"] for row in statuses] == BRIEF_STATUSES
    mapped = {row["name"]: row["mapped_stage_name"] for row in statuses if row["mapped_stage_id"]}
    assert mapped == {
        "Interested": "Interested",
        "Not Interested": "Not Interested",
        "Visit Scheduled": "Follow Up",
        "Token Money": "Token",
        "Booking Done": "Booking",
    }


def test_masters_roles_groups_sequences_and_templates(client, db):
    headers = _admin(client)
    assert [row["name"] for row in _items(client, headers, "lead-sources")] == [
        "Facebook", "Lead Fair", "Personal", "Walk-in", "Phone Call", "Website", "Referral", "Call Dashboard",
    ]
    assert {row["name"] for row in _items(client, headers, "lead-categories")} == {"Hot", "Warm", "Cold"}
    assert {row["name"] for row in _items(client, headers, "visit-places")} == {
        "Office", "Project Site", "Client Home", "Client Office",
    }
    assert {row["name"] for row in _items(client, headers, "visit-statuses")} == {
        "Scheduled", "Visited", "Cancelled", "Missed",
    }

    slugs = set(db.scalars(select(Role.slug)).all())
    assert {
        "super_admin", "admin", "crm_admin", "crm_user", "sales_executive", "team_leader",
        "customer_representative",
    } <= slugs

    codes = set(db.scalars(select(PermissionGroup.code)).all())
    assert {"crm_sold", "crm_import", "crm_facebook"} <= codes

    lead_sequence = db.scalar(select(DocumentSequence).where(DocumentSequence.key == "lead"))
    assert (lead_sequence.prefix, lead_sequence.padding) == ("L", 6)
    customer_sequence = db.scalar(select(DocumentSequence).where(DocumentSequence.key == "customer"))
    assert customer_sequence.prefix == "CUS-"
    assert db.scalar(select(Module.is_enabled).where(Module.code == "crm")) is True

    templates = set(db.scalars(select(SmsTemplate.name)).all())
    assert {"Eid Greeting", "Project Update", "Visit Invitation"} <= templates


def _flags(db, role_slug, group_code):
    row = db.execute(
        select(RolePermission)
        .join(Role, Role.id == RolePermission.role_id)
        .join(PermissionGroup, PermissionGroup.id == RolePermission.permission_group_id)
        .where(Role.slug == role_slug, PermissionGroup.code == group_code)
    ).scalar_one_or_none()
    if row is None:
        return (False, False, False, False)
    return (row.view_all, row.view, row.edit, row.delete)


def test_new_permission_groups_in_matrix(db):
    assert _flags(db, "crm_admin", "crm_sold") == (True, True, True, True)
    assert _flags(db, "team_leader", "crm_sold") == EDIT
    assert _flags(db, "sales_executive", "crm_sold") == (False, False, False, False)
    assert _flags(db, "crm_admin", "crm_import") == (True, True, True, True)
    assert _flags(db, "team_leader", "crm_import") == EDIT
    assert _flags(db, "crm_admin", "crm_facebook") == (True, True, True, True)
    assert _flags(db, "team_leader", "crm_facebook") == (False, False, False, False)
    assert _flags(db, "admin", "crm_facebook") == (True, True, True, True)


def test_seed_is_idempotent(db):
    def counts():
        return {
            "stages": db.scalar(select(func.count(CrmLeadStage.id))),
            "statuses": db.scalar(select(func.count(CrmCommunicationStatus.id))),
            "sources": db.scalar(select(func.count(CrmLeadSource.id))),
            "roles": db.scalar(select(func.count(Role.id))),
            "permissions": db.scalar(select(func.count(RolePermission.id))),
            "templates": db.scalar(select(func.count(SmsTemplate.id))),
            "sequences": db.scalar(select(func.count(DocumentSequence.id))),
        }

    before = counts()
    seed()
    seed()
    db.expire_all()
    assert counts() == before


# --------------------------------------------------------------------------- #
# Config API
# --------------------------------------------------------------------------- #
def test_every_config_mutation_is_audited(client, db):
    headers = _admin(client)
    created = client.post("/api/v1/crm/config/areas", headers=headers, json={"name": "Audit Area"})
    assert created.status_code == 201, created.text
    area_id = created.json()["id"]
    assert client.put(
        f"/api/v1/crm/config/areas/{area_id}", headers=headers, json={"name": "Audit Area 2", "sort_order": 3}
    ).status_code == 200
    assert client.delete(f"/api/v1/crm/config/areas/{area_id}", headers=headers).status_code == 200

    actions = db.scalars(
        select(AuditLog.action).where(AuditLog.entity_type == "crm_areas", AuditLog.entity_id == area_id)
    ).all()
    assert sorted(actions) == ["create", "delete", "update"]

    team = client.post("/api/v1/crm/teams", headers=headers, json={"name": "Audit Team"})
    assert team.status_code == 201, team.text
    team_id = team.json()["id"]
    client.put(f"/api/v1/crm/teams/{team_id}", headers=headers, json={"name": "Audit Team B"})
    client.delete(f"/api/v1/crm/teams/{team_id}", headers=headers)
    actions = db.scalars(
        select(AuditLog.action).where(AuditLog.entity_type == "crm_teams", AuditLog.entity_id == team_id)
    ).all()
    assert sorted(actions) == ["create", "delete", "update"]


def test_delete_in_use_gives_409_and_unused_deletes(client):
    headers = _admin(client)
    categories = _items(client, headers, "lead-categories")
    hot = next(row for row in categories if row["name"] == "Hot")
    lead = client.post(
        "/api/v1/crm/leads",
        headers=headers,
        json={"name": "Used Lead", "mobile": "01712345678", "lead_category_id": hot["id"]},
    )
    assert lead.status_code == 201, lead.text
    blocked = client.delete(f"/api/v1/crm/config/lead-categories/{hot['id']}", headers=headers)
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "in_use"
    assert "inactive" in blocked.json()["detail"]

    # A stage that a status maps to is also protected.
    stages = _items(client, headers, "lead-stages")
    token = next(row for row in stages if row["name"] == "Token")
    assert client.delete(f"/api/v1/crm/config/lead-stages/{token['id']}", headers=headers).status_code == 409

    unused = next(row for row in categories if row["name"] == "Cold")
    assert client.delete(f"/api/v1/crm/config/lead-categories/{unused['id']}", headers=headers).status_code == 200


def test_campaign_facebook_form_id_must_be_unique(client):
    headers = _admin(client)
    first = client.post(
        "/api/v1/crm/config/campaigns", headers=headers, json={"name": "FB One", "facebook_form_id": "form-123"}
    )
    assert first.status_code == 201, first.text
    duplicate = client.post(
        "/api/v1/crm/config/campaigns", headers=headers, json={"name": "FB Two", "facebook_form_id": "form-123"}
    )
    assert duplicate.status_code == 422
    assert "FB One" in duplicate.json()["detail"]
    # Editing a campaign that keeps its own form id is fine.
    keep = client.put(
        f"/api/v1/crm/config/campaigns/{first.json()['id']}",
        headers=headers,
        json={"name": "FB One Renamed", "facebook_form_id": "form-123"},
    )
    assert keep.status_code == 200, keep.text
    # Blank form ids may repeat.
    for name in ("No Form A", "No Form B"):
        assert client.post(
            "/api/v1/crm/config/campaigns", headers=headers, json={"name": name, "facebook_form_id": ""}
        ).status_code == 201


def test_campaign_duration_dates_are_saved_and_validated(client):
    headers = _admin(client)
    created = client.post(
        "/api/v1/crm/config/campaigns",
        headers=headers,
        json={"name": "Duration Campaign", "start_date": "2026-12-01", "end_date": "2026-12-31"},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["start_date"] == "2026-12-01"
    assert body["end_date"] == "2026-12-31"

    listed = client.get("/api/v1/crm/config/campaigns", headers=headers)
    row = next(item for item in listed.json()["items"] if item["id"] == body["id"])
    assert (row["start_date"], row["end_date"]) == ("2026-12-01", "2026-12-31")

    reversed_dates = client.post(
        "/api/v1/crm/config/campaigns",
        headers=headers,
        json={"name": "Reversed Campaign", "start_date": "2026-12-31", "end_date": "2026-12-01"},
    )
    assert reversed_dates.status_code == 422
    assert reversed_dates.json()["code"] == "invalid_campaign_duration"

    updated = client.put(
        f"/api/v1/crm/config/campaigns/{body['id']}",
        headers=headers,
        json={"name": "Duration Campaign", "start_date": None, "end_date": None},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["start_date"] is None
    assert updated.json()["end_date"] is None


def test_duplicate_names_and_funnel_order_are_rejected(client):
    headers = _admin(client)
    assert client.post("/api/v1/crm/config/areas", headers=headers, json={"name": "dhanmondi"}).status_code == 409
    stages = _items(client, headers, "lead-stages")
    new_lead = next(row for row in stages if row["name"] == "New Lead")
    clash = client.put(
        f"/api/v1/crm/config/lead-stages/{new_lead['id']}",
        headers=headers,
        json={"name": "New Lead", "probability": 10, "funnel_order": 3, "sort_order": 20},
    )
    assert clash.status_code == 422
    assert "Follow Up" in clash.json()["detail"]
    ok = client.put(
        f"/api/v1/crm/config/lead-stages/{new_lead['id']}",
        headers=headers,
        json={"name": "New Lead", "probability": 12, "funnel_order": 2, "sort_order": 20},
    )
    assert ok.status_code == 200 and ok.json()["probability"] == 12


def test_team_members_removal_and_one_team_per_user(client, db):
    headers = _admin(client)
    leader = _user(db, "lead.one@example.com", "Leader One", "lead_one")
    a = _user(db, "mem.a@example.com", "Member A", "mem_a")
    b = _user(db, "mem.b@example.com", "Member B", "mem_b")

    alpha = client.post(
        "/api/v1/crm/teams",
        headers=headers,
        json={"name": "Alpha", "leader_user_id": leader.id, "member_ids": [a.id, b.id]},
    )
    assert alpha.status_code == 201, alpha.text
    alpha_id = alpha.json()["id"]
    assert set(alpha.json()["member_ids"]) == {a.id, b.id, leader.id}

    # Dropping B from the list removes B.
    updated = client.put(
        f"/api/v1/crm/teams/{alpha_id}",
        headers=headers,
        json={"name": "Alpha", "leader_user_id": leader.id, "member_ids": [a.id]},
    )
    assert updated.status_code == 200, updated.text
    assert set(updated.json()["member_ids"]) == {a.id, leader.id}
    assert db.scalar(select(func.count(CrmTeamMember.id)).where(CrmTeamMember.user_id == b.id)) == 0

    # Adding A to another team moves them and says so.
    beta = client.post(
        "/api/v1/crm/teams", headers=headers, json={"name": "Beta", "member_ids": [a.id, b.id]}
    )
    assert beta.status_code == 201, beta.text
    assert any("Member A" in warning for warning in beta.json()["warnings"])
    db.expire_all()
    memberships = db.scalars(select(CrmTeamMember.team_id).where(CrmTeamMember.user_id == a.id)).all()
    assert memberships == [beta.json()["id"]]
    for user in (a, b, leader):
        assert db.scalar(select(func.count(CrmTeamMember.id)).where(CrmTeamMember.user_id == user.id)) <= 1


def test_team_rejects_inactive_leader_and_duplicate_name(client, db):
    headers = _admin(client)
    inactive = _user(db, "gone@example.com", "Gone User", "gone_user")
    inactive.status = "inactive"
    db.commit()
    bad = client.post("/api/v1/crm/teams", headers=headers, json={"name": "Bad", "leader_user_id": inactive.id})
    assert bad.status_code == 422
    assert client.post("/api/v1/crm/teams", headers=headers, json={"name": "Dup"}).status_code == 201
    assert client.post("/api/v1/crm/teams", headers=headers, json={"name": "dup"}).status_code == 409


def test_team_with_leads_cannot_be_deleted(client, db):
    headers = _admin(client)
    member = _user(db, "tm@example.com", "Team Man", "team_man")
    team = client.post("/api/v1/crm/teams", headers=headers, json={"name": "Busy", "member_ids": [member.id]}).json()
    lead = client.post(
        "/api/v1/crm/leads",
        headers=headers,
        json={"name": "Team Lead", "mobile": "01712345679", "assigned_sr_id": member.id},
    )
    assert lead.status_code == 201, lead.text
    assert lead.json()["team_id"] == team["id"]
    assert client.delete(f"/api/v1/crm/teams/{team['id']}", headers=headers).status_code == 409


def test_crm_settings_whitelist_and_validation(client, db):
    headers = _admin(client)
    put = lambda key, value: client.put(f"/api/v1/crm/settings/{key}", headers=headers, json={"value": value})  # noqa: E731

    assert put("not_a_real_key", 1).status_code == 422
    assert put("facebook_auto_assign_enabled", "yes").status_code == 422
    assert put("facebook_auto_assign_enabled", True).status_code == 200
    assert put("facebook_auto_assign_weights", {"conversion": -1, "follow_up": 1, "load": 1}).status_code == 422
    assert put("facebook_auto_assign_weights", {"conversion": 0, "follow_up": 0, "load": 0}).status_code == 422
    assert put("facebook_auto_assign_weights", {"conversion": 1}).status_code == 422
    assert put("facebook_auto_assign_weights", {"conversion": 2, "follow_up": 1, "load": 1}).status_code == 200
    assert put("facebook_eligible_user_ids", ["missing-user"]).status_code == 422
    user = db.scalar(select(User.id).limit(1))
    assert put("facebook_eligible_user_ids", [user]).status_code == 200

    logs = db.scalars(
        select(AuditLog).where(AuditLog.entity_type == "crm_setting", AuditLog.action == "update")
    ).all()
    assert len(logs) == 3 and all(log.entity_id for log in logs)


def test_assignable_users_are_crm_capable_and_have_role_slug(client, db):
    headers = _admin(client)
    _user(db, "crmish@example.com", "Crm Person", "crm_person")
    create_user_with_permissions(db, "acc@example.com", "Accounts Person", {"accounts": EDIT}, role_slug="acc_only")
    response = client.get("/api/v1/crm/assignable-users", headers=headers)
    assert response.status_code == 200
    emails = {row["email"]: row for row in response.json()}
    assert "crmish@example.com" in emails and emails["crmish@example.com"]["role_slug"] == "crm_person"
    assert "acc@example.com" not in emails
    assert "admin@example.com" in emails


def test_me_scope_endpoint(client, db):
    admin = _admin(client)
    assert client.get("/api/v1/crm/me/scope", headers=admin).json()["scope"] == "all"

    leader = _user(db, "scope.tl@example.com", "Scope TL", "scope_tl")
    _user(db, "scope.se@example.com", "Scope SE", "scope_se")
    team = client.post(
        "/api/v1/crm/teams", headers=admin, json={"name": "Scope Team", "leader_user_id": leader.id}
    )
    assert team.status_code == 201
    tl_headers = auth_headers(login(client, "scope.tl@example.com", "TestPass123"))
    info = client.get("/api/v1/crm/me/scope", headers=tl_headers).json()
    assert info["scope"] == "team" and info["team_ids"] == [team.json()["id"]] and info["label"]
    se_headers = auth_headers(login(client, "scope.se@example.com", "TestPass123"))
    assert client.get("/api/v1/crm/me/scope", headers=se_headers).json()["scope"] == "own"
    assert client.get("/api/v1/crm/me/scope").status_code == 401


# --------------------------------------------------------------------------- #
# Scope rewrite (role-agnostic)
# --------------------------------------------------------------------------- #
def test_team_scope_follows_team_leadership_not_role_slug(client, db):
    admin = _admin(client)
    leader = _user(db, "any.role@example.com", "Any Role Leader", "any_role")
    member = _user(db, "any.member@example.com", "Any Member", "any_member")
    outsider = _user(db, "any.out@example.com", "Any Outsider", "any_outsider")
    client.post(
        "/api/v1/crm/teams",
        headers=admin,
        json={"name": "Role Free Team", "leader_user_id": leader.id, "member_ids": [member.id]},
    )

    def make(name, mobile, **kwargs):
        response = client.post(
            "/api/v1/crm/leads", headers=admin, json={"name": name, "mobile": mobile, **kwargs}
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    member_lead = make("Member Lead", "01711111111", assigned_sr_id=member.id)
    outsider_lead = make("Outsider Lead", "01722222222", assigned_sr_id=outsider.id)

    headers = auth_headers(login(client, "any.role@example.com", "TestPass123"))
    ids = {row["id"] for row in client.get("/api/v1/crm/leads", headers=headers).json()["items"]}
    assert member_lead in ids and outsider_lead not in ids
    assert client.get(f"/api/v1/crm/leads/{outsider_lead}", headers=headers).status_code == 404

    # An inactive team no longer grants team scope.
    team = db.scalar(select(CrmTeam).where(CrmTeam.name == "Role Free Team"))
    team.is_active = False
    db.commit()
    ids = {row["id"] for row in client.get("/api/v1/crm/leads", headers=headers).json()["items"]}
    assert member_lead not in ids


def test_creator_loses_access_after_assignment_to_someone_else(client, db):
    admin = _admin(client)
    creator = _user(db, "creator@example.com", "Creator", "creator_role")
    other = _user(db, "other.sr@example.com", "Other SR", "other_sr")
    creator_headers = auth_headers(login(client, "creator@example.com", "TestPass123"))

    lead = client.post(
        "/api/v1/crm/leads", headers=creator_headers, json={"name": "Created By Me", "mobile": "01733333333"}
    )
    assert lead.status_code == 201, lead.text
    lead_id = lead.json()["id"]
    # Unassigned and created by me: visible.
    assert client.get(f"/api/v1/crm/leads/{lead_id}", headers=creator_headers).status_code == 200

    assigned = client.post(
        "/api/v1/crm/leads/bulk/assign", headers=admin, json={"lead_ids": [lead_id], "user_id": other.id}
    )
    assert assigned.status_code == 200 and assigned.json()["updated"] == 1
    assert client.get(f"/api/v1/crm/leads/{lead_id}", headers=creator_headers).status_code == 404
    listed = client.get("/api/v1/crm/leads", headers=creator_headers).json()["items"]
    assert all(row["id"] != lead_id for row in listed)


# --------------------------------------------------------------------------- #
# Clock and export helpers
# --------------------------------------------------------------------------- #
def test_utc_bounds_for_local_dates_uses_company_timezone(db):
    start, end = utc_bounds_for_local_dates(db, date(2026, 12, 12), date(2026, 12, 12))
    # Asia/Dhaka is UTC+6: local midnight is 18:00 UTC the previous day.
    assert start.isoformat() == "2026-12-11T18:00:00"
    assert end.isoformat() == "2026-12-12T18:00:00"
    assert utc_bounds_for_local_dates(db, None, None) == (None, None)


def test_safe_cell_blocks_formula_injection():
    assert safe_cell("=SUM(A1:A2)") == "'=SUM(A1:A2)"
    assert safe_cell("+8801712345678") == "'+8801712345678"
    assert safe_cell("-1+2") == "'-1+2"
    assert safe_cell("@cmd") == "'@cmd"
    assert safe_cell("Plain text") == "Plain text"
    assert safe_cell(42) == 42
    assert safe_cell(None) is None


def test_lead_export_neutralises_formulas(client):
    from io import BytesIO

    from openpyxl import load_workbook

    headers = _admin(client)
    created = client.post(
        "/api/v1/crm/leads",
        headers=headers,
        json={"name": "Formula Lead", "mobile": "01744444444", "address": "=HYPERLINK(\"http://x\")"},
    )
    assert created.status_code == 201, created.text
    export = client.get("/api/v1/crm/leads/export", headers=headers)
    assert export.status_code == 200
    sheet = load_workbook(BytesIO(export.content)).active
    values = [cell.value for row in sheet.iter_rows() for cell in row if isinstance(cell.value, str)]
    assert not any(value.startswith("=") for value in values)
    assert any(value.startswith("'=HYPERLINK") for value in values)
