"""Part F: every CRM mutation writes an audit row that points at a real record."""

from datetime import timedelta

from sqlalchemy import func, select

from app.core.clock import local_now
from app.models import AuditLog, CrmLead
from tests.test_crm import (
    _create_lead,
    _create_sales_user,
    _lookup_options,
    _user_token,
    auth_headers,
    login,
)

API = "/api/v1/crm"


def _audit_count(db) -> int:
    db.expire_all()
    return db.scalar(select(func.count()).select_from(AuditLog)) or 0


def _newest(db, since: int) -> list[AuditLog]:
    db.expire_all()
    rows = db.scalars(select(AuditLog).order_by(AuditLog.created_at, AuditLog.id)).all()
    return list(rows)[since:]


def test_every_crm_mutation_writes_an_audit_row_with_an_entity_id(client, db):
    headers = auth_headers(login(client))
    lookups = _lookup_options(client, headers)
    se = _create_sales_user(db, "audit.se@example.com", "Audit SE", slug="audit_se")
    leader = _create_sales_user(db, "audit.tl@example.com", "Audit TL", slug="audit_tl")
    now = local_now(db)

    calls: list[tuple[str, str, str, dict | None, bool]] = []
    state: dict = {}
    problems: list[str] = []

    def call(label, method, url, body=None, *, expect_entity=True, expected=(200, 201), as_headers=None):
        before = _audit_count(db)
        response = client.request(method, f"{API}{url}", headers=as_headers or headers, json=body)
        if response.status_code not in expected:
            problems.append(f"{label}: {method} {url} -> {response.status_code} {response.text[:200]}")
            return None
        added = _newest(db, before)
        if not added:
            problems.append(f"{label}: no audit row written")
        elif expect_entity and not any(row.entity_id for row in added):
            problems.append(f"{label}: audit row has no entity id")
        calls.append((label, method, url, body, expect_entity))
        return response.json() if response.content else None

    # --- configuration -------------------------------------------------------
    area = call("config create", "POST", "/config/areas", {"name": "Audit Area", "is_active": True})
    call("config update", "PUT", f"/config/areas/{area['id']}", {"name": "Audit Area 2", "is_active": True})
    call("config delete", "DELETE", f"/config/areas/{area['id']}")
    team = call(
        "team create", "POST", "/teams",
        {"name": "Audit Team", "leader_user_id": leader.id, "member_ids": [se.id], "is_active": True},
    )
    call(
        "team update", "PUT", f"/teams/{team['id']}",
        {"name": "Audit Team 2", "leader_user_id": leader.id, "member_ids": [se.id], "is_active": True},
    )
    call("setting", "PUT", "/settings/facebook_auto_assign_enabled", {"value": False})

    # --- leads ---------------------------------------------------------------
    lead = _create_lead(client, headers, name="Audit Lead", mobile="01711110001")
    lead2 = _create_lead(client, headers, name="Audit Lead Two", mobile="01711110002")
    lead3 = _create_lead(client, headers, name="Audit Lead Three", mobile="01711110003")
    lead4 = _create_lead(client, headers, name="Audit Lead Four", mobile="01711110004")
    lead5 = _create_lead(client, headers, name="Audit Lead Five", mobile="01711110005")
    call(
        "lead create", "POST", "/leads",
        {"name": "Audit Lead Six", "mobile": "01711110006"},
    )
    call("lead update", "PUT", f"/leads/{lead['id']}", {"name": "Audit Lead Renamed", "mobile": "01711110001"})
    stage = lookups["lead-stages"][1]
    call("stage change", "POST", f"/leads/{lead['id']}/stage", {"stage_id": stage["id"], "note": "audit"})
    token_status = next(item for item in lookups["communication-statuses"] if item["name"] == "Token Money")
    call(
        "follow-up", "POST", f"/leads/{lead['id']}/follow-ups",
        {
            "communication_status_id": token_status["id"],
            "comment": "Audit follow-up comment",
            "next_activity_type": "follow_up",
            "next_activity_at": (now + timedelta(days=1)).isoformat(timespec="seconds"),
        },
    )
    call("requirement", "POST", f"/leads/{lead['id']}/requirements", {"size": "1200 sqft", "description": "Audit"})
    call("note", "POST", f"/leads/{lead['id']}/notes", {"note": "Audit note"})
    call("bulk assign", "POST", "/leads/bulk/assign", {"lead_ids": [lead2["id"]], "user_id": se.id})
    call("bulk transfer", "POST", "/leads/bulk/transfer", {"lead_ids": [lead2["id"]], "to_user_id": leader.id})
    call(
        "bulk shuffle", "POST", "/leads/bulk/shuffle",
        {"lead_ids": [lead2["id"], lead3["id"]], "user_ids": [se.id, leader.id]},
    )
    call("junk", "POST", f"/leads/{lead3['id']}/junk", {"reason": "Audit junk"})
    call("restore", "POST", f"/leads/{lead3['id']}/restore")
    call("bulk junk", "POST", "/leads/bulk/junk", {"lead_ids": [lead3["id"]], "reason": "Audit bulk junk"})
    call("convert", "POST", f"/leads/{lead4['id']}/convert", {"allow_duplicate": False})
    call("sold", "POST", f"/leads/{lead4['id']}/sold", {"sold_amount": 1000000})
    call("bulk convert", "POST", "/leads/bulk/convert", {"lead_ids": [lead5["id"]], "allow_duplicate": False})
    call("delete", "DELETE", f"/leads/{lead3['id']}")
    call("undelete", "POST", f"/leads/{lead3['id']}/undelete")
    call("bulk delete", "POST", "/leads/bulk/delete", {"lead_ids": [lead3["id"]]})

    # --- visits --------------------------------------------------------------
    place = lookups["visit-places"][0]["id"]
    visit_date = (now.date() + timedelta(days=3)).isoformat()
    visits = []
    for index in range(4):
        created = call(
            f"visit create {index}", "POST", "/visits",
            {"lead_id": lead["id"], "visit_place_id": place, "visit_date": visit_date, "visit_time": "10:30"},
        )
        visits.append(created["id"])
    call("visit update", "PUT", f"/visits/{visits[0]}", {"note": "Audit note", "visit_date": visit_date})
    call("visit cancel", "POST", f"/visits/{visits[1]}/cancel", {"reason": "Client asked to cancel"})
    call("visit missed", "POST", f"/visits/{visits[2]}/missed")
    call("visit complete", "POST", f"/visits/{visits[0]}/complete", {"outcome": "Liked it", "next_activity_type": "stop"})
    call("visit delete", "DELETE", f"/visits/{visits[3]}")

    # --- sms / facebook ------------------------------------------------------
    call(
        "sms queue", "POST", "/sms/send",
        {"lead_ids": [lead["id"]], "body": "Hello {customer_name}", "wish_type": "none"},
    )
    test_row = call("fb test lead", "POST", "/facebook/inbox/test", {"name": "Audit FB", "mobile": "01711110099"})
    inbox = client.get(f"{API}/facebook/inbox", headers=headers).json()
    rows = inbox["items"]
    assert len(rows) == 1 and test_row["accepted"] == 1
    fb_id = rows[0]["id"]
    call("fb update", "PUT", f"/facebook/inbox/{fb_id}", {"remarks": "Audit remark"})
    call("fb transfer", "POST", f"/facebook/inbox/{fb_id}/transfer", {"assigned_user_id": se.id})
    call("fb convert", "POST", f"/facebook/inbox/{fb_id}/convert", {"mode": "unassigned"})
    call("fb test lead 2", "POST", "/facebook/inbox/test", {"name": "Audit FB Two", "mobile": "01711110098"})
    second = client.get(f"{API}/facebook/inbox", headers=headers).json()["items"]
    pending = next(item for item in second if not item.get("converted_lead_id"))
    call("fb delete", "DELETE", f"/facebook/inbox/{pending['id']}")

    assert not problems, "\n".join(problems)
    assert len(calls) >= 40

    # The audit rows must be about records that really exist.
    lead_ids = set(db.scalars(select(CrmLead.id)).all())
    leads_logged = db.scalars(
        select(AuditLog).where(AuditLog.entity_type == "crm_lead", AuditLog.entity_id.is_not(None))
    ).all()
    assert leads_logged and all(row.entity_id in lead_ids for row in leads_logged)


def test_a_denied_mutation_writes_no_audit_row(client, db):
    headers = auth_headers(login(client))
    lead = _create_lead(client, headers, name="Guarded Lead", mobile="01722220001")
    _create_sales_user(db, "guard.b@example.com", "Guard B", slug="guard_b")
    other = _user_token(client, "guard.b@example.com")
    before = _audit_count(db)
    response = client.post(f"{API}/leads/{lead['id']}/notes", headers=other, json={"note": "Not allowed"})
    assert response.status_code in (403, 404)
    assert _audit_count(db) == before
