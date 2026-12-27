"""Data analytics: numbers, scope and insights."""

from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from app.api.v1.crm.analytics import _buckets, _group_in, _money
from app.core.clock import local_today
from app.models import CrmCallLog, CrmLead, CrmLeadSource, CrmVisit, CrmVisitStatus
from tests.conftest import auth_headers, create_user_with_permissions, login

URL = "/api/v1/crm/analytics"
SE_PERMS = {"crm": (False, True, True, False), "crm_reports": (False, True, False, False)}


def test_helpers():
    assert _group_in(1234567) == "12,34,567" and _group_in(999) == "999"
    assert _money(150000) == "Tk 1.5 lakh" and _money(25_000_000) == "Tk 2.50 crore"
    assert _buckets(date(2026, 1, 1), date(2026, 1, 10))[0] == "day"
    assert _buckets(date(2026, 1, 1), date(2026, 4, 1))[0] == "week"
    unit, spans = _buckets(date(2026, 1, 15), date(2026, 12, 31))
    assert unit == "month" and spans[0][0] == date(2026, 1, 15) and spans[-1][1] == date(2026, 12, 31)


def _lead(client, headers, name, mobile, **extra):
    response = client.post("/api/v1/crm/leads", headers=headers, json={"name": name, "mobile": mobile, **extra})
    assert response.status_code == 201, response.text
    return response.json()


def test_analytics_numbers_scope_and_insights(client, db):
    admin = auth_headers(login(client))
    se = create_user_with_permissions(db, "se@example.com", "Sales One", SE_PERMS)
    other = create_user_with_permissions(db, "other@example.com", "Sales Two", SE_PERMS)
    referral = db.scalar(select(CrmLeadSource).where(CrmLeadSource.name == "Referral"))
    facebook = db.scalar(select(CrmLeadSource).where(CrmLeadSource.name == "Facebook"))
    today = local_today(db)

    mine = [
        _lead(client, admin, f"Mine {i}", f"0171100000{i}", assigned_sr_id=se.id,
              lead_source_id=(referral if i < 2 else facebook).id)
        for i in range(4)
    ]
    theirs = _lead(client, admin, "Theirs", "01722000000", assigned_sr_id=other.id, lead_source_id=facebook.id)

    sold = db.get(CrmLead, mine[0]["id"])
    sold.sold_at, sold.sold_date, sold.sold_amount, sold.status = datetime.utcnow(), today, Decimal("1500000"), "converted"
    junk = db.get(CrmLead, mine[3]["id"])
    junk.status, junk.junk_reason = "junk", "Wrong number"
    other_sale = db.get(CrmLead, theirs["id"])
    other_sale.sold_at, other_sale.sold_date, other_sale.sold_amount = datetime.utcnow(), today, Decimal("900000")
    now = datetime.utcnow()
    db.add_all([
        CrmCallLog(lead_id=mine[1]["id"], user_id=se.id, call_type="outgoing", duration_seconds=60, call_time=now - timedelta(hours=1)),
        CrmCallLog(lead_id=mine[2]["id"], user_id=se.id, call_type="missed", duration_seconds=0, call_time=now - timedelta(hours=2)),
        CrmCallLog(lead_id=theirs["id"], user_id=other.id, call_type="outgoing", duration_seconds=30, call_time=now),
    ])
    visited = db.scalar(select(CrmVisitStatus).where(CrmVisitStatus.name == "Visited"))
    db.add(CrmVisit(lead_id=mine[0]["id"], visit_date=today, assigned_user_id=se.id, visit_status_id=visited.id))
    db.commit()

    data = client.get(URL, headers=admin, params={"date_from": (today - timedelta(days=6)).isoformat()}).json()
    k = data["kpis"]
    assert (k["new_leads"], k["junk"], k["sold"], k["sales_value"]) == (5, 1, 2, 2_400_000.0)
    assert (k["calls"], k["connect_pct"], k["visits_done"]) == (3, 66.7, 1)
    assert k["conversion_pct"] == 50.0  # 2 of 4 live leads sold
    assert k["median_response_hours"] is not None
    assert sum(data["trend"]["leads"]) == 5 and data["trend"]["unit"] == "day"
    by_source = {row["source"]: row for row in data["sources"]}
    assert by_source["Referral"]["conversion_pct"] == 50.0 and by_source["Facebook"]["junk"] == 1
    assert data["pipeline"]["open"] == 3  # 4 active leads minus the converted one
    assert data["demand"]["junk_reasons"] == [{"label": "Wrong number", "value": 1}]
    assert data["visit_effect"]["with_visit"] == 1 and data["visit_effect"]["with_visit_pct"] == 100.0
    people = {row["name"]: row for row in data["people"]}
    assert people["Sales One"]["sales_value"] == 1_500_000.0 and people["Sales One"]["calls"] == 2
    assert sum(sum(day) for day in data["activity"]["heatmap"]["counts"]) == 3
    assert data["insights"] and all(item["tone"] in ("good", "bad", "info") for item in data["insights"])
    assert any("Top seller: Sales One" in item["text"] for item in data["insights"])

    # A salesperson sees only their own leads and calls.
    se_headers = auth_headers(login(client, "se@example.com", "TestPass123"))
    own = client.get(URL, headers=se_headers, params={"date_from": (today - timedelta(days=6)).isoformat()}).json()
    assert own["scope"]["code"] == "own"
    assert (own["kpis"]["new_leads"], own["kpis"]["sold"], own["kpis"]["calls"]) == (4, 1, 2)
    assert {row["name"] for row in own["people"]} == {"Sales One"}

    # Person filter for an admin.
    one = client.get(URL, headers=admin, params={"user_id": other.id, "date_from": (today - timedelta(days=6)).isoformat()}).json()
    assert (one["kpis"]["new_leads"], one["kpis"]["calls"]) == (1, 1)


def test_needs_reports_permission(client, db):
    create_user_with_permissions(db, "plain@example.com", "Plain", {"crm": (False, True, False, False)})
    headers = auth_headers(login(client, "plain@example.com", "TestPass123"))
    assert client.get(URL, headers=headers).status_code == 403
