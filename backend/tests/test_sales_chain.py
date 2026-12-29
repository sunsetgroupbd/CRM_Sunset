"""People screen and the G.L > C.O > T.L > Employee chain that replaced hand-made teams."""

from sqlalchemy import select

from app.models import CrmTeam, CrmTeamMember, Employee, User
from tests.conftest import auth_headers, login

API = "/api/v1"


def _role_id(client, headers, slug):
    roles = client.get(f"{API}/roles", headers=headers, params={"page_size": 100}).json()
    rows = roles["items"] if isinstance(roles, dict) else roles
    return next(row["id"] for row in rows if row["slug"] == slug)


def _person(client, headers, name, level="employee", role="sales_executive", **links):
    index = abs(hash(name)) % 10_000_000
    body = {
        "full_name": name,
        "phone": f"017{index:08d}",
        "email": f"{name.lower().replace(' ', '.')}@example.com",
        "level": level,
        "role_id": _role_id(client, headers, role) if role else None,
        "password": "ChainPass2026",
        **links,
    }
    response = client.post(f"{API}/people", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _token(client, person):
    response = client.post(f"{API}/auth/login", json={"job_id": person["job_id"], "password": "ChainPass2026"})
    assert response.status_code == 200, response.text
    return auth_headers(response.json())


def _lead(client, headers, name, mobile, owner):
    response = client.post(
        f"{API}/crm/leads", headers=headers, json={"name": name, "mobile": mobile, "assigned_sr_id": owner["user_id"]}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _visible(client, headers):
    return {row["id"] for row in client.get(f"{API}/crm/leads", headers=headers, params={"page_size": 100}).json()["items"]}


def test_chain_links_are_optional_and_follow_the_levels(client, db):
    admin = auth_headers(login(client))
    gl = _person(client, admin, "Gina Group", "gl")
    co = _person(client, admin, "Cole Coord", "co", gl_employee_id=gl["id"])
    tl = _person(client, admin, "Tara Team", "tl", co_employee_id=co["id"])
    # An employee may name only a C.O and leave G.L and T.L empty.
    only_co = _person(client, admin, "Omar Only", co_employee_id=co["id"])
    assert (only_co["gl_employee_id"], only_co["co_employee_id"], only_co["tl_employee_id"]) == (None, co["id"], None)
    assert only_co["co_name"] == "Cole Coord" and only_co["level_label"] == "Employee"
    # And nobody at all.
    loose = _person(client, admin, "Lena Loose")
    assert loose["gl_employee_id"] is None and loose["tl_employee_id"] is None

    def bad(**body):
        response = client.post(
            f"{API}/people", headers=admin,
            json={"full_name": "Bad Person", "phone": "01799999999", "role_id": None, **body},
        )
        assert response.status_code == 422, response.text
        return response.json()["detail"]

    assert "cannot have a T.L" in bad(level="co", tl_employee_id=tl["id"])
    assert "cannot have" in bad(level="gl", co_employee_id=co["id"])
    assert "is not a T.L" in bad(level="employee", tl_employee_id=co["id"])
    bad(level="boss")

    chain = client.get(f"{API}/people/chain", headers=admin).json()
    assert {row["id"]: row["level"] for row in chain} == {gl["id"]: "gl", co["id"]: "co", tl["id"]: "tl"}
    assert next(row for row in chain if row["id"] == tl["id"])["co_employee_id"] == co["id"]

    # A person without a role has no sign-in account.
    no_login = client.post(
        f"{API}/people", headers=admin, json={"full_name": "No Login", "phone": "01788888888", "level": "employee"}
    )
    assert no_login.status_code == 201, no_login.text
    assert no_login.json()["user_id"] is None


def test_leaders_see_everyone_below_them(client, db):
    admin = auth_headers(login(client))
    gl = _person(client, admin, "Gary Group", "gl")
    co = _person(client, admin, "Cathy Coord", "co", gl_employee_id=gl["id"])
    tl = _person(client, admin, "Tom Team", "tl", co_employee_id=co["id"])
    # Names only the T.L: the C.O and G.L above still see this person's leads.
    emp = _person(client, admin, "Eddie Emp", tl_employee_id=tl["id"])
    other = _person(client, admin, "Olga Other")

    emp_lead = _lead(client, admin, "Emp Lead", "01810000001", emp)
    tl_lead = _lead(client, admin, "TL Lead", "01810000002", tl)
    other_lead = _lead(client, admin, "Other Lead", "01810000003", other)

    assert _visible(client, _token(client, emp)) == {emp_lead}
    assert _visible(client, _token(client, tl)) == {emp_lead, tl_lead}
    assert _visible(client, _token(client, co)) == {emp_lead, tl_lead}
    assert _visible(client, _token(client, gl)) == {emp_lead, tl_lead}
    assert other_lead not in _visible(client, _token(client, gl))

    # Leaders may reassign; a plain employee may not.
    assert client.get(f"{API}/crm/me/scope", headers=_token(client, gl)).json()["can_reassign"] is True
    assert client.get(f"{API}/crm/me/scope", headers=_token(client, emp)).json()["can_reassign"] is False

    # The lead is tagged with the nearest group (the T.L's), and the G.L's group filter still finds it.
    detail = client.get(f"{API}/crm/leads/{emp_lead}", headers=admin).json()
    assert detail["team_name"] == "Tom Team (T.L)"
    gl_team = db.scalar(select(CrmTeam.id).where(CrmTeam.leader_user_id == gl["user_id"]))
    filtered = client.get(f"{API}/crm/leads", headers=admin, params={"team_id": gl_team}).json()["items"]
    assert {row["id"] for row in filtered} == {emp_lead, tl_lead}


def test_level_change_and_deactivation_clear_links_and_groups(client, db):
    admin = auth_headers(login(client))
    tl = _person(client, admin, "Tina Lead", "tl")
    emp = _person(client, admin, "Evan Below", tl_employee_id=tl["id"])
    team_id = db.scalar(select(CrmTeam.id).where(CrmTeam.leader_user_id == tl["user_id"], CrmTeam.is_active.is_(True)))
    assert team_id

    body = {
        "full_name": tl["full_name"],
        "phone": tl["phone"],
        "email": tl["email"],
        "employee_code": tl["job_id"],
        "level": "employee",
        "role_id": tl["role_id"],
        "status": "active",
    }
    changed = client.put(f"{API}/people/{tl['id']}", headers=admin, json=body)
    assert changed.status_code == 200, changed.text
    db.expire_all()
    assert db.get(Employee, emp["id"]).tl_employee_id is None
    team = db.get(CrmTeam, team_id)
    assert team.is_active is False
    assert db.scalar(select(CrmTeamMember.id).where(CrmTeamMember.team_id == team_id)) is None

    # Back to T.L, then deactivate: the link to them is dropped and their sign-in ends.
    client.put(f"{API}/people/{tl['id']}", headers=admin, json={**body, "level": "tl"})
    client.put(
        f"{API}/people/{emp['id']}", headers=admin,
        json={"full_name": emp["full_name"], "phone": emp["phone"], "email": emp["email"], "level": "employee",
              "tl_employee_id": tl["id"], "role_id": emp["role_id"]},
    )
    assert client.delete(f"{API}/people/{tl['id']}", headers=admin).status_code == 200
    db.expire_all()
    assert db.get(Employee, emp["id"]).tl_employee_id is None
    assert db.get(User, tl["user_id"]).status == "inactive"
    refused = client.post(f"{API}/auth/login", json={"job_id": tl["job_id"], "password": "ChainPass2026"})
    assert refused.status_code in (401, 403)


def test_assign_board_moves_people_and_their_team_follows(client, db):
    admin = auth_headers(login(client))
    gl1 = _person(client, admin, "Glen One", "gl")
    gl2 = _person(client, admin, "Gwen Two", "gl")
    co1 = _person(client, admin, "Cody One", "co", gl_employee_id=gl1["id"])
    co2 = _person(client, admin, "Cara Two", "co", gl_employee_id=gl2["id"])
    tl = _person(client, admin, "Toby Lead", "tl", co_employee_id=co1["id"], gl_employee_id=gl1["id"])
    emp = _person(client, admin, "Ella Emp", role=None)

    board = {row["id"]: row for row in client.get(f"{API}/people/board", headers=admin).json()}
    assert board[emp["id"]]["has_login"] is False and board[tl["id"]]["has_login"] is True
    assert all(row["level"] != "admin" for row in board.values())

    def move(person, **links):
        return client.put(f"{API}/people/{person['id']}/chain", headers=admin, json=links)

    # Drop the employee on the T.L: T.L plus the T.L's C.O and G.L.
    ok = move(emp, tl_employee_id=tl["id"], co_employee_id=co1["id"], gl_employee_id=gl1["id"])
    assert ok.status_code == 200, ok.text
    # Move the T.L under the other C.O: the employee follows.
    moved = move(tl, co_employee_id=co2["id"], gl_employee_id=gl2["id"])
    assert moved.status_code == 200 and moved.json()["moved_below"] == 1
    db.expire_all()
    row = db.get(Employee, emp["id"])
    assert (row.tl_employee_id, row.co_employee_id, row.gl_employee_id) == (tl["id"], co2["id"], gl2["id"])
    # Move the C.O to the first G.L: the T.L and the employee follow.
    assert move(co2, gl_employee_id=gl1["id"]).json()["moved_below"] == 2
    db.expire_all()
    assert db.get(Employee, emp["id"]).gl_employee_id == gl1["id"]
    assert db.get(Employee, tl["id"]).gl_employee_id == gl1["id"]

    # A leader can only go under someone above their level.
    assert move(tl, co_employee_id=emp["id"]).status_code == 422
    assert move(co1, tl_employee_id=tl["id"]).status_code == 422
    # Clearing every link takes them off the tree; the people below keep their T.L.
    assert move(tl).status_code == 200
    db.expire_all()
    assert db.get(Employee, emp["id"]).tl_employee_id == tl["id"]
    assert db.get(Employee, emp["id"]).co_employee_id is None


def test_people_form_rules(client, db):
    admin = auth_headers(login(client))
    person = _person(client, admin, "Rita Rules")
    base = {"full_name": "Rita Rules", "phone": person["phone"], "email": person["email"], "level": "employee"}
    # Someone with a sign-in must keep a role.
    response = client.put(f"{API}/people/{person['id']}", headers=admin, json={**base, "role_id": None})
    assert response.status_code == 422 and response.json()["code"] == "role_required"
    # A sign-in needs an email, and a password while CRM passwords are on.
    no_email = client.post(
        f"{API}/people", headers=admin,
        json={"full_name": "No Mail", "phone": "01766666666", "role_id": person["role_id"], "password": "ChainPass2026"},
    )
    assert no_email.status_code == 422 and no_email.json()["code"] == "email_required"
    no_password = client.post(
        f"{API}/people", headers=admin,
        json={"full_name": "No Pass", "phone": "01755555555", "email": "nopass@example.com", "role_id": person["role_id"]},
    )
    assert no_password.status_code == 422 and no_password.json()["code"] == "password_required"
    # Name and email changes reach the sign-in account.
    renamed = client.put(
        f"{API}/people/{person['id']}", headers=admin,
        json={**base, "full_name": "Rita Renamed", "email": "rita.new@example.com", "role_id": person["role_id"]},
    )
    assert renamed.status_code == 200, renamed.text
    db.expire_all()
    account = db.get(User, person["user_id"])
    assert (account.name, account.email) == ("Rita Renamed", "rita.new@example.com")
    # The admin cannot deactivate themselves here either.
    me = db.scalar(select(User).where(User.email == "admin@example.com"))
    assert client.delete(f"{API}/people/{me.employee_id}", headers=admin).status_code == 422
    # Listing finds people by Job ID and level.
    listed = client.get(f"{API}/people", headers=admin, params={"search": person["job_id"]}).json()
    assert [row["id"] for row in listed["items"]] == [person["id"]]
    assert client.get(f"{API}/people", headers=admin, params={"level": "admin"}).json()["items"][0]["level"] == "admin"
