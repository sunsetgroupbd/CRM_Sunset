"""Adding a user also creates and links an employee record unless one is chosen."""

from sqlalchemy import select

from app.core.clock import local_today
from app.models import Employee, User
from tests.conftest import auth_headers, login
from tests.test_crm import _role_id

API = "/api/v1/users"


def _new_user(client, headers, db, email, **extra):
    return client.post(
        API,
        headers=headers,
        json={
            "name": f"{email.split('@')[0].title()} Person",
            "email": email,
            "password": "TestPass123",
            "role_id": _role_id(db, "sales_executive"),
            **extra,
        },
    )


def test_new_user_gets_an_employee_with_the_next_code(client, db):
    headers = auth_headers(login(client))
    year = local_today(db).year

    first = _new_user(client, headers, db, "first@example.com")
    second = _new_user(client, headers, db, "second@example.com")
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text

    db.expire_all()
    first_employee = db.get(Employee, first.json()["employee_id"])
    second_employee = db.get(Employee, second.json()["employee_id"])
    assert first_employee.full_name == "First Person"
    assert first_employee.email == "first@example.com"
    assert first_employee.employee_code == f"{year}0001"
    assert second_employee.employee_code == f"{year}0002"


def test_new_user_uses_the_given_employee_code(client, db):
    headers = auth_headers(login(client))
    created = _new_user(client, headers, db, "coded@example.com", employee_code=" EX-77 ")
    assert created.status_code == 201, created.text

    db.expire_all()
    assert db.get(Employee, created.json()["employee_id"]).employee_code == "EX-77"


def test_code_of_an_existing_free_employee_links_it(client, db):
    headers = auth_headers(login(client))
    employee = client.post(
        "/api/v1/employees",
        headers=headers,
        json={"employee_code": "20269999", "full_name": "Existing Staff", "phone": "01700000003"},
    )
    assert employee.status_code == 201, employee.text

    created = _new_user(client, headers, db, "existing@example.com", employee_code="20269999")
    assert created.status_code == 201, created.text
    assert created.json()["employee_id"] == employee.json()["id"]
    assert db.scalar(select(Employee).where(Employee.employee_code == "20269999")) is not None

    # The same employee cannot get a second active login.
    again = _new_user(client, headers, db, "again@example.com", employee_code="20269999")
    assert again.status_code == 409, again.text


def test_chosen_employee_is_linked_without_creating_another(client, db):
    headers = auth_headers(login(client))
    employee = client.post(
        "/api/v1/employees",
        headers=headers,
        json={"employee_code": "LINK-1", "full_name": "Chosen Staff", "phone": "01700000004"},
    )
    before = len(db.scalars(select(Employee)).all())

    created = _new_user(client, headers, db, "chosen@example.com", employee_id=employee.json()["id"])
    assert created.status_code == 201, created.text
    assert created.json()["employee_id"] == employee.json()["id"]
    db.expire_all()
    assert len(db.scalars(select(Employee)).all()) == before


def test_failed_user_create_leaves_no_employee_behind(client, db):
    headers = auth_headers(login(client))
    before = len(db.scalars(select(Employee)).all())
    duplicate = _new_user(client, headers, db, "admin@example.com", employee_code="ORPHAN-1")
    assert duplicate.status_code == 409, duplicate.text
    db.expire_all()
    assert len(db.scalars(select(Employee)).all()) == before
    assert db.scalar(select(Employee).where(Employee.employee_code == "ORPHAN-1")) is None


def test_editing_a_linked_user_keeps_the_link(client, db):
    headers = auth_headers(login(client))
    created = _new_user(client, headers, db, "edit@example.com").json()
    updated = client.put(
        f"{API}/{created['id']}",
        headers=headers,
        json={
            "name": "Edited Person",
            "email": "edit@example.com",
            "role_id": created["role_id"],
            "employee_id": created["employee_id"],
            "status": "active",
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["employee_id"] == created["employee_id"]
    db.expire_all()
    assert db.get(User, created["id"]).name == "Edited Person"


def test_seed_gives_admin_and_older_users_a_job_id(client, db):
    from app.core.security import hash_password
    from app.seed import seed

    admin = db.scalar(select(User).where(User.email == "admin@example.com"))
    assert admin.employee is not None and admin.employee.employee_code == "ADMIN"

    role = db.scalar(select(User.role_id).where(User.id == admin.id))
    older = User(name="Older User", email="older@example.com", password_hash=hash_password("TestPass123"), role_id=role)
    db.add(older)
    db.commit()
    assert older.employee_id is None

    seed(db)
    db.expire_all()
    older = db.get(User, older.id)
    assert older.employee is not None
    assert older.employee.full_name == "Older User"
    assert older.employee.employee_code == f"{local_today(db).year}0001"

    signed_in = client.post(
        "/api/v1/auth/login", json={"job_id": older.employee.employee_code, "password": "TestPass123"}
    )
    assert signed_in.status_code == 200, signed_in.text


def test_user_must_keep_a_linked_employee(client, db):
    headers = auth_headers(login(client))
    created = _new_user(client, headers, db, "keep@example.com").json()
    unlinked = client.put(
        f"{API}/{created['id']}",
        headers=headers,
        json={"name": "Keep Person", "email": "keep@example.com", "role_id": created["role_id"], "employee_id": None},
    )
    assert unlinked.status_code == 422
    assert unlinked.json()["code"] == "employee_required"
    assert created["job_id"]


def test_employee_experience_and_yearly_sales_targets(client, db):
    headers = auth_headers(login(client))
    base = {
        "employee_code": "20265555",
        "full_name": "Target Person",
        "phone": "01700000005",
        "total_experience_years": 8.5,
        "real_estate_experience_years": 4,
        "sales_targets": [
            {"year": 2025, "target_amount": 5000000, "collection_amount": 4200000},
            {"year": 2026, "target_amount": 8000000, "collection_amount": 1500000},
        ],
    }
    created = client.post("/api/v1/employees", headers=headers, json=base)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["total_experience_years"] == 8.5
    assert body["real_estate_experience_years"] == 4
    assert [row["year"] for row in body["sales_targets"]] == [2026, 2025]

    # Leaving sales_targets out keeps the rows; sending a list replaces them.
    kept = client.put(f"/api/v1/employees/{body['id']}", headers=headers, json={**base, "sales_targets": None})
    assert len(kept.json()["sales_targets"]) == 2
    replaced = client.put(
        f"/api/v1/employees/{body['id']}",
        headers=headers,
        json={**base, "sales_targets": [{"year": 2026, "target_amount": 9000000, "collection_amount": 2000000}]},
    )
    assert replaced.status_code == 200, replaced.text
    assert replaced.json()["sales_targets"] == [
        {"year": 2026, "target_amount": 9000000.0, "collection_amount": 2000000.0}
    ]

    duplicate_year = client.put(
        f"/api/v1/employees/{body['id']}",
        headers=headers,
        json={**base, "sales_targets": [{"year": 2026}, {"year": 2026}]},
    )
    assert duplicate_year.status_code == 422
