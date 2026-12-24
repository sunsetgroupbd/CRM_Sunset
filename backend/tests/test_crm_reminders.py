"""Follow-up reminders and scoped daily follow-up summaries."""

from datetime import datetime, timedelta

from sqlalchemy import select

from app.core.clock import local_now
from app.models import CrmLead, CrmSetting, Notification
from app.services import crm_reminders
from tests.conftest import create_user_with_permissions
from tests.test_crm import (
    _create_lead,
    _create_sales_user,
    _lookup,
    _user_token,
    auth_headers,
    login,
)

API = "/api/v1/crm"
NOTIFICATIONS = "/api/v1/notifications"
EDIT = (False, True, True, False)

_mobile_counter = 0


def _mobile() -> str:
    global _mobile_counter
    _mobile_counter += 1
    return f"01788{_mobile_counter:06d}"


def _set_lead(db, lead_id: str, **values):
    lead = db.get(CrmLead, lead_id)
    assert lead is not None
    for key, value in values.items():
        setattr(lead, key, value)
    db.commit()


def _activate(db, started_at: datetime):
    row = db.scalar(select(CrmSetting).where(CrmSetting.key == crm_reminders.ACTIVATION_KEY))
    if row is None:
        row = CrmSetting(key=crm_reminders.ACTIVATION_KEY, description="Test activation")
        db.add(row)
    row.value = started_at.isoformat(timespec="seconds")
    db.commit()


def _notifications(client, headers, **params):
    query = {"page_size": 100, **params}
    response = client.get(NOTIFICATIONS, headers=headers, params=query)
    assert response.status_code == 200, response.text
    return response.json()


def _lead_notifications(page, lead_id: str):
    rows = page["items"] if isinstance(page, dict) else page
    return [
        row
        for row in rows
        if row["notification_type"] == "followup" and row["entity_id"] == lead_id
    ]


def _summary_notifications(notifications):
    return [row for row in notifications if row["notification_type"] == "followup_summary"]


def test_personal_reminders_timing_ownership_privacy_and_idempotency(client, db, monkeypatch):
    admin = auth_headers(login(client))
    se = _create_sales_user(db, "rem.se@example.com", "Reminder SE")
    cr = _create_sales_user(db, "rem.cr@example.com", "Reminder CR")
    other = _create_sales_user(db, "rem.other@example.com", "Reminder Other")
    inactive = _create_sales_user(db, "rem.inactive@example.com", "Reminder Inactive")
    inactive.status = "inactive"
    db.commit()
    se_headers = _user_token(client, "rem.se@example.com")
    cr_headers = _user_token(client, "rem.cr@example.com")
    other_headers = _user_token(client, "rem.other@example.com")

    fixed_now = datetime(2026, 12, 24, 10, 0)
    started = datetime(2026, 12, 24, 9, 55)
    _activate(db, started)
    monkeypatch.setattr(crm_reminders, "local_now", lambda _db: fixed_now)

    due_soon = _create_lead(
        client, admin, name="Due Soon", mobile=_mobile(), assigned_sr_id=se.id
    )
    _set_lead(
        db,
        due_soon["id"],
        next_activity_type="call",
        next_activity_at=fixed_now + timedelta(minutes=5),
        next_activity_note="Confirm the site visit",
    )
    overdue = _create_lead(
        client, admin, name="Overdue Lead", mobile=_mobile(), assigned_sr_id=se.id
    )
    _set_lead(
        db,
        overdue["id"],
        next_activity_at=fixed_now - timedelta(minutes=2),
    )
    old_overdue = _create_lead(
        client, admin, name="Old Overdue", mobile=_mobile(), assigned_sr_id=se.id
    )
    _set_lead(
        db,
        old_overdue["id"],
        next_activity_at=started - timedelta(minutes=5),
    )
    later = _create_lead(
        client, admin, name="Later Lead", mobile=_mobile(), assigned_sr_id=se.id
    )
    _set_lead(
        db,
        later["id"],
        next_activity_at=fixed_now + timedelta(minutes=30),
    )
    other_lead = _create_lead(
        client, admin, name="Other Lead", mobile=_mobile(), assigned_sr_id=other.id
    )
    _set_lead(
        db,
        other_lead["id"],
        next_activity_at=fixed_now + timedelta(minutes=5),
    )
    cr_lead = _create_lead(
        client, admin, name="CR Lead", mobile=_mobile(), assigned_cr_id=cr.id
    )
    _set_lead(
        db,
        cr_lead["id"],
        next_activity_at=fixed_now + timedelta(minutes=5),
    )
    precedence = _create_lead(
        client,
        admin,
        name="Precedence Lead",
        mobile=_mobile(),
        assigned_sr_id=se.id,
        assigned_cr_id=cr.id,
    )
    _set_lead(
        db,
        precedence["id"],
        next_assignee_id=cr.id,
        next_activity_at=fixed_now + timedelta(minutes=5),
    )
    fallback = _create_lead(
        client,
        admin,
        name="Fallback Lead",
        mobile=_mobile(),
        assigned_sr_id=se.id,
    )
    _set_lead(
        db,
        fallback["id"],
        next_assignee_id=inactive.id,
        next_activity_at=fixed_now + timedelta(minutes=5),
    )

    # Unassigned lead created by the sales executive: the creator is the owner.
    created_by_se = _create_lead(client, se_headers, name="Created By SE", mobile=_mobile())
    _set_lead(
        db,
        created_by_se["id"],
        next_activity_at=fixed_now + timedelta(minutes=10),
    )

    first = _notifications(client, se_headers)
    se_items = [row for row in first["items"] if row["notification_type"] == "followup"]
    assert {row["entity_id"] for row in se_items} == {
        due_soon["id"],
        overdue["id"],
        fallback["id"],
        created_by_se["id"],
    }
    assert not _lead_notifications(first, old_overdue["id"])
    assert not _lead_notifications(first, later["id"])
    assert not _lead_notifications(first, other_lead["id"])
    assert not _lead_notifications(first, cr_lead["id"])
    assert not _lead_notifications(first, precedence["id"])
    assert all(row["entity_type"] == "crm_lead" for row in se_items)
    assert all(row["notification_type"] == "followup" for row in se_items)

    soon_item = _lead_notifications(first, due_soon["id"])[0]
    assert soon_item["title"] == f"Follow-up due: Due Soon ({due_soon['lead_code']})"
    assert "Call" in soon_item["message"]
    assert "10:05 AM" in soon_item["message"]
    assert "Note: Confirm the site visit" in soon_item["message"]
    overdue_item = _lead_notifications(first, overdue["id"])[0]
    assert overdue_item["title"] == f"Follow-up overdue: Overdue Lead ({overdue['lead_code']})"
    assert "was due 2m ago" in overdue_item["message"]

    # Polling again does not create duplicates.
    second = _notifications(client, se_headers)
    assert len(second["items"]) == len(first["items"])
    assert second["total"] == first["total"]
    unread = client.get(f"{NOTIFICATIONS}/unread-count", headers=se_headers).json()
    assert unread["unread"] == len(se_items)

    # Another user cannot see these notifications, and only gets their own.
    cr_page = _notifications(client, cr_headers)
    assert {row["entity_id"] for row in cr_page["items"]} == {cr_lead["id"], precedence["id"]}
    other_page = _notifications(client, other_headers)
    assert {row["entity_id"] for row in other_page["items"]} == {other_lead["id"]}

    # Optional type filter on the notification list.
    filtered = _notifications(client, se_headers, notification_type="followup")
    assert filtered["total"] == len(se_items)
    assert all(row["notification_type"] == "followup" for row in filtered["items"])


def test_stale_unread_reminders_are_cleared_on_lead_changes(client, db):
    admin = auth_headers(login(client))
    se = _create_sales_user(db, "stale.se@example.com", "Stale SE")
    other = _create_sales_user(db, "stale.other@example.com", "Stale Other")
    se_headers = _user_token(client, "stale.se@example.com")
    other_headers = _user_token(client, "stale.other@example.com")
    status = _lookup(client, admin, "communication-statuses")[0]
    now = local_now(db)
    _activate(db, now - timedelta(days=1))

    def unread_for(lead_id: str):
        db.expire_all()
        return db.scalars(
            select(Notification).where(
                Notification.entity_id == lead_id,
                Notification.notification_type == "followup",
                Notification.is_read.is_(False),
            )
        ).all()

    def schedule_soon(lead_id: str, due: datetime | None = None):
        _set_lead(
            db,
            lead_id,
            next_activity_type="follow_up",
            next_activity_at=due or (local_now(db) + timedelta(minutes=8)),
        )

    rescheduled = _create_lead(
        client, admin, name="Reschedule Lead", mobile=_mobile(), assigned_sr_id=se.id
    )
    schedule_soon(rescheduled["id"])
    assert len(_notifications(client, se_headers)["items"]) >= 1
    assert len(unread_for(rescheduled["id"])) == 1

    # Rescheduling removes the old unread reminder, then a new schedule creates a new one.
    follow = client.post(
        f"{API}/leads/{rescheduled['id']}/follow-ups",
        headers=se_headers,
        json={
            "communication_status_id": status["id"],
            "comment": "Client asked for a later call.",
            "next_activity_type": "call",
            "next_activity_at": (local_now(db) + timedelta(minutes=10)).isoformat(),
        },
    )
    assert follow.status_code == 200, follow.text
    assert unread_for(rescheduled["id"]) == []
    _notifications(client, se_headers)
    assert len(unread_for(rescheduled["id"])) == 1
    new_due = db.get(CrmLead, rescheduled["id"]).next_activity_at
    assert "Call" in unread_for(rescheduled["id"])[0].message

    stopped = client.post(
        f"{API}/leads/{rescheduled['id']}/follow-ups",
        headers=se_headers,
        json={
            "communication_status_id": status["id"],
            "comment": "No further follow-up needed.",
            "next_activity_type": "stop",
        },
    )
    assert stopped.status_code == 200, stopped.text
    assert unread_for(rescheduled["id"]) == []
    assert db.get(CrmLead, rescheduled["id"]).next_activity_at is None
    assert new_due is not None

    junk = _create_lead(
        client, admin, name="Junk Lead", mobile=_mobile(), assigned_sr_id=se.id
    )
    schedule_soon(junk["id"])
    _notifications(client, se_headers)
    assert len(unread_for(junk["id"])) == 1
    response = client.post(
        f"{API}/leads/{junk['id']}/junk",
        headers=admin,
        json={"reason": "Test junk cleanup"},
    )
    assert response.status_code == 200, response.text
    assert unread_for(junk["id"]) == []

    deleted = _create_lead(
        client, admin, name="Delete Lead", mobile=_mobile(), assigned_sr_id=se.id
    )
    schedule_soon(deleted["id"])
    _notifications(client, se_headers)
    assert len(unread_for(deleted["id"])) == 1
    response = client.delete(f"{API}/leads/{deleted['id']}", headers=admin)
    assert response.status_code == 200, response.text
    assert unread_for(deleted["id"]) == []

    converted = _create_lead(
        client, admin, name="Convert Lead", mobile=_mobile(), assigned_sr_id=se.id
    )
    schedule_soon(converted["id"])
    _notifications(client, se_headers)
    assert len(unread_for(converted["id"])) == 1
    response = client.post(
        f"{API}/leads/{converted['id']}/convert",
        headers=admin,
        json={"allow_duplicate": True},
    )
    assert response.status_code == 200, response.text
    assert unread_for(converted["id"]) == []

    transferred = _create_lead(
        client, admin, name="Transfer Lead", mobile=_mobile(), assigned_sr_id=se.id
    )
    schedule_soon(transferred["id"])
    _notifications(client, se_headers)
    assert len(unread_for(transferred["id"])) == 1
    response = client.post(
        f"{API}/leads/bulk/transfer",
        headers=admin,
        json={"lead_ids": [transferred["id"]], "to_user_id": other.id, "role": "sr"},
    )
    assert response.status_code == 200, response.text
    assert unread_for(transferred["id"]) == []
    # Polling the new owner creates a fresh reminder for the new owner, not the old one.
    new_owner_page = _notifications(client, other_headers)
    assert len(_lead_notifications(new_owner_page["items"], transferred["id"])) == 1
    assert unread_for(transferred["id"])[0].user_id == other.id

    visited = _create_lead(
        client, admin, name="Visit Lead", mobile=_mobile(), assigned_sr_id=se.id
    )
    due = local_now(db) + timedelta(minutes=8)
    visit = client.post(
        f"{API}/visits",
        headers=se_headers,
        json={
            "lead_id": visited["id"],
            "visit_date": due.date().isoformat(),
            "visit_time": due.strftime("%H:%M"),
            "assigned_user_id": se.id,
            "note": "Site visit",
        },
    )
    assert visit.status_code == 201, visit.text
    _notifications(client, se_headers)
    assert len(unread_for(visited["id"])) == 1
    completed = client.post(
        f"{API}/visits/{visit.json()['id']}/complete",
        headers=se_headers,
        json={"outcome": "Client liked the project.", "next_activity_type": "stop"},
    )
    assert completed.status_code == 200, completed.text
    assert unread_for(visited["id"]) == []


def _make_team(client, admin, leader, members, name="Reminder Team"):
    response = client.post(
        f"{API}/teams",
        headers=admin,
        json={
            "name": name,
            "leader_user_id": leader.id,
            "member_ids": [member.id for member in members],
            "is_active": True,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_admin_daily_summary_scope_content_dedupe_and_day_boundary(client, db, monkeypatch):
    admin = auth_headers(login(client))
    alice = _create_sales_user(db, "sum.alice@example.com", "Alice")
    bob = _create_sales_user(db, "sum.bob@example.com", "Bob")
    carol = _create_sales_user(db, "sum.carol@example.com", "Carol")
    dave = _create_sales_user(db, "sum.dave@example.com", "Dave")
    no_crm = create_user_with_permissions(
        db,
        email="sum.nocrm@example.com",
        name="No CRM",
        permission_flags={"crm": (False, False, False, False)},
        role_slug="sum_nocrm",
    )
    assert no_crm.status == "active"

    before_nine = datetime(2026, 12, 24, 8, 30)
    _activate(db, datetime(2026, 12, 24, 8, 0))

    def add_lead(name, due, **assignments):
        lead = _create_lead(client, admin, name=name, mobile=_mobile(), **assignments)
        _set_lead(db, lead["id"], next_activity_at=due)
        return lead

    add_lead("Alice One", datetime(2026, 12, 24, 8, 0), assigned_sr_id=alice.id)
    add_lead("Alice Two", datetime(2026, 12, 24, 8, 15), assigned_sr_id=alice.id)
    add_lead("Bob One", datetime(2026, 12, 24, 8, 20), assigned_sr_id=bob.id)
    add_lead("Carol One", datetime(2026, 12, 24, 8, 25), assigned_sr_id=carol.id)
    add_lead("Dave One", datetime(2026, 12, 24, 8, 40), assigned_sr_id=dave.id)
    invalid_owner = add_lead("Invalid Owner", datetime(2026, 12, 24, 8, 45))
    _set_lead(db, invalid_owner["id"], assigned_sr_id=no_crm.id)
    add_lead("Due Today", datetime(2026, 12, 24, 11, 0), assigned_sr_id=alice.id)
    add_lead(
        "Tomorrow",
        datetime(2026, 12, 25, 10, 0),
        assigned_sr_id=alice.id,
    )
    add_lead(
        "Junk Lead",
        datetime(2026, 12, 24, 9, 0),
        assigned_sr_id=alice.id,
    )
    junk = db.scalar(select(CrmLead).where(CrmLead.name == "Junk Lead"))
    assert junk is not None
    junk.status = "junk"
    db.commit()
    stopped = add_lead(
        "Stopped Lead",
        datetime(2026, 12, 24, 9, 0),
        assigned_sr_id=alice.id,
    )
    _set_lead(db, stopped["id"], next_activity_type="stop")

    monkeypatch.setattr(crm_reminders, "local_now", lambda _db: before_nine)
    early = _notifications(client, admin)
    assert _summary_notifications(early["items"]) == []

    at_nine = datetime(2026, 12, 24, 9, 30)
    monkeypatch.setattr(crm_reminders, "local_now", lambda _db: at_nine)
    at_nine_page = _notifications(client, admin)
    summaries = _summary_notifications(at_nine_page["items"])
    assert len(summaries) == 1
    summary = summaries[0]
    assert summary["title"] == "Follow-up summary — 24 Dec"
    assert summary["notification_type"] == "followup_summary"
    assert summary["entity_type"] == "crm_followup_summary"
    assert summary["entity_id"] == "overdue"
    assert summary["message"] == (
        "1 due today, 6 overdue, 1 unassigned. "
        "Overdue: Alice 2, Bob 1, Carol 1, +1 more."
    )

    # One summary per local day.
    again = _notifications(client, admin)
    assert len(_summary_notifications(again["items"])) == 1

    next_day = datetime(2026, 12, 25, 9, 5)
    monkeypatch.setattr(crm_reminders, "local_now", lambda _db: next_day)
    tomorrow_page = _notifications(client, admin)
    next_summaries = _summary_notifications(tomorrow_page["items"])
    assert len(next_summaries) == 2
    titles = {row["title"] for row in next_summaries}
    assert "Follow-up summary — 24 Dec" in titles
    assert "Follow-up summary — 25 Dec" in titles


def test_team_leader_summary_is_scoped_and_due_today_bucket(client, db, monkeypatch):
    admin = auth_headers(login(client))
    leader = _create_sales_user(
        db, "team.leader@example.com", "Team Leader", slug="rem_team_leader"
    )
    member_a = _create_sales_user(
        db, "team.a@example.com", "Member A", slug="rem_team_member_a"
    )
    member_b = _create_sales_user(
        db, "team.b@example.com", "Member B", slug="rem_team_member_b"
    )
    outsider = _create_sales_user(
        db, "team.out@example.com", "Outsider", slug="rem_team_outsider"
    )
    _make_team(client, admin, leader, [member_a, member_b], name="Summary Team")
    leader_headers = _user_token(client, "team.leader@example.com")
    member_headers = _user_token(client, "team.a@example.com")

    fixed_now = datetime(2026, 12, 24, 10, 0)
    _activate(db, datetime(2026, 12, 24, 8, 0))
    monkeypatch.setattr(crm_reminders, "local_now", lambda _db: fixed_now)

    team_due_today = _create_lead(
        client, admin, name="Team Due", mobile=_mobile(), assigned_sr_id=member_a.id
    )
    _set_lead(
        db,
        team_due_today["id"],
        next_activity_at=datetime(2026, 12, 24, 15, 0),
    )
    team_overdue = _create_lead(
        client, admin, name="Team Overdue", mobile=_mobile(), assigned_sr_id=member_b.id
    )
    _set_lead(
        db,
        team_overdue["id"],
        next_activity_at=datetime(2026, 12, 24, 9, 0),
    )
    outsider_overdue = _create_lead(
        client, admin, name="Outsider Overdue", mobile=_mobile(), assigned_sr_id=outsider.id
    )
    _set_lead(
        db,
        outsider_overdue["id"],
        next_activity_at=datetime(2026, 12, 24, 9, 5),
    )

    leader_page = _notifications(client, leader_headers)
    leader_summaries = _summary_notifications(leader_page["items"])
    assert len(leader_summaries) == 1
    summary = leader_summaries[0]
    assert summary["title"] == "Team follow-up summary — 24 Dec"
    assert summary["entity_id"] == "overdue"
    assert summary["message"] == (
        "1 due today, 1 overdue, 0 unassigned. Overdue: Member B 1."
    )
    # Outsider is not in the leader's team, so they are not counted.
    assert "Outsider" not in summary["message"]

    # A team member is not a team leader and gets no summary of their own.
    member_page = _notifications(client, member_headers)
    assert _summary_notifications(member_page["items"]) == []

    # Admin view_all sees every lead, including the outsider.
    admin_page = _notifications(client, admin)
    admin_summary = _summary_notifications(admin_page["items"])[0]
    assert admin_summary["title"] == "Follow-up summary — 24 Dec"
    assert "1 due today, 2 overdue, 0 unassigned." in admin_summary["message"]


def test_summary_due_today_bucket_and_no_summary_when_empty(client, db, monkeypatch):
    admin = auth_headers(login(client))
    owner = _create_sales_user(db, "empty.owner@example.com", "Empty Owner")
    fixed_now = datetime(2026, 12, 24, 10, 0)
    _activate(db, datetime(2026, 12, 24, 8, 0))
    monkeypatch.setattr(crm_reminders, "local_now", lambda _db: fixed_now)

    # Only a future lead, a junk lead and a stopped lead: nothing to report.
    future = _create_lead(
        client, admin, name="Future Only", mobile=_mobile(), assigned_sr_id=owner.id
    )
    _set_lead(
        db, future["id"], next_activity_at=datetime(2026, 12, 25, 10, 0)
    )
    junk = _create_lead(
        client, admin, name="Junk Only", mobile=_mobile(), assigned_sr_id=owner.id
    )
    _set_lead(db, junk["id"], next_activity_at=fixed_now)
    junk_row = db.get(CrmLead, junk["id"])
    junk_row.status = "junk"
    stopped = _create_lead(
        client, admin, name="Stopped Only", mobile=_mobile(), assigned_sr_id=owner.id
    )
    _set_lead(
        db,
        stopped["id"],
        next_activity_type="stop",
        next_activity_at=datetime(2026, 12, 24, 15, 0),
    )
    db.commit()

    empty_page = _notifications(client, admin)
    assert _summary_notifications(empty_page["items"]) == []

    # Add one due-today lead: the summary opens the Due today bucket.
    due_today = _create_lead(
        client, admin, name="Due Today Only", mobile=_mobile(), assigned_sr_id=owner.id
    )
    _set_lead(
        db,
        due_today["id"],
        next_activity_at=datetime(2026, 12, 24, 15, 0),
    )
    page = _notifications(client, admin)
    summaries = _summary_notifications(page["items"])
    assert len(summaries) == 1
    assert summaries[0]["entity_id"] == "due_today"
    assert summaries[0]["message"] == "1 due today, 0 overdue, 0 unassigned."
