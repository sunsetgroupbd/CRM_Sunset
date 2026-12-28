"""Sign-in against Supabase, with a fake Supabase lookup (no network)."""

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.security import hash_password
from app.models import Employee, User
from app.seed import seed
from app.services import supabase_auth
from tests.conftest import auth_headers, create_user_with_permissions, job_id_for

PASSWORD = "Supabase-Pass-1"


def _account(job_id: str, email: str, *, active: bool = True, name: str = "Rahim Uddin") -> supabase_auth.SupabaseAccount:
    return supabase_auth.SupabaseAccount(
        job_id=job_id,
        full_name=name,
        email=email,
        phone="01700000000",
        password_hash=hash_password(PASSWORD),
        active=active,
    )


@pytest.fixture()
def fake_supabase(monkeypatch):
    accounts: dict[str, supabase_auth.SupabaseAccount] = {}
    state = {"down": False, "calls": 0}

    def find_account(job_id: str):
        state["calls"] += 1
        if state["down"]:
            raise supabase_auth.SupabaseUnavailable("down")
        return accounts.get((job_id or "").strip().upper())

    monkeypatch.setattr(settings, "supabase_db_url", "postgresql://fake")
    monkeypatch.setattr(supabase_auth, "find_account", find_account)

    def add(account: supabase_auth.SupabaseAccount):
        accounts[account.job_id.upper()] = account

    return add, state


def _login(client, job_id: str, password: str = PASSWORD):
    return client.post("/api/v1/auth/login", json={"job_id": job_id, "password": password})


def test_existing_crm_user_signs_in_with_supabase_password_only(client, db, fake_supabase):
    add, _ = fake_supabase
    create_user_with_permissions(db, "sr@example.com", "Sales Rep", {"crm": (False, True, True, False)})
    job_id = job_id_for("sr@example.com")
    add(_account(job_id, "sr@example.com"))

    ok = _login(client, job_id.lower())
    assert ok.status_code == 200, ok.text
    me = client.get("/api/v1/auth/me", headers=auth_headers(ok.json())).json()
    assert me["email"] == "sr@example.com"
    assert me["role_name"] == "Role sr"  # role comes from the CRM, not Supabase

    # The CRM's own password no longer works.
    assert _login(client, job_id, "TestPass123").status_code == 401


def test_unknown_job_id_and_wrong_password_are_refused(client, fake_supabase):
    add, _ = fake_supabase
    add(_account("20260001", "new@example.com"))
    assert _login(client, "20260001", "wrong").status_code == 401
    assert _login(client, "99999999").json()["code"] == "invalid_credentials"
    # ADMIN has no Supabase login, so its CRM password is refused too.
    assert _login(client, "ADMIN", "AdminDemo2026").status_code == 401


def test_first_sign_in_creates_customer_representative(client, db, fake_supabase):
    add, _ = fake_supabase
    add(_account("20260007", "Karim@Example.com", name="Karim Ahmed"))

    response = _login(client, "20260007")
    assert response.status_code == 200, response.text
    user = response.json()["user"]
    assert user["email"] == "karim@example.com"
    assert user["role_name"] == "Customer Representative"

    created = db.scalar(select(User).where(User.email == "karim@example.com"))
    assert created.employee.employee_code == "20260007"
    assert created.employee.phone == "01700000000"
    # Second sign-in reuses the same account.
    assert _login(client, "20260007").status_code == 200
    db.expire_all()
    assert len(db.scalars(select(User).where(User.email == "karim@example.com")).all()) == 1


def test_first_sign_in_links_existing_employee(client, db, fake_supabase):
    add, _ = fake_supabase
    employee = Employee(employee_code="20260008", full_name="Existing Staff", status="active")
    db.add(employee)
    db.commit()
    add(_account("20260008", "staff8@example.com"))

    assert _login(client, "20260008").status_code == 200
    db.expire_all()
    user = db.scalar(select(User).where(User.email == "staff8@example.com"))
    assert user.employee_id == employee.id


def test_email_used_by_another_crm_user_is_refused(client, fake_supabase):
    add, _ = fake_supabase
    add(_account("20260009", "admin@example.com"))
    response = _login(client, "20260009")
    assert response.status_code == 409
    assert response.json()["code"] == "email_in_use"


def test_inactive_in_supabase_or_crm_is_refused(client, db, fake_supabase):
    add, _ = fake_supabase
    add(_account("20260010", "off@example.com", active=False))
    assert _login(client, "20260010").status_code == 403

    user = create_user_with_permissions(db, "crmoff@example.com", "CRM Off", {"crm": (False, True, False, False)})
    job_id = job_id_for("crmoff@example.com")
    add(_account(job_id, "crmoff@example.com"))
    user.status = "inactive"
    db.commit()
    assert _login(client, job_id).status_code == 403


def test_supabase_down_refuses_sign_in(client, fake_supabase):
    add, state = fake_supabase
    add(_account("20260011", "down@example.com"))
    state["down"] = True
    response = _login(client, "20260011")
    assert response.status_code == 503
    assert response.json()["code"] == "auth_unavailable"


def test_lockout_still_applies(client, db, fake_supabase):
    add, state = fake_supabase
    create_user_with_permissions(db, "lock@example.com", "Lock User", {"crm": (False, True, False, False)})
    job_id = job_id_for("lock@example.com")
    add(_account(job_id, "lock@example.com"))
    for _ in range(5):
        assert _login(client, job_id, "wrong").status_code in (401, 429)
    calls = state["calls"]
    locked = _login(client, job_id)
    assert locked.status_code == 429
    assert state["calls"] == calls  # a locked account does not reach Supabase


def test_password_reset_is_off_with_supabase(client, fake_supabase):
    response = client.post("/api/v1/auth/forgot-password", json={"email": "admin@example.com"})
    assert response.status_code == 400
    assert response.json()["code"] == "password_managed_in_supabase"


def test_seed_moves_default_admin_job_id(db, monkeypatch):
    monkeypatch.setattr(settings, "admin_job_id", "10000001")
    seed(db)
    admin = db.scalar(select(User).where(User.email == "admin@example.com"))
    assert admin.employee.employee_code == "10000001"
    # Running again changes nothing.
    seed(db)
    db.refresh(admin)
    assert admin.employee.employee_code == "10000001"


def test_clean_url_drops_pgbouncer_hint():
    url = supabase_auth._clean_url("postgresql://u:p%40x@host:6543/postgres?pgbouncer=true")
    assert url == "postgresql+psycopg2://u:p%40x@host:6543/postgres"


def test_first_sign_in_maps_supabase_role(client, fake_supabase):
    add, _ = fake_supabase
    leader = _account("20260012", "tl@example.com")
    leader.role = "TL"
    add(leader)
    response = _login(client, "20260012")
    assert response.status_code == 200, response.text
    assert response.json()["user"]["role_name"] == "Team Leader"


def test_first_sign_in_sets_designation_from_supabase_role_once(client, db, fake_supabase):
    from app.models import CrmTeam

    add, _ = fake_supabase
    for job_id, email, role in (("20260013", "co13@example.com", "CO"), ("20260014", "gl14@example.com", "GL")):
        account = _account(job_id, email)
        account.role = role
        add(account)
        assert _login(client, job_id).status_code == 200
    # An employee whose designation was already set keeps it.
    db.add(Employee(employee_code="20260015", full_name="Set Before", status="active", level="tl"))
    db.commit()
    kept = _account("20260015", "set15@example.com")
    kept.role = "EMPLOYEE"
    add(kept)
    assert _login(client, "20260015").status_code == 200

    db.expire_all()
    levels = {
        row.employee_code: row.level
        for row in db.scalars(select(Employee).where(Employee.employee_code.in_(["20260013", "20260014", "20260015"])))
    }
    assert levels == {"20260013": "co", "20260014": "gl", "20260015": "tl"}
    # Each leader gets their group straight away.
    leader = db.scalar(select(User).where(User.email == "co13@example.com"))
    assert db.scalar(select(CrmTeam.is_active).where(CrmTeam.leader_user_id == leader.id)) is True


def _import_accounts():
    accounts = []
    for job_id, email, role in [
        ("20260020", "a20@example.com", "ADMIN"),
        ("20260021", "a21@example.com", "TL"),
        ("20260022", "a22@example.com", "CO"),
        ("20260023", "a23@example.com", "EMPLOYEE"),
        ("20260024", "a24@example.com", "CR"),
        ("20260025", "admin@example.com", "EMPLOYEE"),  # email clash with the CRM admin
        ("20260026", "a22@example.com", "EMPLOYEE"),  # same email twice in Supabase
        ("10000001", "owner@example.com", "ADMIN"),  # the admin's own Job ID
    ]:
        account = _account(job_id, email)
        account.role = role
        accounts.append(account)
    return accounts


def test_import_command_dry_run_then_apply(db, monkeypatch, capsys):
    from app import supabase_import

    monkeypatch.setattr(settings, "supabase_db_url", "postgresql://fake")
    monkeypatch.setattr(settings, "admin_job_id", "10000001")
    monkeypatch.setattr(supabase_auth, "list_accounts", _import_accounts)
    users_before = len(db.scalars(select(User)).all())

    assert supabase_import.main([]) == 0
    out = capsys.readouterr().out
    assert "Would add 5 user(s)" in out
    assert "Skipped 10000001: the admin's Job ID" in out
    assert "Skipped 20260025" in out and "Skipped 20260026" in out
    db.expire_all()
    assert len(db.scalars(select(User)).all()) == users_before  # dry run wrote nothing

    assert supabase_import.main(["--apply"]) == 0
    assert "Added 5 user(s)" in capsys.readouterr().out
    db.expire_all()
    roles = {
        user.employee.employee_code: user.role.slug
        for user in db.scalars(select(User)).all()
        if user.employee and user.employee.employee_code.startswith("2026002")
    }
    assert roles == {
        "20260020": "admin",
        "20260021": "team_leader",
        "20260022": "sales_executive",
        "20260023": "sales_executive",
        "20260024": "customer_representative",
    }

    # Running again adds nothing and keeps roles changed in the CRM.
    changed = db.scalar(select(User).where(User.email == "a23@example.com"))
    changed.role_id = db.scalar(select(User).where(User.email == "a21@example.com")).role_id
    db.commit()
    assert supabase_import.main(["--apply"]) == 0
    assert "Added 0 user(s)" in capsys.readouterr().out
    db.expire_all()
    assert db.scalar(select(User).where(User.email == "a23@example.com")).role.slug == "team_leader"


def test_import_command_without_supabase(capsys):
    from app import supabase_import

    assert supabase_import.main([]) == 1
    assert "SUPABASE_DB_URL is not set" in capsys.readouterr().out
