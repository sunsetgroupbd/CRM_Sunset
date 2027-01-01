"""Meeting sync from the Sunset Call Dashboard, and the meetings list."""

from sqlalchemy import select

from app.models import CrmCampaign, CrmLeadActivity, CrmMeeting, CrmTeam, CrmTeamMember
from tests.conftest import auth_headers, create_user_with_permissions, job_id_for, login

SYNC = "/api/v1/crm/meetings/sync"
LIST = "/api/v1/crm/meetings"
CRM_EDIT = {"crm": (False, True, True, False)}


def _meeting(external_id="4512", job_id="", **extra):
    body = {
        "external_id": external_id,
        "job_id": job_id,
        "employee_name": "Abu Jafar",
        "meeting_date": "2026-12-25",
        "type": "indoor",
        "title": "Rahim Uddin",
        "start_time": "11:00",
        "end_time": "11:45",
        "duration_min": 45,
        "status": "done",
        "cancel_reason": None,
        "purpose": "tb",
        "customer": {"crm_lead_id": None, "lead_code": None, "name": "Rahim Uddin", "mobile": "01712345678", "stage": "hp"},
        "clients": 2,
        "guests": 1,
        "extra_clients": 0,
        "extra_guests": 0,
        "fair_crm_id": None,
        "note": "Wants corner plot",
        "deleted": False,
        "updated_at": "2026-12-25T11:50:00+06:00",
    }
    body.update(extra)
    return body


def _sync(client, headers, *meetings):
    response = client.post(SYNC, headers=headers, json={"meetings": list(meetings)})
    assert response.status_code == 200, response.text
    return response.json()


def _employee(db, email="se@example.com", name="Sales Exec"):
    user = create_user_with_permissions(db, email, name, CRM_EDIT)
    return user, job_id_for(email)


def test_sync_upserts_and_never_duplicates(client, db):
    headers = auth_headers(login(client))
    se, job = _employee(db)

    first = _sync(client, headers, _meeting(job_id=job))
    assert first == {
        "received": 1, "created": 1, "updated": 0, "skipped": 0, "leads_created": 1, "leads_updated": 0, "errors": [],
    }

    # The same meeting again (retry): skipped, no duplicate.
    again = _sync(client, headers, _meeting(job_id=job))
    assert (again["created"], again["updated"], again["skipped"]) == (0, 0, 1)

    # A newer copy updates it.
    newer = _sync(
        client, headers,
        _meeting(job_id=job, status="cancelled", cancel_reason="Client sick", updated_at="2026-12-25T12:30:00+06:00"),
    )
    assert (newer["created"], newer["updated"]) == (0, 1)

    # An older copy is skipped.
    older = _sync(client, headers, _meeting(job_id=job, status="done", updated_at="2026-12-25T11:00:00+06:00"))
    assert older["skipped"] == 1

    rows = db.scalars(select(CrmMeeting)).all()
    assert len(rows) == 1
    assert rows[0].status == "cancelled" and rows[0].cancel_reason == "Client sick"
    assert rows[0].user_id == se.id
    assert rows[0].source_updated_at.isoformat() == "2026-12-25T06:30:00"  # stored as UTC


def test_partial_success_and_errors(client, db):
    headers = auth_headers(login(client))
    _, job = _employee(db)
    result = _sync(
        client, headers,
        _meeting("1", job_id=job),
        _meeting("2", job_id="NOPE999"),
        _meeting("3", job_id=job, type="party"),
        {"job_id": job},
        _meeting(4, job_id=job.lower(), customer=None, type="team", purpose=None),
    )
    assert result["received"] == 5
    assert result["created"] == 2
    errors = {item["external_id"]: item["error"] for item in result["errors"]}
    assert errors["2"] == "job_id not found"
    assert errors["3"].startswith("type")
    assert None in errors  # the meeting without an external_id
    # A lower-case Job ID matches and is stored as the employee's own Job ID.
    assert db.scalar(select(CrmMeeting).where(CrmMeeting.external_id == "4")).job_id == job


def test_lead_matching_order_and_fair_link(client, db):
    headers = auth_headers(login(client))
    _, job = _employee(db)
    by_mobile = client.post("/api/v1/crm/leads", headers=headers, json={"name": "Mobile Lead", "mobile": "01711111111"}).json()
    by_code = client.post("/api/v1/crm/leads", headers=headers, json={"name": "Code Lead", "mobile": "01722222222"}).json()
    by_id = client.post("/api/v1/crm/leads", headers=headers, json={"name": "Id Lead", "mobile": "01733333333"}).json()
    fair = CrmCampaign(name="Winter Fair")
    db.add(fair)
    db.commit()

    def customer(**values):
        return {"crm_lead_id": None, "lead_code": None, "name": "X", "mobile": None, "stage": None, **values}

    _sync(
        client, headers,
        _meeting("a", job_id=job, customer=customer(crm_lead_id=by_id["id"], lead_code=by_code["lead_code"], mobile="01711111111")),
        _meeting("b", job_id=job, customer=customer(lead_code=by_code["lead_code"].lower(), mobile="01711111111")),
        _meeting("c", job_id=job, customer=customer(mobile="+8801711111111")),
        _meeting("d", job_id=job, type="team", customer=customer(mobile="01799999999")),
        _meeting("e", job_id=job, type="fair", customer=None, fair_crm_id=fair.id),
        _meeting("f", job_id=job, type="fair", customer=None, fair_crm_id="not-a-campaign"),
    )
    rows = {row.external_id: row for row in db.scalars(select(CrmMeeting)).all()}
    assert rows["a"].lead_id == by_id["id"]
    assert rows["b"].lead_id == by_code["id"]
    assert rows["c"].lead_id == by_mobile["id"]
    assert rows["d"].lead_id is None  # team meetings never make leads; saved without one
    assert rows["e"].campaign_id == fair.id
    assert rows["f"].campaign_id is None

    lead_meetings = client.get(LIST, headers=headers, params={"lead_id": by_mobile["id"]}).json()
    assert [item["external_id"] for item in lead_meetings["items"]] == ["c"]


def test_deleted_meetings_are_hidden(client, db):
    headers = auth_headers(login(client))
    _, job = _employee(db)
    _sync(client, headers, _meeting("x", job_id=job))
    assert client.get(LIST, headers=headers).json()["total"] == 1
    _sync(client, headers, _meeting("x", job_id=job, deleted=True, updated_at="2026-12-25T13:00:00+06:00"))
    assert client.get(LIST, headers=headers).json()["total"] == 0
    # A stale copy cannot bring it back.
    _sync(client, headers, _meeting("x", job_id=job, updated_at="2026-12-25T12:00:00+06:00"))
    assert client.get(LIST, headers=headers).json()["total"] == 0


def test_sync_needs_view_all_and_limits(client, db):
    _employee(db)
    se_headers = auth_headers(login(client, "se@example.com", "TestPass123"))
    refused = client.post(SYNC, headers=se_headers, json={"meetings": [_meeting(job_id="x")]})
    assert refused.status_code == 403
    assert client.post(SYNC, json={"meetings": [_meeting()]}).status_code == 401

    headers = auth_headers(login(client))
    assert client.post(SYNC, headers=headers, json={"meetings": []}).status_code == 422
    assert client.post(SYNC, headers=headers, json={"meetings": [_meeting(str(i)) for i in range(201)]}).status_code == 422
    assert client.post(SYNC, headers=headers, json={"items": []}).status_code == 422


def test_list_scope_filters_and_summary(client, db):
    headers = auth_headers(login(client))
    se, se_job = _employee(db, "se@example.com", "Sales Exec")
    other, other_job = _employee(db, "other@example.com", "Other Exec")
    tl, tl_job = _employee(db, "tl@example.com", "Team Lead")
    team = CrmTeam(name="Alpha", leader_user_id=tl.id)
    db.add(team)
    db.flush()
    db.add(CrmTeamMember(team_id=team.id, user_id=se.id))
    db.commit()

    _sync(
        client, headers,
        _meeting("s1", job_id=se_job, customer=None),
        _meeting("s2", job_id=se_job, customer=None, status="cancelled", type="outdoor", meeting_date="2026-12-20"),
        _meeting("o1", job_id=other_job, customer=None, type="mg"),
    )

    everything = client.get(LIST, headers=headers).json()
    assert everything["total"] == 3
    assert everything["summary"]["done"] == 2 and everything["summary"]["cancelled"] == 1
    assert everything["summary"]["clients"] == 4  # cancelled meetings are not counted

    se_view = client.get(LIST, headers=auth_headers(login(client, "se@example.com", "TestPass123"))).json()
    assert {item["external_id"] for item in se_view["items"]} == {"s1", "s2"}

    tl_view = client.get(LIST, headers=auth_headers(login(client, "tl@example.com", "TestPass123"))).json()
    assert {item["external_id"] for item in tl_view["items"]} == {"s1", "s2"}

    other_view = client.get(LIST, headers=auth_headers(login(client, "other@example.com", "TestPass123"))).json()
    assert {item["external_id"] for item in other_view["items"]} == {"o1"}

    filtered = client.get(
        LIST, headers=headers,
        params={"user_id": se.id, "type": "outdoor", "date_from": "2026-12-19", "date_to": "2026-12-21"},
    ).json()
    assert [item["external_id"] for item in filtered["items"]] == ["s2"]
    by_job = client.get(LIST, headers=headers, params={"job_id": se_job.lower()}).json()
    assert {item["external_id"] for item in by_job["items"]} == {"s1", "s2"}
    assert client.get(LIST, headers=headers, params={"status": "cancelled"}).json()["total"] == 1
    assert client.get(LIST, headers=headers, params={"search": "Rahim"}).json()["total"] == 3


def test_only_super_admin_deletes_and_sync_does_not_restore(client, db):
    headers = auth_headers(login(client))
    se, job = _employee(db)
    _sync(client, headers, _meeting(job_id=job))
    row = client.get(LIST, headers=headers).json()
    assert row["can_delete"] is True
    meeting_id, lead_id = row["items"][0]["id"], row["items"][0]["lead_id"]

    everything = {"crm": (True, True, True, True)}
    other = create_user_with_permissions(db, "other.admin@example.com", "Other Admin", everything)
    other_headers = auth_headers(login(client, other.email, "TestPass123"))
    assert client.get(LIST, headers=other_headers).json()["can_delete"] is False
    assert client.delete(f"{LIST}/{meeting_id}", headers=other_headers).status_code == 403

    assert client.delete(f"{LIST}/{meeting_id}", headers=headers).status_code == 200
    assert client.get(LIST, headers=headers).json()["total"] == 0
    assert client.delete(f"{LIST}/{meeting_id}", headers=headers).status_code == 404
    assert db.scalar(select(CrmLeadActivity).where(CrmLeadActivity.lead_id == lead_id)) is None
    assert client.get(f"/api/v1/crm/leads/{lead_id}", headers=headers).status_code == 200

    newer = _meeting(job_id=job, updated_at="2027-01-01T10:00:00+06:00")
    assert _sync(client, headers, newer)["skipped"] == 1
    assert client.get(LIST, headers=headers).json()["total"] == 0
