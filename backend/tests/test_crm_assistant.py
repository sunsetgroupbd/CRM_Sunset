"""Staff assistant: off without a key, and its tools never leave the user's lead scope."""

import json
from types import SimpleNamespace

from app.core.config import settings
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
    assert response.json() == {"reply": "Done"}

    results = sent[1]["messages"][-1]["content"]
    search, detail, counts, follow, bad = results
    assert [row["lead_code"] for row in json.loads(search["content"])["leads"]] == [own["lead_code"]]
    assert json.loads(detail["content"]) == {"found": False}
    assert json.loads(counts["content"])["total"] == 1
    assert json.loads(follow["content"])["total"] == 0
    assert bad["is_error"] is True
    assert "Bot Hidden" not in json.dumps(results)

    assert client.post(CHAT, headers=headers, json=QUESTION).status_code == 429
