"""Part B: leads, filters, bulk actions, follow-up workspace and queue."""

from datetime import date, datetime, timedelta

from sqlalchemy import select

from app.core.clock import local_now
from app.models import CrmLead, CrmLeadAssignment, CrmLeadStageHistory, CrmVisit
from tests.test_crm import (
    _create_lead,
    _create_sales_user,
    _lookup_options,
    _user_token,
    auth_headers,
    login,
)

API = "/api/v1/crm"


def _admin(client):
    return auth_headers(login(client))


def _status(lookups, name):
    return next(item for item in lookups["communication-statuses"] if item["name"] == name)


def _future(hours=24):
    return (local_now_naive() + timedelta(hours=hours)).isoformat(timespec="seconds")


def local_now_naive():
    from app.core.database import SessionLocal

    with SessionLocal() as session:
        return local_now(session)


def _sales(db, client, email, name):
    user = _create_sales_user(db, email, name, slug=email.split("@")[0].replace(".", "_"))
    return user, _user_token(client, email)


def _assign(client, headers, lead_ids, user_id, role="sr"):
    response = client.post(
        f"{API}/leads/bulk/assign", headers=headers, json={"lead_ids": lead_ids, "user_id": user_id, "role": role}
    )
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------------------------------- #
# Duplicate mobile
# --------------------------------------------------------------------------- #
def test_duplicate_mobile_warning_on_create_and_edit(client, db):
    headers = _admin(client)
    first = _create_lead(client, headers, name="First Owner", mobile="01712345678")
    assert "duplicate_warning" not in first

    second = client.post(
        f"{API}/leads", headers=headers,
        json={"name": "Second Owner", "mobile": "01712345678"},
    )
    assert second.status_code == 201
    body = second.json()
    assert "already use this mobile" in body["duplicate_warning"]
    assert body["duplicates"]["count"] == 1
    assert body["duplicates"]["visible_matches"][0]["lead_code"] == first["lead_code"]

    other = _create_lead(client, headers, name="Third Lead", mobile="01812345678")
    edited = client.put(
        f"{API}/leads/{other['id']}", headers=headers, json={"name": "Third Lead", "mobile": "01712345678"}
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["duplicate_warning"]
    unchanged = client.put(
        f"{API}/leads/{other['id']}", headers=headers, json={"name": "Third Lead Renamed", "mobile": "01712345678"}
    )
    assert "duplicate_warning" not in unchanged.json()


def test_check_mobile_normalises_and_does_not_leak(client, db):
    headers = _admin(client)
    owner, owner_headers = _sales(db, client, "owner.a@example.com", "Owner A")
    _, stranger_headers = _sales(db, client, "owner.b@example.com", "Owner B")
    lead = _create_lead(client, headers, name="Secret Name", mobile="01712345678")
    _assign(client, headers, [lead["id"]], owner.id)

    own = client.get(f"{API}/leads/check-mobile", params={"mobile": "+8801712345678"}, headers=owner_headers)
    assert own.status_code == 200, own.text
    assert own.json()["duplicate"] is True
    assert own.json()["visible_matches"][0]["name"] == "Secret Name"
    assert own.json()["hidden_count"] == 0

    stranger = client.get(f"{API}/leads/check-mobile", params={"mobile": "017-1234 5678"}, headers=stranger_headers)
    assert stranger.status_code == 200
    data = stranger.json()
    assert data["duplicate"] is True and data["count"] == 1
    assert data["visible_matches"] == []
    assert data["hidden_count"] == 1
    assert "Secret Name" not in stranger.text and lead["lead_code"] not in stranger.text

    assert client.get(f"{API}/leads/check-mobile", params={"mobile": "123"}, headers=headers).status_code == 422
    excluded = client.get(
        f"{API}/leads/check-mobile", params={"mobile": "01712345678", "exclude_id": lead["id"]}, headers=headers
    )
    assert excluded.json()["duplicate"] is False


# --------------------------------------------------------------------------- #
# Bulk assign / transfer / shuffle
# --------------------------------------------------------------------------- #
def test_bulk_assign_and_transfer_exact_counts_and_history(client, db):
    headers = _admin(client)
    a, a_headers = _sales(db, client, "bulk.a@example.com", "Bulk A")
    b, _ = _sales(db, client, "bulk.b@example.com", "Bulk B")
    cr, _ = _sales(db, client, "bulk.cr@example.com", "Bulk CR")
    leads = [_create_lead(client, headers, name=f"Bulk Lead {i}", mobile=f"0171000000{i}") for i in range(5)]
    ids = [lead["id"] for lead in leads]

    first = _assign(client, headers, ids[:3], a.id)
    assert (first["updated"], first["skipped"]) == (3, 0)
    again = _assign(client, headers, ids[:3], a.id)
    assert (again["updated"], again["skipped"]) == (0, 3)  # already with A

    # A plain Sales Executive may not move leads to someone else.
    refused = client.post(
        f"{API}/leads/bulk/transfer", headers=a_headers,
        json={"lead_ids": ids, "to_user_id": b.id, "note": "Moving on"},
    )
    assert refused.status_code == 403
    assert refused.json()["code"] == "reassign_not_allowed"

    # As a team leader, A may. A sees only 3 leads; the other 2 ids are outside A's scope and are skipped.
    from app.models import CrmTeam

    db.add(CrmTeam(name="Bulk Team", leader_user_id=a.id))
    db.commit()
    moved = client.post(
        f"{API}/leads/bulk/transfer", headers=a_headers,
        json={"lead_ids": ids, "to_user_id": b.id, "note": "Moving on"},
    )
    assert moved.status_code == 200, moved.text
    assert (moved.json()["updated"], moved.json()["skipped"]) == (3, 2)

    as_cr = _assign(client, headers, ids[:2], cr.id, role="cr")
    assert as_cr["updated"] == 2
    detail = client.get(f"{API}/leads/{ids[0]}", headers=headers).json()
    assert detail["assigned_sr_id"] == b.id and detail["assigned_cr_id"] == cr.id
    kinds = {(row["assignment_type"], row["assignment_role"]) for row in detail["assignments"]}
    assert kinds == {("assign", "sr"), ("transfer", "sr"), ("assign", "cr")}

    history = client.get(f"{API}/transfers?role=cr", headers=headers).json()
    assert history["total"] == 2
    assert {row["assignment_role"] for row in history["items"]} == {"cr"}

    # Team is taken from the SR first, then the CR (and updated_by is the actor, not the target).
    row = db.scalar(select(CrmLead).where(CrmLead.id == ids[0]))
    assert row.updated_by is not None and row.updated_by not in {b.id, cr.id}

    unknown = client.post(
        f"{API}/leads/bulk/transfer", headers=headers, json={"lead_ids": ids, "to_user_id": "nope"}
    )
    assert unknown.status_code == 422
    empty = client.post(f"{API}/leads/bulk/assign", headers=headers, json={"lead_ids": [], "user_id": a.id})
    assert empty.status_code == 422


def test_bulk_by_filters_applies_to_all_matching(client, db):
    headers = _admin(client)
    target, _ = _sales(db, client, "filter.t@example.com", "Filter Target")
    lookups = _lookup_options(client, headers)
    source = lookups["lead-sources"][0]["id"]
    for index in range(4):
        _create_lead(client, headers, name=f"Src Lead {index}", mobile=f"0161000000{index}", lead_source_id=source)
    _create_lead(client, headers, name="Other Lead", mobile="01619999999")
    result = client.post(
        f"{API}/leads/bulk/assign", headers=headers,
        json={"filters": {"source_id": source}, "user_id": target.id},
    )
    assert result.status_code == 200, result.text
    assert result.json()["updated"] == 4
    assert client.get(f"{API}/leads?sr_id={target.id}", headers=headers).json()["total"] == 4


def test_shuffle_preview_matches_real_run_and_is_balanced(client, db):
    headers = _admin(client)
    users = [_sales(db, client, f"shuf.{i}@example.com", f"Shuffle {i}")[0] for i in range(3)]
    ids = [_create_lead(client, headers, name=f"Shuffle Lead {i}", mobile=f"0151000{i:04d}")["id"] for i in range(10)]
    user_ids = [u.id for u in users]

    preview = client.post(
        f"{API}/leads/bulk/shuffle", headers=headers,
        json={"lead_ids": ids, "user_ids": user_ids, "dry_run": True},
    )
    assert preview.status_code == 200, preview.text
    plan = preview.json()
    assert plan["total"] == 10 and plan["dry_run"] is True
    counts = sorted(item["count"] for item in plan["preview"])
    assert counts == [3, 3, 4]  # balanced: differs by at most 1
    # Preview changes nothing.
    assert client.get(f"{API}/leads?sr_id={user_ids[0]}", headers=headers).json()["total"] == 0

    again = client.post(
        f"{API}/leads/bulk/shuffle", headers=headers,
        json={"lead_ids": ids, "user_ids": user_ids, "dry_run": True, "seed": plan["seed"]},
    ).json()
    assert again["preview"] == plan["preview"]

    run = client.post(
        f"{API}/leads/bulk/shuffle", headers=headers,
        json={"lead_ids": ids, "user_ids": user_ids, "seed": plan["seed"], "note": "Evening reshuffle"},
    )
    assert run.status_code == 200, run.text
    result = run.json()
    assert result["updated"] == 10
    assert result["preview"] == plan["preview"]
    for item in plan["preview"]:
        actual = client.get(f"{API}/leads?sr_id={item['user_id']}", headers=headers).json()["total"]
        assert actual == item["count"]
    history = client.get(f"{API}/transfers?type=shuffle", headers=headers).json()
    assert history["total"] == 10
    assert history["items"][0]["note"] == "Evening reshuffle"


# --------------------------------------------------------------------------- #
# Follow-up workspace
# --------------------------------------------------------------------------- #
def test_follow_up_auto_stage_journey_and_message(client, db):
    headers = _admin(client)
    lookups = _lookup_options(client, headers)
    lead = _create_lead(client, headers, name="Token Lead", mobile="01712340001")
    response = client.post(
        f"{API}/leads/{lead['id']}/follow-ups", headers=headers,
        json={
            "communication_status_id": _status(lookups, "Token Money")["id"],
            "comment": "Client will pay the token tomorrow.",
            "property_type": "Ready",
            "next_activity_type": "follow_up",
            "next_activity_at": _future(),
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["message"] == "Follow-up saved. Lead stage changed to Token automatically."
    detail = client.get(f"{API}/leads/{lead['id']}", headers=headers).json()
    assert detail["stage_name"] == "Token"
    automation = [row for row in detail["stage_journey"] if row["reason"] == "automation"]
    assert len(automation) == 1 and automation[0]["to_stage_name"] == "Token"
    assert detail["last_activity_at"] is not None

    unmapped = client.post(
        f"{API}/leads/{lead['id']}/follow-ups", headers=headers,
        json={
            "communication_status_id": _status(lookups, "Busy")["id"],
            "comment": "Line was busy.",
            "next_activity_type": "stop",
        },
    )
    assert unmapped.status_code == 200
    assert unmapped.json()["stage_changed_to"] is None
    assert unmapped.json()["message"] == "Follow-up saved. No further activity is scheduled."
    after = client.get(f"{API}/leads/{lead['id']}", headers=headers).json()
    assert after["stage_name"] == "Token" and after["next_activity_at"] is None


def test_follow_up_validation_call_next_type_and_fulfilled_due(client, db):
    headers = _admin(client)
    lookups = _lookup_options(client, headers)
    lead = _create_lead(client, headers, name="Call Lead", mobile="01712340002")
    status_id = _status(lookups, "Call Received")["id"]
    base = {"communication_status_id": status_id, "comment": "Spoke to client."}

    missing_date = client.post(f"{API}/leads/{lead['id']}/follow-ups", headers=headers, json=base)
    assert missing_date.status_code == 422
    past = client.post(
        f"{API}/leads/{lead['id']}/follow-ups", headers=headers,
        json={**base, "next_activity_at": (local_now_naive() - timedelta(days=1)).isoformat()},
    )
    assert past.status_code == 422
    no_status = client.post(
        f"{API}/leads/{lead['id']}/follow-ups", headers=headers,
        json={**base, "communication_status_id": "missing", "next_activity_at": _future()},
    )
    assert no_status.status_code == 422

    first_due = _future(2)
    ok = client.post(
        f"{API}/leads/{lead['id']}/follow-ups", headers=headers,
        json={**base, "next_activity_type": "call", "next_activity_at": first_due},
    )
    assert ok.status_code == 200, ok.text
    assert client.get(f"{API}/leads/{lead['id']}", headers=headers).json()["next_activity_type"] == "call"

    second = client.post(
        f"{API}/leads/{lead['id']}/follow-ups", headers=headers,
        json={**base, "next_activity_type": "stop"},
    )
    assert second.status_code == 200
    assert second.json()["activity"]["fulfilled_due_at"] == first_due


def test_follow_up_blocked_on_junk_and_converted_leads(client, db):
    headers = _admin(client)
    lookups = _lookup_options(client, headers)
    payload = {
        "communication_status_id": _status(lookups, "Busy")["id"],
        "comment": "Trying again.",
        "next_activity_at": _future(),
    }
    junk = _create_lead(client, headers, name="Junk Lead", mobile="01712340003")
    assert client.post(f"{API}/leads/{junk['id']}/junk", headers=headers, json={"reason": "Wrong number"}).status_code == 200
    blocked = client.post(f"{API}/leads/{junk['id']}/follow-ups", headers=headers, json=payload)
    assert blocked.status_code == 409
    assert "Restore the lead first" in blocked.json()["detail"]
    client.post(f"{API}/leads/{junk['id']}/restore", headers=headers)
    assert client.post(f"{API}/leads/{junk['id']}/follow-ups", headers=headers, json=payload).status_code == 200

    converted = _create_lead(client, headers, name="Converted Lead", mobile="01712340004")
    assert client.post(f"{API}/leads/{converted['id']}/convert", headers=headers, json={}).status_code == 200
    assert client.post(f"{API}/leads/{converted['id']}/follow-ups", headers=headers, json=payload).status_code == 409


def test_next_visit_creates_a_visit_record(client, db):
    headers = _admin(client)
    lookups = _lookup_options(client, headers)
    lead = _create_lead(client, headers, name="Visit Lead", mobile="01712340005")
    when = local_now_naive() + timedelta(days=2)
    when = when.replace(hour=15, minute=30, second=0, microsecond=0)
    place = lookups["visit-places"][0]["id"]
    response = client.post(
        f"{API}/leads/{lead['id']}/follow-ups", headers=headers,
        json={
            "communication_status_id": _status(lookups, "Visit Scheduled")["id"],
            "comment": "Will visit the site.",
            "next_activity_type": "visit",
            "next_activity_at": when.isoformat(),
            "visit_place_id": place,
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["visit_id"] and data["activity"]["visit_id"] == data["visit_id"]
    assert data["stage_changed_to"] == "Follow Up"
    visit = db.get(CrmVisit, data["visit_id"])
    assert visit.visit_date == when.date() and visit.visit_time == "15:30"
    assert visit.visit_place_id == place and visit.lead_id == lead["id"]


# --------------------------------------------------------------------------- #
# Queue
# --------------------------------------------------------------------------- #
def test_queue_buckets_use_local_time_and_untouched(client, db):
    headers = _admin(client)
    owner, owner_headers = _sales(db, client, "queue.a@example.com", "Queue A")
    now = local_now(db)
    tomorrow_noon = datetime.combine(now.date() + timedelta(days=1), datetime.min.time()).replace(hour=12)
    # Choose a "later today" time that is still today in local time.
    end_of_today = datetime.combine(now.date(), datetime.max.time()).replace(microsecond=0)
    later_today = min(now + timedelta(minutes=1), end_of_today)

    rows = {}
    for key, when in {
        "overdue": now - timedelta(hours=3),
        "today": later_today,
        "upcoming": tomorrow_noon + timedelta(days=2),
    }.items():
        lead = _create_lead(client, headers, name=f"Queue {key}", mobile=f"0141{len(rows):07d}")
        _assign(client, headers, [lead["id"]], owner.id)
        row = db.get(CrmLead, lead["id"])
        row.next_activity_at = when
        row.next_activity_type = "follow_up"
        db.commit()
        rows[key] = lead["id"]

    def queue(bucket, **extra):
        response = client.get(f"{API}/follow-ups/queue", params={"bucket": bucket, **extra}, headers=owner_headers)
        assert response.status_code == 200, response.text
        return response.json()

    assert [i["id"] for i in queue("overdue")["items"]] == [rows["overdue"]]
    assert [i["id"] for i in queue("due_today")["items"]] == [rows["today"]]
    assert [i["id"] for i in queue("upcoming")["items"]] == [rows["upcoming"]]
    counts = queue("overdue")["counts"]
    assert counts["overdue"] == 1 and counts["due_today"] == 1 and counts["upcoming"] == 1
    # All three were assigned and never worked.
    assert counts["untouched"] == 3
    assert all(item["is_untouched"] for item in queue("untouched")["items"])

    lookups = _lookup_options(client, headers)
    done = client.post(
        f"{API}/leads/{rows['overdue']}/follow-ups", headers=owner_headers,
        json={
            "communication_status_id": _status(lookups, "Call Received")["id"],
            "comment": "Called back.",
            "next_activity_type": "follow_up",
            "next_activity_at": _future(48),
        },
    )
    assert done.status_code == 200, done.text
    after = queue("untouched")
    assert after["total"] == 2 and rows["overdue"] not in [i["id"] for i in after["items"]]
    assert queue("overdue")["total"] == 0
    completed = queue("completed")
    assert completed["total"] == 1
    assert completed["items"][0]["lead_id"] == rows["overdue"]
    assert completed["items"][0]["communication_status_name"] == "Call Received"
    assert completed["counts"]["completed"] == 1

    # Other people's scope: a stranger sees none of it.
    _, stranger = _sales(db, client, "queue.b@example.com", "Queue B")
    other = client.get(f"{API}/follow-ups/queue?bucket=upcoming", headers=stranger).json()
    assert other["total"] == 0 and other["counts"]["untouched"] == 0

    # Stage filter narrows every bucket.
    stages = {s["name"]: s["id"] for s in lookups["lead-stages"]}
    filtered = client.get(
        f"{API}/follow-ups/queue", params={"bucket": "upcoming", "stage_id": stages["Sold"]}, headers=owner_headers
    ).json()
    assert filtered["total"] == 0


# --------------------------------------------------------------------------- #
# Transfer history, filters, attachments, scope
# --------------------------------------------------------------------------- #
def test_transfer_history_filters(client, db):
    headers = _admin(client)
    a, _ = _sales(db, client, "hist.a@example.com", "Hist A")
    b, _ = _sales(db, client, "hist.b@example.com", "Hist B")
    lead = _create_lead(client, headers, name="History Lead", mobile="01712340006")
    other = _create_lead(client, headers, name="History Other", mobile="01712340007")
    _assign(client, headers, [lead["id"], other["id"]], a.id)
    client.post(f"{API}/leads/bulk/transfer", headers=headers, json={"lead_ids": [lead["id"]], "to_user_id": b.id})

    today = date.today().isoformat()
    everything = client.get(f"{API}/transfers", headers=headers).json()
    assert everything["total"] == 3
    assert client.get(f"{API}/transfers?type=transfer", headers=headers).json()["total"] == 1
    assert client.get(f"{API}/transfers?type=assign", headers=headers).json()["total"] == 2
    assert client.get(f"{API}/transfers?user_id={b.id}", headers=headers).json()["total"] == 1
    assert client.get(f"{API}/transfers?user_id={a.id}", headers=headers).json()["total"] == 3
    assert client.get(f"{API}/transfers?date_from={today}&date_to={today}", headers=headers).json()["total"] == 3
    tomorrow = (date.today() + timedelta(days=2)).isoformat()
    assert client.get(f"{API}/transfers?date_from={tomorrow}", headers=headers).json()["total"] == 0
    assert client.get(f"{API}/transfers?search=History Other", headers=headers).json()["total"] == 1
    row = client.get(f"{API}/transfers?type=transfer", headers=headers).json()["items"][0]
    assert row["from_user_name"] == "Hist A" and row["to_user_name"] == "Hist B"
    assert row["lead_code"] == lead["lead_code"] and row["assignment_role"] == "sr"


def test_attachments_follow_lead_scope(client, db):
    headers = _admin(client)
    a, a_headers = _sales(db, client, "att.a@example.com", "Att A")
    _, b_headers = _sales(db, client, "att.b@example.com", "Att B")
    lead = _create_lead(client, headers, name="Attach Lead", mobile="01712340008")
    _assign(client, headers, [lead["id"]], a.id)

    uploaded = client.post(
        "/api/v1/attachments", headers=a_headers,
        data={"entity_type": "crm_lead", "entity_id": lead["id"]},
        files={"file": ("brief.txt", b"hello", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    attachment_id = uploaded.json()["id"]

    own = client.get("/api/v1/attachments", params={"entity_type": "crm_lead", "entity_id": lead["id"]}, headers=a_headers)
    assert own.status_code == 200 and own.json()["total"] == 1
    assert client.get(f"/api/v1/attachments/{attachment_id}/download", headers=a_headers).status_code == 200

    # Another sales executive cannot list, download or upload.
    assert client.get(
        "/api/v1/attachments", params={"entity_type": "crm_lead", "entity_id": lead["id"]}, headers=b_headers
    ).status_code == 404
    assert client.get(f"/api/v1/attachments/{attachment_id}/download", headers=b_headers).status_code == 404
    blocked = client.post(
        "/api/v1/attachments", headers=b_headers,
        data={"entity_type": "crm_lead", "entity_id": lead["id"]},
        files={"file": ("x.txt", b"nope", "text/plain")},
    )
    assert blocked.status_code == 404

    # An admin sees files uploaded by anyone on the lead.
    shared = client.get("/api/v1/attachments", params={"entity_type": "crm_lead", "entity_id": lead["id"]}, headers=headers)
    assert shared.json()["total"] == 1


def test_sales_executive_cannot_touch_another_executives_lead(client, db):
    headers = _admin(client)
    a, a_headers = _sales(db, client, "id.a@example.com", "Id A")
    _, b_headers = _sales(db, client, "id.b@example.com", "Id B")
    lookups = _lookup_options(client, headers)
    lead = _create_lead(client, headers, name="Guarded Lead", mobile="01712340009")
    _assign(client, headers, [lead["id"]], a.id)
    lead_url = f"{API}/leads/{lead['id']}"

    assert client.get(lead_url, headers=b_headers).status_code == 404
    assert client.put(lead_url, headers=b_headers, json={"name": "Hacked", "mobile": "01712340009"}).status_code == 404
    assert client.delete(lead_url, headers=b_headers).status_code in (403, 404)
    follow = client.post(
        f"{lead_url}/follow-ups", headers=b_headers,
        json={"communication_status_id": _status(lookups, "Busy")["id"], "comment": "Sneaky", "next_activity_at": _future()},
    )
    assert follow.status_code == 404
    assert client.post(f"{lead_url}/requirements", headers=b_headers, json={"size": "1200 sqft"}).status_code == 404
    assert client.get(f"{lead_url}/requirements", headers=b_headers).status_code == 404
    assert client.get(f"{API}/transfers?lead_id={lead['id']}", headers=b_headers).json()["total"] == 0
    bulk = client.post(
        f"{API}/leads/bulk/junk", headers=b_headers, json={"lead_ids": [lead["id"]], "reason": "Nope"}
    )
    assert bulk.json()["updated"] == 0 and bulk.json()["skipped"] == 1
    assert client.get(lead_url, headers=a_headers).json()["status"] == "active"


# --------------------------------------------------------------------------- #
# Filters, edit, requirements, export
# --------------------------------------------------------------------------- #
def test_every_lead_filter_works(client, db):
    headers = _admin(client)
    lookups = _lookup_options(client, headers)
    sr, _ = _sales(db, client, "flt.sr@example.com", "Flt SR")
    cr, _ = _sales(db, client, "flt.cr@example.com", "Flt CR")
    today = date.today()
    lead = _create_lead(
        client, headers, name="Rich Lead", mobile="01712350001",
        profession_id=lookups["professions"][0]["id"],
        lead_source_id=lookups["lead-sources"][0]["id"],
        lead_category_id=lookups["lead-categories"][0]["id"],
        area_id=lookups["areas"][0]["id"],
        project_id=lookups["projects"][0]["id"],
        assigned_sr_id=sr.id, assigned_cr_id=cr.id,
        birth_date=today.replace(year=1990).isoformat(),
        anniversary_date=(today + timedelta(days=200)).replace(year=2015).isoformat(),
    )
    plain = _create_lead(client, headers, name="Plain Lead", mobile="01712350002")

    def total(**params):
        response = client.get(f"{API}/leads", params=params, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["total"]

    assert total() == 2
    assert total(sr_id=sr.id) == 1 and total(cr_id=cr.id) == 1
    assert total(profession_id=lookups["professions"][0]["id"]) == 1
    assert total(source_id=lookups["lead-sources"][0]["id"]) == 1
    assert total(category_id=lookups["lead-categories"][0]["id"]) == 1
    assert total(area_id=lookups["areas"][0]["id"]) == 1
    assert total(area_ids=f"{lookups['areas'][0]['id']},{lookups['areas'][1]['id']}") == 1
    assert total(project_id=lookups["projects"][0]["id"]) == 1
    assert total(search="01712350001") == 1 and total(search="+8801712350001") == 1
    assert total(search="Plain") == 1
    admin_id = lead["created_by"]
    assert total(creator_id=admin_id) == 2
    assert total(occasion="birthday") == 1  # default window is the next 30 days
    assert total(occasion="anniversary") == 0
    assert total(lead_type="new") == 2 and total(lead_type="non_converted") == 2
    assert total(date_from=today.isoformat(), date_to=today.isoformat()) == 2
    assert total(date_from=(today + timedelta(days=1)).isoformat()) == 0
    assert total(stage_id="none") == 0
    # Without stage / sold / converted / junk / deleted.
    row = db.get(CrmLead, plain["id"])
    row.stage_id = None
    db.commit()
    assert total(lead_type="without_stage") == 1 and total(stage_id="none") == 1

    client.post(f"{API}/leads/{plain['id']}/junk", headers=headers, json={"reason": "Spam"})
    assert total() == 1 and total(status="junk") == 1 and total(include_junk="true") == 2
    client.post(f"{API}/leads/{lead['id']}/convert", headers=headers, json={})
    assert total(lead_type="converted") == 1 and total(status="converted") == 1
    client.delete(f"{API}/leads/{lead['id']}", headers=headers)
    assert total() == 0 and total(status="deleted") == 1
    assert client.get(f"{API}/leads?status=bogus", headers=headers).status_code == 422


def test_edit_can_clear_email_and_records_sr_and_cr_changes(client, db):
    headers = _admin(client)
    sr, _ = _sales(db, client, "edit.sr@example.com", "Edit SR")
    cr, _ = _sales(db, client, "edit.cr@example.com", "Edit CR")
    lead = _create_lead(client, headers, name="Edit Lead", mobile="01712360001", assigned_sr_id=sr.id)
    assert lead["email"]
    edited = client.put(
        f"{API}/leads/{lead['id']}", headers=headers,
        json={"name": "Edit Lead", "mobile": "01712360001", "email": None, "assigned_cr_id": cr.id},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["email"] is None
    # A partial edit leaves the SR alone.
    assert edited.json()["assigned_sr_id"] == sr.id and edited.json()["assigned_cr_id"] == cr.id
    rows = db.scalars(select(CrmLeadAssignment).where(CrmLeadAssignment.lead_id == lead["id"])).all()
    assert {(r.assignment_type, r.assignment_role) for r in rows} == {("assign", "sr"), ("transfer", "cr")}
    inactive = client.put(
        f"{API}/leads/{lead['id']}", headers=headers,
        json={"name": "Edit Lead", "mobile": "01712360001", "assigned_sr_id": "missing"},
    )
    assert inactive.status_code == 422


def test_requirements_with_property_type_and_history(client, db):
    headers = _admin(client)
    lookups = _lookup_options(client, headers)
    lead = _create_lead(client, headers, name="Req Lead", mobile="01712370001")
    url = f"{API}/leads/{lead['id']}/requirements"
    created = client.post(
        url, headers=headers,
        json={
            "property_type": "Land Share",
            "project_id": lookups["projects"][0]["id"],
            "pricing_notes": "Open to instalments",
            "size": "5 katha",
            "area_id": lookups["areas"][0]["id"],
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["property_type"] == "Land Share" and body["pricing_notes"] == "Open to instalments"
    assert body["project_name"] and body["area_name"]
    assert client.post(url, headers=headers, json={"property_type": "Castle"}).status_code == 422
    assert client.post(url, headers=headers, json={}).status_code == 422
    assert client.post(url, headers=headers, json={"project_id": "missing"}).status_code == 422
    client.post(url, headers=headers, json={"property_type": "Used", "size": "1200 sqft"})
    history = client.get(url, headers=headers).json()
    assert [row["property_type"] for row in history] == ["Used", "Land Share"]  # newest first, nothing overwritten


def test_export_respects_filters_selection_and_scope(client, db):
    from io import BytesIO

    from openpyxl import load_workbook

    headers = _admin(client)
    a, a_headers = _sales(db, client, "exp.a@example.com", "Exp A")
    mine = _create_lead(client, headers, name="Export Mine", mobile="01712380001")
    _create_lead(client, headers, name="Export Theirs", mobile="01712380002")
    _assign(client, headers, [mine["id"]], a.id)

    def names(response):
        sheet = load_workbook(BytesIO(response.content)).active
        return [row[2] for row in sheet.iter_rows(min_row=2, values_only=True)]

    assert names(client.get(f"{API}/leads/export", headers=a_headers)) == ["Export Mine"]
    everyone = names(client.get(f"{API}/leads/export", headers=headers))
    assert sorted(everyone) == ["Export Mine", "Export Theirs"]
    assert names(client.get(f"{API}/leads/export?sr_id={a.id}", headers=headers)) == ["Export Mine"]
    assert names(client.get(f"{API}/leads/export?ids={mine['id']}", headers=headers)) == ["Export Mine"]
    assert names(client.get(f"{API}/leads/export?search=Theirs", headers=headers)) == ["Export Theirs"]


def test_bulk_convert_and_junk_skip_counts(client, db):
    headers = _admin(client)
    ids = [_create_lead(client, headers, name=f"Conv {i}", mobile=f"0131000000{i}")["id"] for i in range(3)]
    client.post(f"{API}/leads/{ids[2]}/junk", headers=headers, json={"reason": "Bad"})
    converted = client.post(f"{API}/leads/bulk/convert", headers=headers, json={"lead_ids": ids})
    assert converted.status_code == 200, converted.text
    assert converted.json()["converted"] == 2 and converted.json()["skipped"] == 1
    detail = client.get(f"{API}/leads/{ids[0]}", headers=headers).json()
    assert detail["status"] == "converted" and detail["customer_id"]
    assert any(row["reason"] == "conversion" for row in detail["stage_journey"])
    journey = db.scalars(select(CrmLeadStageHistory).where(CrmLeadStageHistory.lead_id == ids[0])).all()
    assert any(row.reason == "conversion" for row in journey)

    dup = _create_lead(client, headers, name="Dup Customer", mobile="01310000000")
    blocked = client.post(f"{API}/leads/bulk/convert", headers=headers, json={"lead_ids": [dup["id"]]})
    assert blocked.json()["converted"] == 0 and len(blocked.json()["skipped_duplicates"]) == 1
    forced = client.post(
        f"{API}/leads/bulk/convert", headers=headers, json={"lead_ids": [dup["id"]], "allow_duplicate": True}
    )
    assert forced.json()["converted"] == 1
