"""Call Dashboard meetings saved onto CRM leads (new leads, activity, stage)."""

from sqlalchemy import func, select

from app.models import (
    CrmLead,
    CrmLeadActivity,
    CrmLeadAssignment,
    CrmLeadSource,
    CrmLeadStage,
    CrmLeadStageHistory,
    CrmMeeting,
)
from tests.conftest import auth_headers, create_user_with_permissions, job_id_for, login

SYNC = "/api/v1/crm/meetings/sync"
LATER = "2030-01-01T10:00:00+06:00"  # edited after any stage change made in the test


def _meeting(external_id, job_id, mobile="01712345678", stage="hp", updated_at=LATER, **extra):
    return {
        "external_id": external_id,
        "job_id": job_id,
        "employee_name": "Abu Jafar",
        "meeting_date": "2026-12-20",
        "type": "indoor",
        "start_time": "11:00",
        "end_time": "11:45",
        "duration_min": 45,
        "status": "done",
        "purpose": "new_share",
        "customer": {"name": "Rahim Uddin", "mobile": mobile, "stage": stage},
        "clients": 2,
        "guests": 1,
        "note": "Wants corner plot",
        "updated_at": updated_at,
        **extra,
    }


def _sync(client, headers, *meetings):
    response = client.post(SYNC, headers=headers, json={"meetings": list(meetings)})
    assert response.status_code == 200, response.text
    return response.json()


def _stage(db, lead):
    db.expire_all()
    return db.get(CrmLeadStage, db.get(CrmLead, lead.id if hasattr(lead, "id") else lead).stage_id).name


def _activities(db, lead_id):
    return db.scalars(select(CrmLeadActivity).where(CrmLeadActivity.lead_id == lead_id)).all()


def test_unknown_customer_becomes_a_lead_of_the_employee(client, db):
    headers = auth_headers(login(client))
    se = create_user_with_permissions(db, "se@example.com", "Abu Jafar", {"crm": (False, True, True, False)})
    job = job_id_for("se@example.com")

    result = _sync(client, headers, _meeting("1", job))
    assert (result["leads_created"], result["leads_updated"]) == (1, 0)

    lead = db.scalar(select(CrmLead).where(CrmLead.mobile == "01712345678"))
    assert lead.lead_code.startswith("L") and lead.name == "Rahim Uddin"
    assert lead.assigned_sr_id == se.id and lead.created_by == se.id
    assert db.get(CrmLeadSource, lead.lead_source_id).name == "Call Dashboard"
    assert _stage(db, lead) == "High Potential"
    assert lead.last_activity_at.isoformat() == "2026-12-20T11:00:00"
    history = db.scalars(select(CrmLeadStageHistory).where(CrmLeadStageHistory.lead_id == lead.id)).all()
    assert [h.reason for h in history] == ["call_dashboard"]
    assignment = db.scalar(select(CrmLeadAssignment).where(CrmLeadAssignment.lead_id == lead.id))
    assert assignment.to_user_id == se.id
    [activity] = _activities(db, lead.id)
    assert activity.activity_type == "meeting" and activity.created_by == se.id
    assert activity.comment.startswith("Indoor meeting done · 20 Dec 2026 11:00-11:45 · 45 min · New share")
    assert "Wants corner plot" in activity.comment
    assert db.scalar(select(CrmMeeting)).lead_id == lead.id

    # The employee sees the new lead (scope) with the meeting in its history.
    se_headers = auth_headers(login(client, "se@example.com", "TestPass123"))
    detail = client.get(f"/api/v1/crm/leads/{lead.id}", headers=se_headers)
    assert detail.status_code == 200, detail.text

    # A second meeting with the same customer reuses the lead.
    again = _sync(client, headers, _meeting("2", job, mobile="+8801712345678", stage="p"))
    assert (again["leads_created"], again["leads_updated"]) == (0, 1)
    assert db.scalar(select(func.count(CrmLead.id))) == 1
    assert len(_activities(db, lead.id)) == 2
    assert _stage(db, lead) == "Potential"


def test_existing_lead_gets_activity_and_stage_once(client, db):
    headers = auth_headers(login(client))
    create_user_with_permissions(db, "se@example.com", "Abu Jafar", {"crm": (False, True, True, False)})
    job = job_id_for("se@example.com")
    lead = client.post("/api/v1/crm/leads", headers=headers, json={"name": "Old Lead", "mobile": "01712345678"}).json()

    _sync(client, headers, _meeting("1", job, stage="fup"))
    assert _stage(db, lead["id"]) == "Follow Up"
    assert len(_activities(db, lead["id"])) == 1

    # The Dashboard edits the meeting: the same activity is updated, not repeated.
    _sync(client, headers, _meeting("1", job, stage="fup", note="Second visit next week", updated_at="2030-01-02T10:00:00+06:00"))
    [activity] = _activities(db, lead["id"])
    assert "Second visit next week" in activity.comment

    # Cancelled meetings add their activity but leave the stage alone.
    _sync(client, headers, _meeting("2", job, stage="ni", status="cancelled", cancel_reason="Client sick"))
    assert _stage(db, lead["id"]) == "Follow Up"
    assert any("Cancelled: Client sick" in a.comment for a in _activities(db, lead["id"]))

    # A meeting last edited before a stage change in the CRM does not undo it.
    _sync(client, headers, _meeting("3", job, stage="nr", updated_at="2020-01-01T10:00:00+06:00"))
    assert _stage(db, lead["id"]) == "Follow Up"

    # Deleted on the Dashboard: its activity goes too.
    _sync(client, headers, _meeting("1", job, stage="fup", deleted=True, updated_at="2030-01-03T10:00:00+06:00"))
    assert len(_activities(db, lead["id"])) == 2
    assert db.scalar(select(CrmLead).where(CrmLead.id == lead["id"])).name == "Old Lead"  # fields never overwritten


def test_junk_deleted_and_non_customer_meetings_leave_leads_alone(client, db):
    headers = auth_headers(login(client))
    create_user_with_permissions(db, "se@example.com", "Abu Jafar", {"crm": (False, True, True, False)})
    job = job_id_for("se@example.com")
    junk = client.post("/api/v1/crm/leads", headers=headers, json={"name": "Junk", "mobile": "01711111111"}).json()
    gone = client.post("/api/v1/crm/leads", headers=headers, json={"name": "Gone", "mobile": "01722222222"}).json()
    row = db.get(CrmLead, junk["id"])
    row.status = "junk"
    db.get(CrmLead, gone["id"]).is_deleted = True
    db.commit()
    junk_stage = _stage(db, junk["id"])

    result = _sync(
        client, headers,
        _meeting("j", job, mobile="01711111111"),
        _meeting("g", job, mobile="01722222222"),
        _meeting("t", job, mobile="01733333333", type="team"),
        _meeting("n", job, mobile="not a phone"),
    )
    assert result["created"] == 4 and result["leads_created"] == 0 and result["leads_updated"] == 0
    assert _stage(db, junk["id"]) == junk_stage and _activities(db, junk["id"]) == []
    assert db.scalar(select(func.count(CrmLead.id))) == 2  # no lead for the deleted one, the team meeting or a bad mobile
    rows = {m.external_id: m for m in db.scalars(select(CrmMeeting)).all()}
    assert rows["j"].lead_id == junk["id"] and rows["g"].lead_id is None
