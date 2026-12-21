from tests.conftest import auth_headers, create_user_with_permissions, job_id_for, login


def test_login_me_refresh_rotation_and_logout(client):
    tokens = login(client)
    headers = auth_headers(tokens)
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == "admin@example.com"
    assert me.json()["role_name"] == "Super Admin"
    assert me.json()["permissions"]["settings"]["view_all"] is True

    refreshed = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert refreshed.status_code == 200, refreshed.text
    new_tokens = refreshed.json()
    assert new_tokens["refresh_token"] != tokens["refresh_token"]

    # Rotation: the old refresh token can no longer be used.
    reused = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert reused.status_code == 401

    logout = client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {new_tokens['access_token']}"},
        json={"refresh_token": new_tokens["refresh_token"]},
    )
    assert logout.status_code == 200
    assert client.post(
        "/api/v1/auth/refresh", json={"refresh_token": new_tokens["refresh_token"]}
    ).status_code == 401


def test_forgot_and_reset_password(client):
    forgot = client.post("/api/v1/auth/forgot-password", json={"email": "admin@example.com"})
    assert forgot.status_code == 200
    reset_token = forgot.json()["reset_token"]
    assert reset_token  # returned only outside production

    reset = client.post(
        "/api/v1/auth/reset-password",
        json={"token": reset_token, "new_password": "NewPassword123"},
    )
    assert reset.status_code == 200, reset.text

    assert client.post(
        "/api/v1/auth/login", json={"job_id": "ADMIN", "password": "AdminDemo2026"}
    ).status_code == 401
    assert login(client, password="NewPassword123")["access_token"]

    # Reset tokens are single-use.
    again = client.post(
        "/api/v1/auth/reset-password",
        json={"token": reset_token, "new_password": "AnotherPass123"},
    )
    assert again.status_code == 400


def test_login_throttling_after_repeated_failures(client, db):
    create_user_with_permissions(
        db,
        "throttle@example.com",
        "Throttle User",
        {"crm": (False, True, False, False)},
    )
    for _ in range(5):
        response = client.post(
            "/api/v1/auth/login",
            json={"job_id": job_id_for("throttle@example.com"), "password": "WrongPass123"},
        )
        assert response.status_code in (401, 429)
    locked = client.post(
        "/api/v1/auth/login",
        json={"job_id": job_id_for("throttle@example.com"), "password": "TestPass123"},
    )
    assert locked.status_code == 429
    assert locked.json()["code"] == "account_locked"


def test_inactive_account_cannot_login(client, db):
    user = create_user_with_permissions(
        db, "inactive@example.com", "Inactive User", {"crm": (False, True, False, False)}
    )
    user.status = "inactive"
    db.commit()
    response = client.post(
        "/api/v1/auth/login", json={"job_id": job_id_for("inactive@example.com"), "password": "TestPass123"}
    )
    assert response.status_code == 403


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["database"] == "ok"


def test_access_token_can_be_non_expiring(client, monkeypatch):
    from app.core.config import settings
    from app.core.security import decode_access_token

    monkeypatch.setattr(settings, "access_token_minutes", 0)
    tokens = login(client)
    assert tokens["expires_in"] == 0
    assert "exp" not in decode_access_token(tokens["access_token"])
    assert client.get("/api/v1/auth/me", headers=auth_headers(tokens)).status_code == 200


def test_login_uses_job_id_not_email(client):
    by_email = client.post("/api/v1/auth/login", json={"job_id": "admin@example.com", "password": "AdminDemo2026"})
    assert by_email.status_code == 401
    assert by_email.json()["detail"] == "Job ID or password is incorrect."

    # Job IDs ignore case and surrounding spaces.
    by_job_id = client.post("/api/v1/auth/login", json={"job_id": " admin ", "password": "AdminDemo2026"})
    assert by_job_id.status_code == 200, by_job_id.text
    assert by_job_id.json()["user"]["email"] == "admin@example.com"

    wrong = client.post("/api/v1/auth/login", json={"job_id": "ADMIN", "password": "nope"})
    assert wrong.status_code == 401
    unknown = client.post("/api/v1/auth/login", json={"job_id": "NOBODY", "password": "AdminDemo2026"})
    assert unknown.status_code == 401
