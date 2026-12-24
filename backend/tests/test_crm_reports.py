"""Part E: dashboard and the 15 reports, checked against a small hand-counted dataset."""

from datetime import datetime, time, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.clock import local_now, local_today
from app.core.database import now_utc
from app.models import (
    CrmCallLog,
    CrmCommunicationStatus,
    CrmDealNegotiation,
    CrmLead,
    CrmLeadActivity,
    CrmLeadRequirement,
    CrmLeadSource,
    CrmLeadStage,
    CrmLeadStageHistory,
    CrmPriceRange,
    CrmProjectLookup,
    CrmTeam,
    CrmTeamMember,
    CrmVisit,
    CrmVisitStatus,
)
from app.api.v1.crm.reports.definitions import REPORTS
from tests.test_crm import _create_sales_user, _user_token, auth_headers, login

API = "/api/v1/crm"


@pytest.fixture()
def world(db):
    """10 live leads + 1 junk + 1 deleted, two sales executives, a team leader and a team."""
    today = local_today(db)
    now = local_now(db)
    stage = {row.name: row for row in db.scalars(select(CrmLeadStage)).all()}
    source = {row.name: row for row in db.scalars(select(CrmLeadSource)).all()}
    status = {row.name: row for row in db.scalars(select(CrmCommunicationStatus)).all()}
    visit_status = {row.name: row for row in db.scalars(select(CrmVisitStatus)).all()}

    se1 = _create_sales_user(db, "se1@example.com", "Sales One", slug="se1")
    se2 = _create_sales_user(db, "se2@example.com", "Sales Two", slug="se2")
    tl = _create_sales_user(db, "tl@example.com", "Team Lead", slug="tl")
    team = CrmTeam(name="Alpha", leader_user_id=tl.id)
    db.add(team)
    db.flush()
    db.add_all([CrmTeamMember(team_id=team.id, user_id=se1.id), CrmTeamMember(team_id=team.id, user_id=se2.id)])
    project = CrmProjectLookup(name="Tower A")
    price_range = CrmPriceRange(name="3-5 crore", min_amount=Decimal("3000000"), max_amount=Decimal("5000000"))
    db.add_all([project, price_range])
    db.flush()

    leads: dict[str, CrmLead] = {}

    def lead(key, sr, stage_name, source_name, *, team_id=team.id, lead_date=None, **extra):
        number = len(leads) + 1
        row = CrmLead(
            lead_code=f"LT{number:03d}",
            name=f"Lead {key}",
            mobile=f"0171000{number:04d}",
            lead_date=lead_date or today,
            lead_source_id=source[source_name].id,
            stage_id=stage[stage_name].id,
            assigned_sr_id=sr.id if sr else None,
            team_id=team_id,
            created_by=sr.id if sr else None,
            **extra,
        )
        db.add(row)
        db.flush()
        leads[key] = row
        return row

    lead("1", se1, "New Lead", "Facebook", lead_date=today - timedelta(days=60), last_activity_at=now)
    lead("2", se1, "Follow Up", "Facebook", last_activity_at=now, next_activity_at=now - timedelta(days=1),
         next_activity_type="follow_up", project_id=project.id)
    lead("3", se1, "Booking", "Personal", last_activity_at=now,
         next_activity_at=datetime.combine(today, time(23, 59)), next_activity_type="call")
    lead("4", se2, "Sold", "Facebook", last_activity_at=now, sold_at=now_utc(), sold_date=today,
         sold_amount=Decimal("5000000"))
    lead("5", se2, "New Lead", "Lead Fair", next_activity_at=datetime.combine(today + timedelta(days=1), time(10, 0)),
         next_activity_type="follow_up")
    lead("6", se2, "Token", "Personal", last_activity_at=now, next_activity_at=now - timedelta(minutes=1),
         next_activity_type="follow_up")
    lead("7", se1, "Not Interested", "Facebook", next_activity_at=now - timedelta(days=1), next_activity_type="call")
    lead("8", se1, "New Lead", "Facebook", status="junk", next_activity_at=now - timedelta(days=1),
         next_activity_type="follow_up")
    lead("9", se2, "Booking", "Personal", next_activity_at=datetime.combine(today + timedelta(days=1), time(11, 0)),
         next_activity_type="call")
    lead("10", se2, "Interested", "Referral", team_id=None, status="converted", converted_at=now_utc(),
         next_activity_at=now - timedelta(days=1), next_activity_type="follow_up")
    lead("11", se1, "New Lead", "Facebook", is_deleted=True)

    def history(key, *names):
        previous = None
        for name in names:
            db.add(
                CrmLeadStageHistory(
                    lead_id=leads[key].id,
                    from_stage_id=stage[previous].id if previous else None,
                    to_stage_id=stage[name].id,
                    reason="manual",
                )
            )
            previous = name

    history("7", "New Lead", "Follow Up", "Not Interested")  # went backwards
    history("9", "New Lead", "Booking")  # skipped stages

    def activity(key, user, kind, status_name, created=None, **extra):
        db.add(
            CrmLeadActivity(
                lead_id=leads[key].id,
                created_by=user.id,
                activity_type=kind,
                communication_status_id=status[status_name].id,
                comment=f"{kind} on {key}",
                created_at=created or now_utc(),
                **extra,
            )
        )

    activity("1", se1, "call", "Call Received")
    activity("2", se1, "follow_up", "Interested", listed_price=Decimal("500000"))
    activity("3", se1, "call", "Call Received")
    activity("4", se2, "call", "Call Not Received")
    activity("6", se2, "follow_up", "Interested", offered_price=Decimal("2000000"))
    activity("2", se1, "call", "Call Received", created=now_utc() - timedelta(days=10))
    activity("8", se1, "call", "Call Received")  # junk lead: never counted

    def visit(key, user, day, state, when=None):
        db.add(
            CrmVisit(
                lead_id=leads[key].id,
                assigned_user_id=user.id,
                visit_date=day,
                visit_time=when,
                visit_status_id=visit_status[state].id,
            )
        )

    visit("2", se1, today - timedelta(days=2), "Scheduled", "10:00")  # missed
    visit("3", se1, today + timedelta(days=1), "Scheduled", "10:00")  # next
    visit("6", se2, today, "Scheduled", "23:59")  # today, not missed yet
    visit("3", se1, today - timedelta(days=1), "Visited", "10:00")

    db.add(
        CrmDealNegotiation(
            lead_id=leads["3"].id,
            round_number=1,
            listed_price=Decimal("1200000"),
            client_offer=Decimal("900000"),
            counter_offer=Decimal("1100000"),
            final_price=Decimal("1000000"),
            status="approved",
            created_by=se1.id,
        )
    )
    db.add(
        CrmLeadRequirement(
            lead_id=leads["9"].id,
            price_range_id=price_range.id,
            property_type="Ready",
            size="1500 sqft",
            project_id=project.id,
            pricing_notes="Flexible on payment",
            created_by=se2.id,
        )
    )

    def call(user, lead_key, kind, seconds, when=None):
        db.add(
            CrmCallLog(
                lead_id=leads[lead_key].id if lead_key else None,
                user_id=user.id,
                phone="01711111111",
                call_type=kind,
                duration_seconds=seconds,
                call_time=when or now_utc(),
            )
        )

    call(se1, "1", "outgoing", 60)
    call(se1, "3", "incoming", 120)
    call(se2, "4", "outgoing", 30)
    call(se2, None, "outgoing", 90)
    call(se1, "8", "outgoing", 500)  # junk lead: excluded
    call(se1, "2", "missed", 0, when=now_utc() - timedelta(days=10))
    db.commit()
    return {"today": today, "se1": se1, "se2": se2, "tl": tl, "team": team, "leads": leads, "project": project, "db": db}


def _admin(client):
    return auth_headers(login(client))


def _report(client, headers, slug, **params):
    response = client.get(f"{API}/reports/{slug}", headers=headers, params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _row(report, key, value):
    return next(row for row in report["rows"] if row[key] == value)


def _col(report, label):
    return next(item["key"] for item in report["columns"] if item["label"] == label)


# --------------------------------------------------------------------------- #
def test_call_report_matrix_and_old_lead_regression(client, world):
    headers = _admin(client)
    today = world["today"].isoformat()
    data = _report(client, headers, "call", date_from=today, date_to=today)
    received, not_received, interested = (_col(data, name) for name in ("Call Received", "Call Not Received", "Interested"))
    one = _row(data, "user", "Sales One")
    two = _row(data, "user", "Sales Two")
    # Lead 1 was created 60 days ago but its call today must still be counted.
    assert (one[received], one[interested], one["total"]) == (2, 1, 3)
    assert (two[not_received], two[interested], two["total"]) == (1, 1, 2)
    assert data["totals"]["total"] == 5
    assert data["totals"][received] == 2
    # Row totals add up to the column totals.
    assert sum(row["total"] for row in data["rows"]) == data["totals"]["total"]
    # The junk lead's call is excluded unless asked for.
    with_junk = _report(client, headers, "call", date_from=today, date_to=today, include_junk="true")
    assert with_junk["totals"]["total"] == 6
    # All time also contains the 10-day-old call.
    assert _report(client, headers, "call")["totals"]["total"] == 6


def test_user_id_filter_is_honoured_everywhere(client, world):
    headers = _admin(client)
    se2 = world["se2"].id
    for slug in ("call", "user-wise", "user-activity", "team", "call-log"):
        data = _report(client, headers, slug, user_id=se2)
        names = {row.get("user") for row in data["rows"] if "user" in row}
        assert "Sales One" not in names, slug
    assert _report(client, headers, "call", user_id=se2)["totals"]["total"] == 2
    assert _report(client, headers, "call-log", user_id=se2)["totals"]["calls"] == 2
    assert _report(client, headers, "call-details", user_id=se2)["total"] == 2
    assert _report(client, headers, "missed", user_id=se2)["total"] == 1  # lead 6


def test_call_details_sorting_and_paging(client, world):
    headers = _admin(client)
    page1 = _report(client, headers, "call-details", page_size=10, sort="user", order="asc")
    assert page1["total"] == 6
    assert page1["rows"][0]["user"] == "Sales One"
    small = _report(client, headers, "call-details", page_size=10, page=2)
    assert small["rows"] == []
    # An unknown sort column falls back to the default instead of failing.
    assert _report(client, headers, "call-details", sort="password_hash")["total"] == 6


def test_user_wise_totals(client, world):
    headers = _admin(client)
    data = _report(client, headers, "user-wise")
    one = _row(data, "user", "Sales One")
    two = _row(data, "user", "Sales Two")
    assert (one["leads"], one["untouched"], one["calls"], one["follow_ups"], one["visits"]) == (4, 1, 3, 1, 3)
    assert (two["leads"], two["untouched"], two["calls"], two["follow_ups"], two["visits"]) == (5, 2, 1, 1, 1)
    assert (two["converted"], two["sold"]) == (1, 1)
    totals = data["totals"]
    assert totals["user"] == "Grand total"
    assert (totals["leads"], totals["untouched"], totals["calls"], totals["visits"]) == (9, 3, 4, 4)
    # Date filter: leads dated today only (lead 1 is 60 days old); activity filter is separate.
    today = world["today"].isoformat()
    ranged = _report(client, headers, "user-wise", date_from=today, date_to=today)
    assert _row(ranged, "user", "Sales One")["leads"] == 3
    assert _row(ranged, "user", "Sales One")["calls"] == 2  # today's calls on leads 1 and 3
    # Conversions and sales count by their own dates, even when the lead is older than the range.
    old = world["leads"]["1"]
    old.status = "converted"
    old.converted_at = now_utc()
    old.sold_at = now_utc()
    old.sold_date = world["today"]
    world["db"].commit()
    ranged = _report(client, headers, "user-wise", date_from=today, date_to=today)
    one = _row(ranged, "user", "Sales One")
    assert (one["leads"], one["converted"], one["sold"]) == (3, 1, 1)
    two = _row(ranged, "user", "Sales Two")
    assert (two["converted"], two["sold"]) == (1, 1)


def test_user_activity_by_user_and_by_day(client, world):
    headers = _admin(client)
    data = _report(client, headers, "user-activity")
    one = _row(data, "user", "Sales One")
    assert (one["follow_up"], one["call"], one["total"], one["leads_touched"]) == (1, 3, 4, 3)
    daily = _report(client, headers, "user-activity", group="day", date_from=world["today"].isoformat(), date_to=world["today"].isoformat())
    assert {row["date"] for row in daily["rows"]} == {world["today"].isoformat()}
    assert sum(row["total"] for row in daily["rows"]) == 5


def test_source_wise_totals_and_conversion(client, world):
    headers = _admin(client)
    data = _report(client, headers, "source-wise")
    assert data["totals"]["total"] == 9
    facebook = _row(data, "source", "Facebook")
    assert (facebook["total"], facebook["sold"], facebook["junk"], facebook["conversion"]) == (4, 1, 1, 25.0)
    referral = _row(data, "source", "Referral")
    assert (referral["total"], referral["converted"], referral["conversion"]) == (1, 1, 100.0)
    assert _row(data, "source", "Personal")["total"] == 3
    assert data["totals"]["conversion"] == pytest.approx(22.2)
    stage_total = sum(
        value for key, value in data["totals"].items() if key.startswith("stg_") and isinstance(value, (int, float))
    )
    assert stage_total == data["totals"]["total"]
    with_junk = _report(client, headers, "source-wise", include_junk="true")
    assert _row(with_junk, "source", "Facebook")["total"] == 5


def test_funnel_never_above_100_and_is_honest(client, world):
    headers = _admin(client)
    data = _report(client, headers, "funnel")
    rows = data["rows"]
    reached = [row["reached"] for row in rows]
    assert reached == sorted(reached, reverse=True)
    for row in rows:
        assert row["step_pct"] is None or row["step_pct"] <= 100
        assert row["overall_pct"] is None or row["overall_pct"] <= 100
    by_stage = {row["stage"]: row for row in rows}
    # Lead 9 jumped New Lead -> Booking and lead 4 became Sold without history.
    assert by_stage["Booking"]["reached"] == 3
    assert by_stage["Booking"]["recorded"] == 2
    assert by_stage["Booking"]["inferred"] == 1
    # Lead 7 went backwards (Follow Up -> Not Interested) but still reached Follow Up.
    assert by_stage["Follow Up"]["reached"] == 7
    assert by_stage["Follow Up"]["recorded"] == 2
    assert by_stage["Sold"]["reached"] == 1
    assert by_stage["Registration & Handover"]["reached"] == 0
    assert any(item["stage"] == "Not Interested" and item["current"] == 1 for item in data["outside"])
    assert [item["value"] for item in data["chart"]] == reached


def test_team_report(client, world):
    headers = _admin(client)
    data = _report(client, headers, "team")
    alpha = _row(data, "team", "Alpha")
    assert (alpha["members"], alpha["leads"], alpha["sold"], alpha["follow_ups"], alpha["calls"], alpha["visits"]) == (2, 8, 1, 2, 4, 4)
    assert alpha["conversion"] == 12.5
    none = _row(data, "team", "No team")
    assert (none["leads"], none["converted"], none["conversion"]) == (1, 1, 100.0)
    only = _report(client, headers, "team", team_id=world["team"].id)
    assert [row["team"] for row in only["rows"]] == ["Alpha"]


def test_sales_probability_expected_value(client, world):
    headers = _admin(client)
    data = _report(client, headers, "sales-probability")
    booking = _row(data, "stage", "Booking")
    assert (booking["leads"], booking["value"], booking["expected_value"]) == (2, 5_000_000, 4_000_000)
    assert _row(data, "stage", "Token")["expected_value"] == 1_400_000
    assert _row(data, "stage", "Follow Up")["expected_value"] == 150_000
    assert _row(data, "stage", "New Lead")["leads"] == 2
    assert data["totals"]["leads"] == 7
    assert data["totals"]["expected_value"] == 5_550_000
    assert "negotiation" in data["limits_note"]


def test_missed_report_counts_and_days(client, world):
    headers = _admin(client)
    data = _report(client, headers, "missed")
    assert data["total"] == 4
    assert data["summary"]["Missed visits"] == 1
    assert data["summary"]["Overdue follow-ups, calls and tasks"] == 3
    by_type = {}
    for row in data["rows"]:
        by_type.setdefault(row["type"], []).append(row["days"])
    assert by_type["visit"] == [2]
    assert sorted(by_type["follow_up"]) == [0, 1]
    assert by_type["call"] == [1]
    # Sorting by days overdue, most overdue first.
    ordered = _report(client, headers, "missed", sort="days", order="desc")
    assert [row["days"] for row in ordered["rows"]] == sorted((row["days"] for row in ordered["rows"]), reverse=True)
    assert ordered["rows"][0]["days"] == 2
    # The junk lead and the converted lead never show.
    assert all("Lead 8" not in row["lead"] and "Lead 10" not in row["lead"] for row in data["rows"])


def test_call_log_reports(client, world):
    headers = _admin(client)
    today = world["today"].isoformat()
    data = _report(client, headers, "call-log", date_from=today, date_to=today)
    one = _row(data, "user", "Sales One")
    two = _row(data, "user", "Sales Two")
    assert (one["calls"], one["outgoing"], one["incoming"], one["total_seconds"], one["avg_seconds"]) == (2, 1, 1, 180, 90)
    assert (two["calls"], two["total_seconds"], two["avg_seconds"]) == (2, 120, 60)
    assert data["totals"]["calls"] == 4
    assert _report(client, headers, "call-log")["totals"]["calls"] == 5  # includes the 10-day-old missed call
    details = _report(client, headers, "call-log-details", date_from=today, date_to=today)
    assert details["total"] == 4
    assert any(row["lead"] == "Not linked to a lead" for row in details["rows"])


def test_detail_reports_contents(client, world):
    headers = _admin(client)
    negotiation = _report(client, headers, "deal-negotiation")
    assert negotiation["total"] == 1
    row = negotiation["rows"][0]
    assert row["status"].startswith("Approved")
    assert row["discount"] == 16.7
    assert _report(client, headers, "deal-negotiation", status="rejected")["total"] == 0

    requirements = _report(client, headers, "requirements")
    assert requirements["total"] == 1
    assert requirements["rows"][0]["pricing_notes"] == "Flexible on payment"
    assert requirements["rows"][0]["project"] == "Tower A"

    interested = _report(client, headers, "interested-property")
    assert interested["total"] == 2  # lead 2 (lead project) and lead 9 (requirement project)
    assert {item["project"] for item in interested["rows"]} == {"Tower A"}
    assert "later phase" in interested["limits_note"]

    sale = _report(client, headers, "property-sale")
    none_row = _row(sale, "project", "No project")
    assert (none_row["token"], none_row["booking"], none_row["sold"], none_row["sold_amount"]) == (1, 1, 1, 5_000_000)
    assert none_row["pipeline_value"] == 1_000_000
    tower = _row(sale, "project", "Tower A")
    assert (tower["booking"], tower["property_type"]) == (1, "Ready")
    assert sale["totals"]["total"] == 4
    assert "later phase" in sale["limits_note"]


def test_scope_sales_executive_sees_only_own_numbers(client, world):
    headers = _user_token(client, "se1@example.com")
    today = world["today"].isoformat()
    call = _report(client, headers, "call", date_from=today, date_to=today)
    assert [row["user"] for row in call["rows"]] == ["Sales One"]
    assert call["totals"]["total"] == 3
    assert call["scope"] == "own"
    assert _report(client, headers, "user-wise")["totals"]["leads"] == 4
    assert _report(client, headers, "source-wise")["totals"]["total"] == 4
    assert _report(client, headers, "missed")["total"] == 3
    assert _report(client, headers, "call-log-details")["total"] == 3  # no lead-less calls of other users
    dash = client.get(f"{API}/dashboard", headers=headers).json()
    assert dash["scope"]["code"] == "own"
    # Leads 2, 3, 7 are live; lead 8 is junk; lead 1 is outside the 30 day window.
    assert (dash["totals"]["total"], dash["totals"]["junk"]) == (3, 1)
    assert dash["todos"]["follow_up"] == {"today": 0, "missed": 1, "next": 0}
    assert dash["todos"]["call"] == {"today": 1, "missed": 1, "next": 0}
    assert dash["todos"]["visit"] == {"today": 0, "missed": 1, "next": 1}


def test_scope_team_leader_sees_team(client, world):
    headers = _user_token(client, "tl@example.com")
    data = _report(client, headers, "user-wise")
    assert {row["user"] for row in data["rows"]} == {"Sales One", "Sales Two"}
    assert _report(client, headers, "call")["scope"] == "team"
    assert client.get(f"{API}/dashboard", headers=headers).json()["scope"]["code"] == "team"


def test_dashboard_counts_use_local_time(client, world):
    headers = _admin(client)
    today = world["today"]
    data = client.get(
        f"{API}/dashboard",
        headers=headers,
        params={"date_from": (today - timedelta(days=30)).isoformat(), "date_to": today.isoformat()},
    ).json()
    assert data["today"] == today.isoformat()
    assert data["scope"]["code"] == "all"
    assert data["totals"] == {"total": 8, "junk": 1, "sold": 1, "converted": 1}
    # Lead 6 was due one minute ago in company local time: today AND missed.
    assert data["todos"]["follow_up"] == {"today": 1, "missed": 2, "next": 1}
    assert data["todos"]["call"] == {"today": 1, "missed": 1, "next": 1}
    assert data["todos"]["visit"] == {"today": 1, "missed": 1, "next": 1}
    assert data["todos"]["untouched"] == 3  # leads 5, 7, 9 (lead 8 is junk, lead 10 converted)
    cards = {card["name"]: card["count"] for card in data["stage_cards"]}
    assert cards["Booking"] == 2 and cards["Sold"] == 1 and cards["New Lead"] == 1  # junk lead 8 not counted
    assert sum(item["count"] for item in data["sources"]) == 8
    assert data["funnel"]["stages"][0]["reached"] >= data["funnel"]["stages"][-1]["reached"]
    for step in data["funnel"]["stages"]:
        assert step["step_pct"] is None or step["step_pct"] <= 100
    days = {item["date"]: item for item in data["calendar"]["days"]}
    assert days[today.isoformat()]["visit"] >= 1
    assert data["top_performers"][0]["name"] == "Sales Two"  # sold + converted this month
    month = client.get(f"{API}/dashboard/calendar", headers=headers, params={"month": today.strftime("%Y-%m")}).json()
    assert month["month"] == today.strftime("%Y-%m")


@pytest.mark.parametrize("slug", list(REPORTS))
def test_every_report_runs_and_exports(client, world, slug):
    headers = _admin(client)
    data = _report(client, headers, slug)
    assert data["slug"] == slug
    assert data["columns"] and all({"key", "label", "type"} <= set(item) for item in data["columns"])
    assert data["scope_label"]
    xlsx = client.get(f"{API}/reports/{slug}/export", headers=headers, params={"format": "xlsx"})
    assert xlsx.status_code == 200, xlsx.text
    assert xlsx.headers["content-type"].startswith("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    assert xlsx.content[:2] == b"PK"
    pdf = client.get(f"{API}/reports/{slug}/export", headers=headers, params={"format": "pdf"})
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content[:4] == b"%PDF"


def test_unknown_report_export_and_format(client, world):
    headers = _admin(client)
    assert client.get(f"{API}/reports/nope", headers=headers).status_code == 404
    assert client.get(f"{API}/reports/nope/export", headers=headers).status_code == 404
    assert client.get(f"{API}/reports/call/export", headers=headers, params={"format": "doc"}).status_code == 422
    index = client.get(f"{API}/reports", headers=headers).json()
    assert len(index) == 15 and all(item["description"] for item in index)
