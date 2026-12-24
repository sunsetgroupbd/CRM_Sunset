"""Part C: visits, deal negotiation, junk, customers and mark as sold."""

from datetime import timedelta

from sqlalchemy import select

from app.core.clock import local_now
from app.models import (
    CrmCustomer,
    CrmDealNegotiation,
    CrmLead,
    CrmLeadActivity,
    CrmLeadStageHistory,
    CrmVisit,
)
from tests.test_crm import (
    _create_lead,
    _create_sales_user,
    _create_seeded_role_user,
    _lookup_options,
    _user_token,
    auth_headers,
    login,
)

API = "/api/v1/crm"


def _admin(client):
    return auth_headers(login(client))


def _now(db):
    return local_now(db)


def _status(lookups, name):
    return next(item for item in lookups["communication-statuses"] if item["name"] == name)


def _sales(db, client, email, name):
    user = _create_sales_user(db, email, name, slug=email.split("@")[0].replace(".", "_"))
    return user, _user_token(client, email)


def _assign(client, headers, lead_ids, user_id):
    response = client.post(
        f"{API}/leads/bulk/assign", headers=headers, json={"lead_ids": lead_ids, "user_id": user_id, "role": "sr"}
    )
    assert response.status_code == 200, response.text


def _schedule(client, headers, lead_id, when, **extra):
    response = client.post(
        f"{API}/visits",
        headers=headers,
        json={
            "lead_id": lead_id,
            "visit_date": when.date().isoformat(),
            "visit_time": when.strftime("%H:%M"),
            **extra,
        },
    )
    return response


def _one_layer_workflow(client, headers, approver_user_id):
    workflows = client.get("/api/v1/approvals/workflows?search=deal_negotiation", headers=headers).json()["items"]
    workflow = next(item for item in workflows if item["document_type"] == "deal_negotiation")
    response = client.put(
        f"/api/v1/approvals/workflows/{workflow['id']}",
        headers=headers,
        json={
            "name": workflow["name"],
            "document_type": "deal_negotiation",
            "is_active": True,
            "steps": [{"layer": 1, "name": "Sales head", "approver_user_id": approver_user_id}],
        },
    )
    assert response.status_code == 200, response.text


# --------------------------------------------------------------------------- #
# Visits
# --------------------------------------------------------------------------- #
def test_visit_schedule_validation(client, db):
    headers = _admin(client)
    lookups = _lookup_options(client, headers)
    lead = _create_lead(client, headers, name="Visit Validation", mobile="01611111111")
    when = _now(db) + timedelta(days=1)

    bad_time = client.post(
        f"{API}/visits", headers=headers,
        json={"lead_id": lead["id"], "visit_date": when.date().isoformat(), "visit_time": "25:99"},
    )
    assert bad_time.status_code == 422
    bad_place = _schedule(client, headers, lead["id"], when, visit_place_id="nope")
    assert bad_place.status_code == 422
    bad_user = _schedule(client, headers, lead["id"], when, assigned_user_id="nope")
    assert bad_user.status_code == 422
    past = _schedule(client, headers, lead["id"], _now(db) - timedelta(days=2))
    assert past.status_code == 422

    ok = _schedule(
        client, headers, lead["id"], when,
        visit_place_id=lookups["visit-places"][0]["id"], note="Show the sample flat",
    )
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert body["status"] == "Scheduled" and body["is_missed"] is False
    assert body["visit_time"] == when.strftime("%H:%M")
    lead_after = client.get(f"{API}/leads/{lead['id']}", headers=headers).json()
    assert lead_after["next_activity_type"] == "visit"
    assert lead_after["visits"][0]["id"] == body["id"]

    audits = client.get("/api/v1/audit-logs?entity_type=crm_visit", headers=headers).json()
    assert any(item["entity_id"] == body["id"] for item in audits["items"])


def test_visit_complete_writes_activity_stage_and_next_activity(client, db):
    headers = _admin(client)
    lookups = _lookup_options(client, headers)
    lead = _create_lead(client, headers, name="Completion Lead", mobile="01622222222")
    visit = _schedule(client, headers, lead["id"], _now(db) + timedelta(days=1)).json()
    next_at = (_now(db) + timedelta(days=5)).isoformat(timespec="seconds")

    done = client.post(
        f"{API}/visits/{visit['id']}/complete", headers=headers,
        json={
            "outcome": "Client liked the project and wants a price quote",
            "communication_status_id": _status(lookups, "Interested")["id"],
            "next_activity_type": "follow_up",
            "next_activity_at": next_at,
        },
    )
    assert done.status_code == 200, done.text
    assert done.json()["visit"]["status"] == "Visited"
    assert done.json()["stage_changed_to"] == "Interested"

    activity = db.scalar(select(CrmLeadActivity).where(CrmLeadActivity.lead_id == lead["id"]))
    assert activity.activity_type == "visit" and activity.visit_id == visit["id"]
    assert "price quote" in activity.comment
    lead_after = client.get(f"{API}/leads/{lead['id']}", headers=headers).json()
    assert lead_after["next_activity_type"] == "follow_up"
    assert lead_after["last_activity_at"] is not None
    assert lead_after["stage_name"] == "Interested"
    assert any(row["reason"] == "automation" for row in lead_after["stage_journey"])

    again = client.post(
        f"{API}/visits/{visit['id']}/complete", headers=headers,
        json={"outcome": "Second try", "next_activity_type": "stop"},
    )
    assert again.status_code == 409
    missing_date = client.post(
        f"{API}/visits/{visit['id']}/complete", headers=headers,
        json={"outcome": "No date given", "next_activity_type": "task"},
    )
    assert missing_date.status_code == 422


def test_visit_complete_next_visit_keeps_place_and_assignee(client, db):
    headers = _admin(client)
    lookups = _lookup_options(client, headers)
    sales, _token = _sales(db, client, "next.visit@example.com", "Next Visit SE")
    lead = _create_lead(client, headers, name="Next Visit Lead", mobile="01644444444")
    visit = _schedule(client, headers, lead["id"], _now(db) + timedelta(days=1)).json()
    place = lookups["visit-places"][0]
    next_at = (_now(db) + timedelta(days=4)).replace(microsecond=0).isoformat()

    done = client.post(
        f"{API}/visits/{visit['id']}/complete", headers=headers,
        json={
            "outcome": "Client wants a second showing with family",
            "communication_status_id": _status(lookups, "Interested")["id"],
            "next_activity_type": "visit",
            "next_activity_at": next_at,
            "next_assignee_id": sales.id,
            "visit_place_id": place["id"],
            "next_note": "Bring floor plan",
        },
    )
    assert done.status_code == 200, done.text
    detail = client.get(f"{API}/leads/{lead['id']}", headers=headers).json()
    created = next(item for item in detail["visits"] if item["id"] != visit["id"])
    assert created["status"] == "Scheduled"
    assert created["visit_place_id"] == place["id"]
    assert created["visit_place_name"] == place["name"]
    assert created["assigned_user_id"] == sales.id
    assert created["assigned_user_name"] == sales.name
    assert created["note"] == "Bring floor plan"


def test_visit_cancel_clears_lead_next_activity(client, db):
    headers = _admin(client)
    lead = _create_lead(client, headers, name="Cancel Lead", mobile="01633333333")
    visit = _schedule(client, headers, lead["id"], _now(db) + timedelta(days=1)).json()
    assert client.get(f"{API}/leads/{lead['id']}", headers=headers).json()["next_activity_type"] == "visit"

    no_reason = client.post(f"{API}/visits/{visit['id']}/cancel", headers=headers, json={"reason": ""})
    assert no_reason.status_code == 422
    cancelled = client.post(f"{API}/visits/{visit['id']}/cancel", headers=headers, json={"reason": "Client travelling"})
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["visit"]["status"] == "Cancelled"
    assert cancelled.json()["visit"]["cancel_reason"] == "Client travelling"
    lead_after = client.get(f"{API}/leads/{lead['id']}", headers=headers).json()
    assert lead_after["next_activity_at"] is None and lead_after["next_activity_type"] is None
    assert client.post(f"{API}/visits/{visit['id']}/cancel", headers=headers, json={"reason": "again"}).status_code == 409


def test_missed_visits_summary_calendar_and_junk_exclusion(client, db):
    headers = _admin(client)
    sales, _token = _sales(db, client, "visit.exec@example.com", "Visit Exec")
    leads = [_create_lead(client, headers, name=f"Visit Lead {i}", mobile=f"0165555000{i}") for i in range(5)]
    visits = [
        _schedule(client, headers, lead["id"], _now(db) + timedelta(days=1), assigned_user_id=sales.id).json()
        for lead in leads
    ]
    # visit 0: becomes past (derived missed); 1: completed; 2: cancelled; 3: explicit missed; 4: stays upcoming
    row = db.get(CrmVisit, visits[0]["id"])
    row.visit_date = (_now(db) - timedelta(days=3)).date()
    db.commit()
    assert client.post(
        f"{API}/visits/{visits[1]['id']}/complete", headers=headers,
        json={"outcome": "Visited the site", "next_activity_type": "stop"},
    ).status_code == 200
    assert client.post(f"{API}/visits/{visits[2]['id']}/cancel", headers=headers, json={"reason": "No show"}).status_code == 200
    assert client.post(f"{API}/visits/{visits[3]['id']}/missed", headers=headers).status_code == 200

    missed = client.get(f"{API}/visits?bucket=missed", headers=headers).json()
    assert {item["id"] for item in missed["items"]} == {visits[0]["id"], visits[3]["id"]}
    assert all(item["is_missed"] for item in missed["items"])
    assert client.get(f"{API}/visits?bucket=upcoming", headers=headers).json()["total"] == 1
    assert client.get(f"{API}/visits?bucket=completed", headers=headers).json()["total"] == 1
    assert client.get(f"{API}/visits?bucket=cancelled", headers=headers).json()["total"] == 1
    assert client.get(f"{API}/visits?status=Missed", headers=headers).json()["total"] == 2

    summary = client.get(f"{API}/visits/summary", headers=headers).json()
    mine = next(item for item in summary if item["user_id"] == sales.id)
    assert (mine["scheduled"], mine["visited"], mine["cancelled"], mine["missed"], mine["total"]) == (1, 1, 1, 2, 5)

    month = visits[4]["visit_date"][:7]
    calendar = client.get(f"{API}/visits/calendar?month={month}", headers=headers).json()
    day = next(item for item in calendar if item["date"] == visits[4]["visit_date"])
    assert day["scheduled"] >= 1
    assert client.get(f"{API}/visits/calendar?month=2026-13", headers=headers).status_code == 422

    # Junk leads drop out of visit lists and counts.
    assert client.post(f"{API}/leads/{leads[4]['id']}/junk", headers=headers, json={"reason": "Wrong number"}).status_code == 200
    assert client.get(f"{API}/visits?bucket=upcoming", headers=headers).json()["total"] == 0
    assert client.get(f"{API}/visits?bucket=upcoming&include_junk=true", headers=headers).json()["total"] == 1
    # Deleted leads drop out as well.
    assert client.delete(f"{API}/leads/{leads[0]['id']}", headers=headers).status_code in (200, 204)
    assert client.get(f"{API}/visits?bucket=missed", headers=headers).json()["total"] == 1


def test_visit_scope_sales_executive_cannot_see_others(client, db):
    admin = _admin(client)
    se1, token1 = _sales(db, client, "se.one@example.com", "SE One")
    se2, token2 = _sales(db, client, "se.two@example.com", "SE Two")
    lead1 = _create_lead(client, admin, name="One Lead", mobile="01677000001")
    lead2 = _create_lead(client, admin, name="Two Lead", mobile="01677000002")
    _assign(client, admin, [lead1["id"]], se1.id)
    _assign(client, admin, [lead2["id"]], se2.id)
    visit2 = _schedule(client, admin, lead2["id"], _now(db) + timedelta(days=1)).json()
    _schedule(client, admin, lead1["id"], _now(db) + timedelta(days=1))

    listing = client.get(f"{API}/visits", headers=token1).json()
    assert listing["total"] == 1 and listing["items"][0]["lead_id"] == lead1["id"]
    summary = client.get(f"{API}/visits/summary", headers=token1).json()
    assert sum(item["total"] for item in summary) == 1
    # Guessing another executive's visit id gives not-found, never data.
    assert client.post(f"{API}/visits/{visit2['id']}/cancel", headers=token1, json={"reason": "sneaky"}).status_code == 404
    assert client.post(
        f"{API}/visits/{visit2['id']}/complete", headers=token1, json={"outcome": "sneaky", "next_activity_type": "stop"}
    ).status_code == 404
    assert _schedule(client, token1, lead2["id"], _now(db) + timedelta(days=1)).status_code == 404
    assert client.get(f"{API}/visits?lead_id={lead2['id']}", headers=token1).json()["total"] == 0


# --------------------------------------------------------------------------- #
# Deal negotiation
# --------------------------------------------------------------------------- #
def test_negotiation_rounds_validation_and_auto_approval(client, db):
    headers = _admin(client)
    lookups = _lookup_options(client, headers)
    lead = _create_lead(client, headers, name="Round Lead", mobile="01688000001")
    project = lookups["projects"][0]["id"]
    for expected in (1, 2, 3):
        response = client.post(
            f"{API}/leads/{lead['id']}/negotiations", headers=headers,
            json={"project_id": project, "client_offer": 4000000 + expected, "listed_price": 5000000},
        )
        assert response.status_code == 201, response.text
        row = response.json()["negotiation"]
        assert row["round_number"] == expected
        # The seeded workflow has no steps, so the request is approved straight away.
        assert row["status"] == "approved"
    assert client.post(
        f"{API}/leads/{lead['id']}/negotiations", headers=headers, json={"project_id": "missing", "client_offer": 1}
    ).status_code == 422
    assert client.post(f"{API}/leads/{lead['id']}/negotiations", headers=headers, json={}).status_code == 422

    page = client.get(f"{API}/negotiations?page_size=2&page=2&lead_id={lead['id']}", headers=headers).json()
    assert page["total"] == 3 and len(page["items"]) == 1
    assert client.get(f"{API}/negotiations?status=pending", headers=headers).json()["total"] == 0


def test_negotiation_approval_sync_on_approve_and_reject(client, db):
    admin = _admin(client)
    lookups = _lookup_options(client, admin)
    approver = _create_sales_user(
        db, "deal.approver@example.com", "Deal Approver", slug="deal_approver",
        permissions={"crm": (False, True, True, False), "approvals": (True, True, True, True)},
    )
    approver_token = _user_token(client, approver.email)
    _one_layer_workflow(client, admin, approver.id)
    lead = _create_lead(client, admin, name="Approval Lead", mobile="01688000002")

    def submit(price):
        response = client.post(
            f"{API}/leads/{lead['id']}/negotiations", headers=admin,
            json={"project_id": lookups["projects"][0]["id"], "client_offer": 100, "final_price": price, "note": "Round"},
        )
        assert response.status_code == 201, response.text
        return response.json()["negotiation"]

    first, second = submit(4500000), submit(4600000)
    assert first["status"] == "pending" and first["decided_at"] is None
    assert first["approval_layer"] == 1

    # Pending rounds can still be edited; the edit is audited.
    edited = client.put(
        f"{API}/negotiations/{first['id']}", headers=admin,
        json={"project_id": lookups["projects"][0]["id"], "client_offer": 120, "final_price": 4500000},
    )
    assert edited.status_code == 200 and edited.json()["negotiation"]["client_offer"] == 120

    approved = client.post(
        f"/api/v1/approvals/requests/{first['approval_request_id']}/action", headers=approver_token,
        json={"action": "approve", "comment": "Fine"},
    )
    assert approved.status_code == 200, approved.text
    rejected = client.post(
        f"/api/v1/approvals/requests/{second['approval_request_id']}/action", headers=approver_token,
        json={"action": "reject", "comment": "Too low"},
    )
    assert rejected.status_code == 200, rejected.text

    db.expire_all()
    row1, row2 = db.get(CrmDealNegotiation, first["id"]), db.get(CrmDealNegotiation, second["id"])
    assert row1.status == "approved" and row1.decided_at is not None
    assert row2.status == "rejected" and row2.decided_at is not None
    assert client.get(f"{API}/negotiations?status=approved", headers=admin).json()["total"] == 1
    assert client.get(f"{API}/negotiations?status=rejected", headers=admin).json()["total"] == 1
    # Decided rounds are locked.
    assert client.put(
        f"{API}/negotiations/{first['id']}", headers=admin, json={"client_offer": 1}
    ).status_code == 409
    notes = client.get(f"{API}/leads/{lead['id']}", headers=admin).json()["notes"]
    assert any("round 1 approved" in item["note"].lower() for item in notes)


def test_negotiation_scope(client, db):
    admin = _admin(client)
    se1, token1 = _sales(db, client, "neg.one@example.com", "Neg One")
    se2, token2 = _sales(db, client, "neg.two@example.com", "Neg Two")
    lead1 = _create_lead(client, admin, name="Neg One Lead", mobile="01699000001")
    lead2 = _create_lead(client, admin, name="Neg Two Lead", mobile="01699000002")
    _assign(client, admin, [lead1["id"]], se1.id)
    _assign(client, admin, [lead2["id"]], se2.id)
    for lead in (lead1, lead2):
        assert client.post(f"{API}/leads/{lead['id']}/negotiations", headers=admin, json={"client_offer": 10}).status_code == 201
    other = client.get(f"{API}/negotiations?lead_id={lead2['id']}", headers=admin).json()["items"][0]

    listing = client.get(f"{API}/negotiations", headers=token1).json()
    assert listing["total"] == 1 and listing["items"][0]["lead_id"] == lead1["id"]
    assert client.get(f"{API}/negotiations/{other['id']}", headers=token1).status_code == 404
    assert client.get(f"{API}/leads/{lead2['id']}/negotiations", headers=token1).status_code == 404
    assert client.post(f"{API}/leads/{lead2['id']}/negotiations", headers=token1, json={"client_offer": 5}).status_code == 404
    assert client.put(f"{API}/negotiations/{other['id']}", headers=token1, json={"client_offer": 5}).status_code == 404


# --------------------------------------------------------------------------- #
# Junk and restore
# --------------------------------------------------------------------------- #
def test_junk_restore_journey_and_no_undelete(client, db):
    headers = _admin(client)
    lead = _create_lead(client, headers, name="Junk Lead", mobile="01711000001")
    other = _create_lead(client, headers, name="Bulk Junk Lead", mobile="01711000002")
    deleted = _create_lead(client, headers, name="Deleted Junk", mobile="01711000003")

    assert client.post(f"{API}/leads/{lead['id']}/junk", headers=headers, json={"reason": "x"}).status_code == 422
    assert client.post(f"{API}/leads/{lead['id']}/junk", headers=headers, json={"reason": "Wrong number"}).status_code == 200
    assert client.post(f"{API}/leads/{lead['id']}/junk", headers=headers, json={"reason": "Wrong number"}).status_code == 409
    bulk = client.post(f"{API}/leads/bulk/junk", headers=headers, json={"lead_ids": [other["id"]], "reason": "Spam"})
    assert bulk.json()["updated"] == 1

    names = {item["name"] for item in client.get(f"{API}/leads?page_size=100", headers=headers).json()["items"]}
    assert "Junk Lead" not in names and "Bulk Junk Lead" not in names
    junk = client.get(f"{API}/leads?status=junk", headers=headers).json()["items"]
    assert {item["name"] for item in junk} == {"Junk Lead", "Bulk Junk Lead"}
    row = next(item for item in junk if item["name"] == "Junk Lead")
    assert row["junk_reason"] == "Wrong number" and row["junked_at"] and row["junked_by_name"]
    journey = db.scalars(select(CrmLeadStageHistory).where(CrmLeadStageHistory.lead_id.in_([lead["id"], other["id"]]))).all()
    junk_rows = [item for item in journey if item.reason == "junk"]
    assert len(junk_rows) == 2
    assert {item.note for item in junk_rows} == {"Wrong number", "Spam"}

    restored = client.post(f"{API}/leads/{lead['id']}/restore", headers=headers)
    assert restored.status_code == 200, restored.text
    detail = client.get(f"{API}/leads/{lead['id']}", headers=headers).json()
    assert detail["status"] == "active" and detail["junk_reason"] is None and detail["junked_at"] is None
    assert [item["reason"] for item in detail["stage_journey"]][:2] == ["restore", "junk"]  # newest first
    assert client.post(f"{API}/leads/{lead['id']}/restore", headers=headers).status_code == 409

    # A lead that is both junk and deleted cannot be brought back through restore.
    client.post(f"{API}/leads/{deleted['id']}/junk", headers=headers, json={"reason": "Spam"})
    assert client.delete(f"{API}/leads/{deleted['id']}", headers=headers).status_code in (200, 204)
    assert client.post(f"{API}/leads/{deleted['id']}/restore", headers=headers).status_code == 404
    db.expire_all()
    assert db.get(CrmLead, deleted["id"]).is_deleted is True
    # Undelete is its own action and needs the delete permission.
    se, token = _sales(db, client, "restore.se@example.com", "Restore SE")
    assert client.post(f"{API}/leads/{deleted['id']}/undelete", headers=token).status_code in (403, 404)
    assert client.post(f"{API}/leads/{deleted['id']}/undelete", headers=headers).status_code == 200


# --------------------------------------------------------------------------- #
# Convert, customers
# --------------------------------------------------------------------------- #
def test_convert_customer_code_journey_duplicate_and_detail(client, db):
    headers = _admin(client)
    first = _create_lead(client, headers, name="Convert One", mobile="01722000001")
    second = _create_lead(client, headers, name="Convert Two", mobile="01722000001", allow_duplicate=True)
    junk = _create_lead(client, headers, name="Convert Junk", mobile="01722000009")
    client.post(f"{API}/leads/{junk['id']}/junk", headers=headers, json={"reason": "Spam"})
    assert client.post(f"{API}/leads/{junk['id']}/convert", headers=headers, json={}).status_code == 409

    done = client.post(f"{API}/leads/{first['id']}/convert", headers=headers, json={})
    assert done.status_code == 200, done.text
    customer_id = done.json()["customer_id"]
    customer = db.get(CrmCustomer, customer_id)
    assert customer.customer_code.startswith("CUS")
    lead_row = db.get(CrmLead, first["id"])
    assert lead_row.status == "converted"
    reasons = [item.reason for item in db.scalars(select(CrmLeadStageHistory).where(CrmLeadStageHistory.lead_id == first["id"])).all()]
    assert "conversion" in reasons

    blocked = client.post(f"{API}/leads/{second['id']}/convert", headers=headers, json={})
    assert blocked.status_code == 409 and "already exists" in blocked.json()["detail"]
    forced = client.post(f"{API}/leads/{second['id']}/convert", headers=headers, json={"allow_duplicate": True})
    assert forced.status_code == 200
    assert db.scalar(select(CrmCustomer).where(CrmCustomer.id == forced.json()["customer_id"])).customer_code != customer.customer_code

    detail = client.get(f"{API}/customers/{customer_id}", headers=headers).json()
    assert detail["customer_code"] == customer.customer_code
    assert detail["source_lead"]["lead_code"] == first["lead_code"]
    assert detail["same_mobile_count"] == 1
    assert any(item["reason"] == "conversion" for item in detail["stage_journey"])
    assert client.get(f"{API}/customers?search={customer.customer_code}", headers=headers).json()["total"] == 1
    assert client.get(f"{API}/leads/{first['id']}", headers=headers).json()["customer_id"] == customer_id


def test_convert_closes_open_visits_and_negotiations(client, db):
    headers = _admin(client)
    lookups = _lookup_options(client, headers)
    lead = _create_lead(client, headers, name="Convert Visit", mobile="01722000011")
    place = lookups["visit-places"][0]["id"]
    visit = _schedule(
        client, headers, lead["id"], _now(db) + timedelta(days=1),
        visit_place_id=place, note="Site visit",
    ).json()
    assert visit["status"] == "Scheduled"

    done = client.post(f"{API}/leads/{lead['id']}/convert", headers=headers, json={})
    assert done.status_code == 200, done.text
    detail = client.get(f"{API}/leads/{lead['id']}", headers=headers).json()
    assert detail["status"] == "converted"
    assert detail["next_activity_at"] is None and detail["next_activity_type"] is None
    assert detail["next_activity_note"] is None and detail["next_assignee_id"] is None
    closed = next(item for item in detail["visits"] if item["id"] == visit["id"])
    assert closed["status"] == "Cancelled"
    assert closed["cancel_reason"] == "Lead converted to customer"

    assert client.get(f"{API}/visits?bucket=upcoming", headers=headers).json()["total"] == 0
    cancelled = client.get(f"{API}/visits?bucket=cancelled", headers=headers).json()
    assert any(item["id"] == visit["id"] for item in cancelled["items"])

    blocked = client.post(
        f"{API}/leads/{lead['id']}/negotiations", headers=headers, json={"client_offer": 4000000}
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == "lead_converted"


def test_customer_scope(client, db):
    admin = _admin(client)
    se1, token1 = _sales(db, client, "cus.one@example.com", "Cus One")
    se2, token2 = _sales(db, client, "cus.two@example.com", "Cus Two")
    lead1 = _create_lead(client, admin, name="Cus Lead One", mobile="01733000001")
    lead2 = _create_lead(client, admin, name="Cus Lead Two", mobile="01733000002")
    _assign(client, admin, [lead1["id"]], se1.id)
    _assign(client, admin, [lead2["id"]], se2.id)
    customers = [
        client.post(f"{API}/leads/{lead['id']}/convert", headers=admin, json={}).json()["customer_id"]
        for lead in (lead1, lead2)
    ]
    listing = client.get(f"{API}/customers", headers=token1).json()
    assert listing["total"] == 1 and listing["items"][0]["id"] == customers[0]
    assert client.get(f"{API}/customers/{customers[0]}", headers=token1).status_code == 200
    assert client.get(f"{API}/customers/{customers[1]}", headers=token1).status_code == 404


# --------------------------------------------------------------------------- #
# Mark as sold
# --------------------------------------------------------------------------- #
def test_mark_sold_permission_fields_and_journey(client, db):
    admin = _admin(client)
    se, se_token = _sales(db, client, "sold.se@example.com", "Sold SE")
    tl = _create_seeded_role_user(db, "sold.tl@example.com", "Sold TL", "team_leader")
    tl_token = _user_token(client, tl.email)
    lead = _create_lead(client, admin, name="Sold Lead", mobile="01744000001")
    _assign(client, admin, [lead["id"]], se.id)
    # Make the team leader see the lead through a team.
    team = client.post(
        f"{API}/teams", headers=admin,
        json={"name": "Sold Team", "leader_user_id": tl.id, "member_ids": [se.id], "is_active": True},
    )
    assert team.status_code == 201, team.text

    forbidden = client.post(f"{API}/leads/{lead['id']}/sold", headers=se_token, json={"sold_amount": 5000000})
    assert forbidden.status_code == 403
    assert client.post(f"{API}/leads/{lead['id']}/sold", headers=tl_token, json={}).status_code == 422
    assert client.post(f"{API}/leads/{lead['id']}/sold", headers=tl_token, json={"sold_amount": 0}).status_code == 422
    future = (_now(db) + timedelta(days=3)).date().isoformat()
    assert client.post(
        f"{API}/leads/{lead['id']}/sold", headers=tl_token, json={"sold_amount": 5, "sold_date": future}
    ).status_code == 422

    sold_date = (_now(db) - timedelta(days=2)).date().isoformat()
    ok = client.post(
        f"{API}/leads/{lead['id']}/sold", headers=tl_token,
        json={"sold_amount": 5200000, "sold_date": sold_date, "note": "Cash deal"},
    )
    assert ok.status_code == 200, ok.text
    detail = client.get(f"{API}/leads/{lead['id']}", headers=admin).json()
    assert detail["sold_date"] == sold_date and detail["sold_amount"] == 5200000
    assert detail["sold_by_name"] == "Sold TL" and detail["stage_name"] == "Sold"
    assert detail["stage_journey"][0]["reason"] == "manual" and detail["stage_journey"][0]["to_stage_name"] == "Sold"
    assert client.post(f"{API}/leads/{lead['id']}/sold", headers=admin, json={"sold_amount": 1}).status_code == 409

    # Default date is today (company time) and the admin group has the permission.
    other = _create_lead(client, admin, name="Sold Default Date", mobile="01744000002")
    assert client.post(f"{API}/leads/{other['id']}/sold", headers=admin, json={"sold_amount": 1000}).status_code == 200
    assert client.get(f"{API}/leads/{other['id']}", headers=admin).json()["sold_date"] == _now(db).date().isoformat()
    logs = client.get("/api/v1/audit-logs?entity_type=crm_lead", headers=admin).json()["items"]
    assert any(item["action"] == "sold" for item in logs)
