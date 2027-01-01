"""Staff assistant: off without a key, and its tools never leave the user's lead scope."""

import json
from types import SimpleNamespace

from sqlalchemy import select

from app.core.config import settings
from app.models import User
from app.services import assistant
from tests.conftest import auth_headers, create_user_with_permissions, login

CHAT = "/api/v1/crm/assistant/chat"
QUESTION = {"messages": [{"role": "user", "content": "Show my leads"}]}
CRM_EDIT = {"crm": (False, True, True, False)}


def _lead(client, headers, name, mobile, user_id):
    response = client.post(
        "/api/v1/crm/leads", headers=headers, json={"name": name, "mobile": mobile, "assigned_sr_id": user_id}
    )
    assert response.status_code == 201, response.text
    return response.json()["lead"] if "lead" in response.json() else response.json()


def test_not_connected_without_a_key(client, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_api_key", None)
    headers = auth_headers(login(client))
    assert client.get("/api/v1/crm/assistant/status", headers=headers).json() == {"configured": False}
    assert client.post(CHAT, headers=headers, json=QUESTION).status_code == 503


def test_tools_only_see_the_users_leads_and_daily_limit(client, db, monkeypatch):
    admin = auth_headers(login(client))
    mine = create_user_with_permissions(db, "bot.mine@example.com", "Bot Mine", CRM_EDIT)
    other = create_user_with_permissions(db, "bot.other@example.com", "Bot Other", CRM_EDIT)
    own = _lead(client, admin, "Bot Own", "01770000501", mine.id)
    hidden = _lead(client, admin, "Bot Hidden", "01770000502", other.id)

    sent = []
    calls = [
        ("search_leads", {}),
        ("get_lead", {"lead_code": hidden["lead_code"]}),
        ("count_leads", {"group_by": "executive"}),
        ("follow_ups", {"bucket": "overdue"}),
        ("search_leads", {"stage": "Nope"}),
    ]
    first = SimpleNamespace(
        stop_reason="tool_use",
        content=[SimpleNamespace(type="tool_use", id=f"t{i}", name=n, input=a) for i, (n, a) in enumerate(calls)],
    )
    last = SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text="Done")])
    replies = [first, last]

    class Fake:
        def with_options(self, **_):
            return self

        @property
        def beta(self):
            return SimpleNamespace(messages=SimpleNamespace(create=self.create))

        def create(self, **kwargs):
            sent.append(kwargs)
            return replies.pop(0)

    monkeypatch.setattr(settings, "anthropic_api_key", "test-key")
    monkeypatch.setattr(settings, "assistant_daily_limit", 1)
    monkeypatch.setattr(assistant, "_client", Fake)

    headers = auth_headers(login(client, mine.email, "TestPass123"))
    response = client.post(CHAT, headers=headers, json=QUESTION)
    assert response.status_code == 200, response.text
    assert response.json() == {"reply": "Done", "actions": []}

    results = sent[1]["messages"][-1]["content"]
    search, detail, counts, follow, bad = results
    assert [row["lead_code"] for row in json.loads(search["content"])["leads"]] == [own["lead_code"]]
    assert json.loads(detail["content"]) == {"found": False}
    assert json.loads(counts["content"])["total"] == 1
    assert json.loads(follow["content"])["total"] == 0
    assert bad["is_error"] is True
    assert "Bot Hidden" not in json.dumps(results)

    assert client.post(CHAT, headers=headers, json=QUESTION).status_code == 429


def test_actions_are_proposed_not_saved_and_confirm_uses_the_normal_endpoints(client, db):
    admin = auth_headers(login(client))
    mine = create_user_with_permissions(db, "act.mine@example.com", "Act Mine", CRM_EDIT)
    other = create_user_with_permissions(db, "act.other@example.com", "Act Other", CRM_EDIT)
    own = _lead(client, admin, "Act Own", "01770000511", mine.id)
    hidden = _lead(client, admin, "Act Hidden", "01770000512", other.id)
    code = own["lead_code"]
    url = f"/api/v1/crm/leads/{own['id']}"
    before = client.get(url, headers=admin).json()

    proposed = []

    def propose(name, args):
        return assistant.run_tool(db, mine, name, args, proposed)

    assert propose("add_note", {"lead_code": hidden["lead_code"], "note": "x"})[1] is True
    # No delete permission, and not a leader, so neither is offered.
    assert propose("junk_restore_delete", {"lead_code": code, "action": "delete"})[1] is True
    assert propose("assign_lead", {"lead_code": code, "person": "Act Other"})[1] is True
    assert propose("change_stage", {"lead_code": code, "stage": "Nope"})[1] is True
    assert proposed == []

    for name, args in [
        ("add_note", {"lead_code": code, "note": "Wants a corner plot"}),
        ("change_stage", {"lead_code": code, "stage": "potential"}),
        ("edit_lead", {"lead_code": code, "address": "Uttara"}),
        ("add_follow_up", {"lead_code": code, "communication_status": "Call Received", "comment": "Call again",
                           "next_type": "call", "next_at": "2099-01-01T11:00"}),
        ("create_lead", {"name": "Act New", "mobile": "01770000513"}),
    ]:
        assert propose(name, args)[1] is False, name
    assert client.get(url, headers=admin).json() == before  # nothing saved yet

    headers = auth_headers(login(client, mine.email, "TestPass123"))
    for action in proposed:
        response = client.request(action["method"], f"/api/v1{action['path']}", headers=headers, json=action["body"])
        assert response.status_code in (200, 201), (action["title"], response.text)
    after = client.get(url, headers=admin).json()
    assert after["stage_name"] == "Potential" and after["address"] == "Uttara" and after["name"] == "Act Own"
    assert after["assigned_sr_id"] == mine.id


def test_assign_junk_delete_sold_and_convert_proposals_match_their_endpoints(client, db):
    admin_headers = auth_headers(login(client))
    admin = db.get(User, client.get("/api/v1/auth/me", headers=admin_headers).json()["id"])
    seller = create_user_with_permissions(db, "act.seller@example.com", "Act Seller", CRM_EDIT)
    lead = _lead(client, admin_headers, "Act Admin Lead", "01770000521", seller.id)
    code = lead["lead_code"]

    for name, args in [
        ("assign_lead", {"lead_code": code, "person": "act seller", "role": "cr"}),
        ("junk_restore_delete", {"lead_code": code, "action": "junk", "reason": "Wrong number"}),
        ("junk_restore_delete", {"lead_code": code, "action": "restore"}),
        ("mark_sold", {"lead_code": code, "amount": 500000}),
        ("convert_to_customer", {"lead_code": code}),
        ("junk_restore_delete", {"lead_code": code, "action": "delete"}),
    ]:
        # Each is prepared and confirmed in turn, so it sees the lead as it is by then.
        db.expire_all()
        proposed = []
        content, is_error = assistant.run_tool(db, admin, name, args, proposed)
        assert not is_error, (name, content)
        action = proposed[0]
        response = client.request(action["method"], f"/api/v1{action['path']}", headers=admin_headers, json=action["body"])
        assert response.status_code in (200, 201), (action["title"], response.text)
    assert db.get(User, seller.id) is not None
