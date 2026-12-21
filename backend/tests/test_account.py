from datetime import date
from decimal import Decimal
from pathlib import Path

from app.core.config import settings
from app.models import Branch, Department, Designation, User
from tests.conftest import auth_headers, create_user_with_permissions, login

PNG = b"\x89PNG\r\n\x1a\n" + b"profile-picture-png" + b"\x00" * 32
JPG = b"\xff\xd8\xff\xe0\x00\x10JFIF" + b"profile-picture-jpg" + b"\x00" * 32


def test_my_account_shows_read_only_information_to_any_user(client, db):
    user = create_user_with_permissions(db, "account@example.com", "Account User", {})
    branch = Branch(name="Head Office", code="HQ")
    department = Department(name="Sales", code="SALES")
    designation = Designation(name="Executive (Sales & Marketing)", code="EXEC_SM")
    db.add_all([branch, department, designation])
    db.flush()
    designation.department_id = department.id
    employee = user.employee
    employee.full_name = "Account User"
    employee.branch_id = branch.id
    employee.department_id = department.id
    employee.designation_id = designation.id
    employee.phone = "01711111111"
    employee.email = "account@example.com"
    employee.joining_date = date(2024, 1, 1)
    employee.date_of_birth = date(1995, 6, 10)
    employee.gender = "Male"
    employee.address = "Dhaka"
    employee.total_experience_years = Decimal("3.5")
    employee.real_estate_experience_years = Decimal("1.5")
    employee.basic_salary = Decimal("25000.00")
    db.commit()

    headers = auth_headers(login(client, "account@example.com", "TestPass123"))
    response = client.get("/api/v1/auth/me/account", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["name"] == "Account User"
    assert data["email"] == "account@example.com"
    assert data["job_id"] == employee.employee_code
    assert data["role_name"] == "Role account"
    assert data["branch"] == "Head Office"
    assert data["status"] == "active"
    assert data["has_avatar"] is False
    details = data["employee"]
    assert details["employee_code"] == employee.employee_code
    assert details["full_name"] == "Account User"
    assert details["department"] == "Sales"
    assert details["designation"] == "Executive (Sales & Marketing)"
    assert details["branch"] == "Head Office"
    assert details["phone"] == "01711111111"
    assert details["joining_date"] == "2024-01-01"
    assert details["date_of_birth"] == "1995-06-10"
    assert details["gender"] == "Male"
    assert details["address"] == "Dhaka"
    assert details["total_experience_years"] == 3.5
    assert details["real_estate_experience_years"] == 1.5
    assert details["basic_salary"] == 25000.0

    # Every signed-in user can view their account, but there is no endpoint to edit it.
    assert client.put(
        "/api/v1/auth/me/account", headers=headers, json={"name": "Changed"}
    ).status_code == 405
    assert client.patch(
        "/api/v1/auth/me/account", headers=headers, json={"name": "Changed"}
    ).status_code == 405
    assert client.put("/api/v1/auth/me", headers=headers, json={"name": "Changed"}).status_code == 405
    db.expire_all()
    assert db.get(User, user.id).name == "Account User"

    assert client.get("/api/v1/auth/me/account").status_code == 401


def test_profile_picture_upload_replace_and_remove(client, db):
    create_user_with_permissions(db, "picture@example.com", "Picture User", {})
    headers = auth_headers(login(client, "picture@example.com", "TestPass123"))

    assert client.get("/api/v1/auth/me/avatar", headers=headers).status_code == 404
    uploaded = client.post(
        "/api/v1/auth/me/avatar",
        headers=headers,
        files={"file": ("me.png", PNG, "image/png")},
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["has_avatar"] is True
    assert client.get("/api/v1/auth/me", headers=headers).json()["has_avatar"] is True
    assert client.get("/api/v1/auth/me/account", headers=headers).json()["has_avatar"] is True
    image = client.get("/api/v1/auth/me/avatar", headers=headers)
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/png"
    assert image.content == PNG

    uploaded = client.post(
        "/api/v1/auth/me/avatar",
        headers=headers,
        files={"file": ("new.jpg", JPG, "image/jpeg")},
    )
    assert uploaded.status_code == 200, uploaded.text
    image = client.get("/api/v1/auth/me/avatar", headers=headers)
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/jpeg"
    assert image.content == JPG
    upload_dir = Path(settings.upload_dir)
    leftovers = [path for path in upload_dir.iterdir() if path.read_bytes() in {PNG, JPG}]
    assert len(leftovers) == 1

    removed = client.delete("/api/v1/auth/me/avatar", headers=headers)
    assert removed.status_code == 200, removed.text
    assert removed.json()["has_avatar"] is False
    assert client.get("/api/v1/auth/me/avatar", headers=headers).status_code == 404
    assert not [path for path in upload_dir.iterdir() if path.read_bytes() in {PNG, JPG}]


def test_profile_picture_validates_image_type_and_size(client, db, monkeypatch):
    from app.services import account as account_service

    create_user_with_permissions(db, "badpic@example.com", "Bad Picture", {})
    headers = auth_headers(login(client, "badpic@example.com", "TestPass123"))

    bad = client.post(
        "/api/v1/auth/me/avatar",
        headers=headers,
        files={"file": ("photo.png", b"<html><script>alert(1)</script></html>", "image/png")},
    )
    assert bad.status_code == 422
    assert bad.json()["code"] == "invalid_file_type"
    assert client.get("/api/v1/auth/me/avatar", headers=headers).status_code == 404

    monkeypatch.setattr(account_service, "MAX_AVATAR_BYTES", 32)
    big = client.post(
        "/api/v1/auth/me/avatar",
        headers=headers,
        files={"file": ("big.png", PNG, "image/png")},
    )
    assert big.status_code == 413
    assert big.json()["code"] == "file_too_large"

    assert client.post(
        "/api/v1/auth/me/avatar",
        files={"file": ("me.png", PNG, "image/png")},
    ).status_code == 401
    assert client.delete("/api/v1/auth/me/avatar").status_code == 401
