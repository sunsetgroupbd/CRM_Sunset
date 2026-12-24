"""Employee workload, lead patterns and guarded rebalancing."""

from datetime import timedelta

from sqlalchemy import select

from app.core.clock import local_now
from app.core.database import now_utc
from app.models import (
    AuditLog,
    CrmLead,
    CrmLeadAssignment,
    CrmLeadSource,
    Notification,
)
from app.services.crm_assignment import workload_auto_assign
from app.services.crm_workload import pick_least_loaded_user
from tests.test_crm import (
    _create_lead,
    _create_sales_user,
    _user_token,
    auth_headers,
    login,
)

API = "/api/v1/crm"


def _make_team(client, admin, leader, members, name="Workload Team"):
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


def _set_lead(db, lead_id, **values):
    lead = db.get(CrmLead, lead_id)
    assert lead is not None
    for key, value in values.items():
        setattr(lead, key, value)
    db.commit()


def _put_setting(client, admin, key, value, expected=200):
    response = client.put(f"{API}/settings/{key}", headers=admin, json={"value": value})
    assert response.status_code == expected, response.text
    return response


def _setup(client, db):
    admin = auth_headers(login(client))
    a = _create_sales_user(db, "wl.a@example.com", "Workload A")
    b = _create_sales_user(db, "wl.b@example.com", "Workload B")
    tl = _create_sales_user(db, "wl.tl@example.com", "Workload TL")
    _make_team(client, admin, tl, [a, b])
    return {
        "admin": admin,
        "a": a,
        "b": b,
        "tl": tl,
        "a_headers": _user_token(client, "wl.a@example.com"),
        "b_headers": _user_token(client, "wl.b@example.com"),
        "tl_headers": _user_token(client, "wl.tl@example.com"),
    }


def test_workload_scope_and_counts(client, db):
    people = _setup(client, db)
    now = local_now(db)
    upcoming = _create_lead(
        client, people["admin"], name="Upcoming Lead", mobile="01712345001", assigned_sr_id=people["a"].id
    )
    overdue = _create_lead(
        client, people["admin"], name="Overdue Lead", mobile="01712345002", assigned_sr_id=people["a"].id
    )
    untouched = _create_lead(
        client, people["admin"], name="Untouched Lead", mobile="01712345003", assigned_sr_id=people["a"].id
    )
    other = _create_lead(
        client, people["admin"], name="Other Lead", mobile="01712345004", assigned_sr_id=people["b"].id
    )
    _set_lead(
        db,
        upcoming["id"],
        next_activity_at=now + timedelta(days=2),
        last_activity_at=now - timedelta(days=2),
    )
    _set_lead(
        db,
        overdue["id"],
        next_activity_at=now - timedelta(days=1),
        last_activity_at=now - timedelta(days=3),
    )
    _set_lead(db, untouched["id"], next_activity_at=None, last_activity_at=None)
    _set_lead(
        db,
        other["id"],
        next_activity_at=now + timedelta(days=1),
        last_activity_at=now - timedelta(days=1),
    )

    own = client.get(f"{API}/workload", headers=people["a_headers"])
    assert own.status_code == 200, own.text
    body = own.json()
    assert body["scope"]["code"] == "own"
    assert body["can_rebalance"] is False
    assert [row["user_id"] for row in body["users"]] == [people["a"].id]
    row = body["users"][0]
    assert row["open_leads"] == 3
    assert row["upcoming"] == 1
    assert row["overdue"] == 1
    assert row["untouched"] == 1
    assert row["load"] == 2
    assert row["band"] == "green"
    assert body["summary"] == {
        "people": 1,
        "red": 0,
        "amber": 0,
        "green": 1,
        "upcoming": 1,
        "overdue": 1,
        "untouched": 1,
    }

    team = client.get(f"{API}/workload", headers=people["tl_headers"]).json()
    assert team["scope"]["code"] == "team"
    assert team["can_rebalance"] is True
    assert {row["user_id"] for row in team["users"]} == {
        people["a"].id,
        people["b"].id,
        people["tl"].id,
    }
    assert people["a"].id in {row["user_id"] for row in team["users"]}
    assert "System Administrator" not in {row["name"] for row in team["users"]}

    other_body = client.get(f"{API}/workload", headers=people["b_headers"]).json()
    assert [row["user_id"] for row in other_body["users"]] == [people["b"].id]
    assert other_body["users"][0]["upcoming"] == 1

    everyone = client.get(f"{API}/workload", headers=people["admin"]).json()
    assert everyone["scope"]["code"] == "all"
    assert everyone["can_rebalance"] is True
    assert {people["a"].id, people["b"].id} <= {row["user_id"] for row in everyone["users"]}
    assert everyone["thresholds"] == {"amber": 15, "red": 25}


def test_workload_thresholds_bands_and_settings_validation(client, db):
    people = _setup(client, db)
    now = local_now(db)
    for index in range(2):
        lead = _create_lead(
            client,
            people["admin"],
            name=f"Busy Lead {index}",
            mobile=f"0171234600{index}",
            assigned_sr_id=people["a"].id,
        )
        _set_lead(db, lead["id"], next_activity_at=now + timedelta(days=1))

    _put_setting(client, people["admin"], "workload_thresholds", {"amber": 1, "red": 2})
    body = client.get(f"{API}/workload", headers=people["a_headers"]).json()
    assert body["thresholds"] == {"amber": 1, "red": 2}
    assert body["users"][0]["band"] == "red"
    assert body["summary"]["red"] == 1

    _put_setting(client, people["admin"], "workload_thresholds", {"amber": 2, "red": 2}, 422)
    _put_setting(client, people["admin"], "workload_thresholds", {"amber": 0, "red": 2}, 422)
    _put_setting(client, people["admin"], "workload_thresholds", {"amber": 1}, 422)
    _put_setting(client, people["admin"], "workload_upcoming_days", 0, 422)
    _put_setting(client, people["admin"], "workload_upcoming_days", 91, 422)
    _put_setting(client, people["admin"], "workload_upcoming_days", 14)
    _put_setting(
        client,
        people["admin"],
        "workload_rebalance_rules",
        {"upcoming_guard_hours": 48, "min_age_days": 7},
        422,
    )
    _put_setting(
        client,
        people["admin"],
        "workload_rebalance_rules",
        {"upcoming_guard_hours": 24, "min_age_days": 3, "recent_move_days": 10},
    )
    _put_setting(client, people["admin"], "workload_auto_assign_enabled", "yes", 422)

    body = client.get(f"{API}/workload", headers=people["a_headers"], params={"days": 14}).json()
    assert body["upcoming_days"] == 14


def test_lead_patterns_by_source_category_and_aging(client, db):
    people = _setup(client, db)
    sources = db.scalars(select(CrmLeadSource).order_by(CrmLeadSource.name)).all()
    assert len(sources) >= 2
    first, second = sources[0], sources[1]
    mobile = 120000
    leads = []
    for index in range(3):
        mobile += 1
        leads.append(
            _create_lead(
                client,
                people["admin"],
                name=f"Source One {index}",
                mobile=f"017{mobile:08d}",
                lead_source_id=first.id,
                assigned_sr_id=people["a"].id,
            )
        )
    for index in range(2):
        mobile += 1
        leads.append(
            _create_lead(
                client,
                people["admin"],
                name=f"Source Two {index}",
                mobile=f"017{mobile:08d}",
                lead_source_id=second.id,
                assigned_sr_id=people["a"].id,
            )
        )
    now = now_utc()
    for lead in leads[:2]:
        _set_lead(db, lead["id"], status="converted", converted_at=now)

    response = client.get(f"{API}/workload/patterns", headers=people["admin"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["totals"]["leads"] == 5
    assert body["totals"]["won"] == 2
    assert body["totals"]["conversion_rate"] == 0.4
    by_source = {row["name"]: row for row in body["by_source"]}
    assert by_source[first.name]["total"] == 3
    assert by_source[first.name]["won"] == 2
    assert by_source[first.name]["conversion_rate"] == 0.6667
    assert by_source[second.name]["total"] == 2
    assert by_source[second.name]["won"] == 0
    active_after_conversion = 3
    assert sum(item["count"] for item in body["aging"]) == active_after_conversion
    assert body["aging"][0]["label"] == "0-3 days"
    assert body["aging"][0]["count"] == active_after_conversion
    assert body["touches"]["open"] is not None

    own = client.get(f"{API}/workload/patterns", headers=people["b_headers"]).json()
    assert own["totals"]["leads"] == 0
    assert own["scope"]["code"] == "own"


def _stale_leads(client, db, admin, owner, count, prefix="Stale", mobile_start=8800000):
    leads = []
    for index in range(count):
        lead = _create_lead(
            client,
            admin,
            name=f"{prefix} {index}",
            mobile=f"017{mobile_start + index:08d}",
            assigned_sr_id=owner.id,
        )
        _set_lead(db, lead["id"], lead_date=local_now(db).date() - timedelta(days=30))
        _age_history(db, lead["id"])
        leads.append(lead)
    return leads


def _age_history(db, lead_id, days=30):
    from sqlalchemy import update

    db.execute(
        update(CrmLeadAssignment)
        .where(CrmLeadAssignment.lead_id == lead_id)
        .values(created_at=now_utc() - timedelta(days=days))
    )
    db.commit()


def test_rebalance_preview_excludes_guarded_leads(client, db):
    people = _setup(client, db)
    _put_setting(client, people["admin"], "workload_thresholds", {"amber": 2, "red": 5})
    stale = _stale_leads(client, db, people["admin"], people["a"], 3)
    now = local_now(db)

    soon = _create_lead(
        client, people["admin"], name="Soon Lead", mobile="01712347001", assigned_sr_id=people["a"].id
    )
    _set_lead(
        db,
        soon["id"],
        lead_date=now.date() - timedelta(days=30),
        next_activity_at=now + timedelta(hours=1),
    )
    recent = _create_lead(
        client, people["admin"], name="Recent Lead", mobile="01712347003", assigned_sr_id=people["a"].id
    )
    _set_lead(db, recent["id"], lead_date=now.date() - timedelta(days=30))
    db.add(
        CrmLeadAssignment(
            lead_id=recent["id"],
            from_user_id=None,
            to_user_id=people["a"].id,
            assignment_type="assign",
            assignment_role="sr",
            created_at=now_utc(),
        )
    )
    db.commit()
    _age_history(db, soon["id"])

    response = client.post(
        f"{API}/workload/rebalance/preview",
        headers=people["admin"],
        json={"user_ids": [people["a"].id]},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["dry_run"] is True
    assert body["moved"] == 3
    assert {move["lead_id"] for move in body["moves"]} == {lead["id"] for lead in stale}
    assert all(move["from_user_id"] == people["a"].id for move in body["moves"])
    assert all(move["to_user_id"] != people["a"].id for move in body["moves"])
    assert all(move["reason"] == "Never contacted" for move in body["moves"])

    with_upcoming = client.post(
        f"{API}/workload/rebalance/preview",
        headers=people["admin"],
        json={"user_ids": [people["a"].id], "include_upcoming": True},
    ).json()
    assert with_upcoming["moved"] == 4
    assert soon["id"] in {move["lead_id"] for move in with_upcoming["moves"]}
    assert recent["id"] not in {move["lead_id"] for move in with_upcoming["moves"]}

    as_leader = client.post(
        f"{API}/workload/rebalance/preview",
        headers=people["tl_headers"],
        json={"user_ids": [people["a"].id]},
    )
    assert as_leader.status_code == 200, as_leader.text
    assert as_leader.json()["moved"] == 3


def test_rebalance_preview_uses_only_red_users_when_none_chosen(client, db):
    people = _setup(client, db)
    _put_setting(client, people["admin"], "workload_thresholds", {"amber": 1, "red": 2})
    now = local_now(db)
    for index in range(2):
        lead = _create_lead(
            client,
            people["admin"],
            name=f"Red Lead {index}",
            mobile=f"0171234800{index}",
            assigned_sr_id=people["a"].id,
        )
        _set_lead(
            db,
            lead["id"],
            lead_date=now.date() - timedelta(days=30),
            next_activity_at=now - timedelta(days=1),
        )
        _age_history(db, lead["id"])
    body = client.post(
        f"{API}/workload/rebalance/preview",
        headers=people["admin"],
        json={"include_upcoming": True},
    ).json()
    assert body["moved"] == 2
    assert {move["from_user_id"] for move in body["moves"]} == {people["a"].id}


def test_rebalance_apply_moves_leads_with_history_audit_and_notifications(client, db):
    people = _setup(client, db)
    _put_setting(client, people["admin"], "workload_thresholds", {"amber": 2, "red": 5})
    stale = _stale_leads(client, db, people["admin"], people["a"], 2, prefix="Apply")
    payload = {"user_ids": [people["a"].id]}

    preview = client.post(
        f"{API}/workload/rebalance/preview", headers=people["admin"], json=payload
    ).json()
    assert preview["moved"] == 2
    planned = {move["lead_id"]: move["to_user_id"] for move in preview["moves"]}

    response = client.post(
        f"{API}/workload/rebalance", headers=people["admin"], json=payload
    )
    assert response.status_code == 200, response.text
    assert response.json()["applied"] == 2

    db.expire_all()
    for lead in stale:
        row = db.get(CrmLead, lead["id"])
        assert row.assigned_sr_id == planned[lead["id"]]
        assert row.assigned_sr_id != people["a"].id
        history = db.scalars(
            select(CrmLeadAssignment).where(
                CrmLeadAssignment.lead_id == lead["id"],
                CrmLeadAssignment.assignment_type == "rebalance",
            )
        ).all()
        assert len(history) == 1
        assert history[0].from_user_id == people["a"].id
        assert history[0].to_user_id == planned[lead["id"]]

    audit = db.scalars(select(AuditLog).where(AuditLog.action == "rebalance")).all()
    assert len(audit) == 1
    assert audit[0].new_values["applied"] == 2

    notifications = db.scalars(select(Notification)).all()
    assert any(item.user_id == people["a"].id and "moved from your list" in item.message for item in notifications)
    assert any(item.user_id in set(planned.values()) and "moved to you" in item.message for item in notifications)

    again = client.post(
        f"{API}/workload/rebalance", headers=people["admin"], json=payload
    ).json()
    assert again["applied"] == 0


def test_rebalance_requires_admin_or_team_leader(client, db):
    people = _setup(client, db)
    payload = {"user_ids": [people["a"].id]}
    denied = client.post(
        f"{API}/workload/rebalance/preview", headers=people["a_headers"], json=payload
    )
    assert denied.status_code == 403
    denied_apply = client.post(
        f"{API}/workload/rebalance", headers=people["a_headers"], json=payload
    )
    assert denied_apply.status_code == 403
    allowed = client.post(
        f"{API}/workload/rebalance/preview", headers=people["tl_headers"], json=payload
    )
    assert allowed.status_code == 200

    forbidden_scope = client.post(
        f"{API}/workload/rebalance/preview",
        headers=people["tl_headers"],
        json={"user_ids": ["not-in-team"]},
    )
    assert forbidden_scope.status_code == 403


def test_least_loaded_assignment_prefers_the_person_with_fewest_upcoming(client, db):
    people = _setup(client, db)
    _put_setting(
        client,
        people["admin"],
        "facebook_eligible_user_ids",
        [people["a"].id, people["b"].id],
    )
    _put_setting(client, people["admin"], "workload_auto_assign_enabled", True)
    now = local_now(db)
    for index in range(2):
        lead = _create_lead(
            client,
            people["admin"],
            name=f"Assigned {index}",
            mobile=f"0171234900{index}",
            assigned_sr_id=people["a"].id,
        )
        _set_lead(db, lead["id"], next_activity_at=now + timedelta(days=1))

    assert workload_auto_assign(db) is True
    pick = pick_least_loaded_user(db)
    assert pick is not None
    assert pick["user_id"] == people["b"].id
    assert pick["upcoming"] == 0
