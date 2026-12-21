from tests.conftest import auth_headers, create_user_with_permissions, login


def test_branch_crud_search_and_audit(client):
    headers = auth_headers(login(client))
    created = client.post(
        "/api/v1/branches",
        headers=headers,
        json={
            "name": "Head Office",
            "code": "HO",
            "address": "Demo Road, Dhaka",
            "phone": "01700000000",
            "email": "ho@example.com",
            "is_active": True,
        },
    )
    assert created.status_code == 201, created.text
    branch = created.json()

    found = client.get("/api/v1/branches?search=Head", headers=headers).json()
    assert found["total"] == 1

    updated = client.put(
        f"/api/v1/branches/{branch['id']}",
        headers=headers,
        json={
            "name": "Head Office Dhaka",
            "code": "HO",
            "address": "Demo Road, Dhaka",
            "phone": "01700000000",
            "email": "ho@example.com",
            "is_active": True,
        },
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Head Office Dhaka"

    duplicate = client.post(
        "/api/v1/branches",
        headers=headers,
        json={"name": "Another", "code": "HO", "is_active": True},
    )
    assert duplicate.status_code == 409

    logs = client.get("/api/v1/audit-logs", headers=headers).json()
    assert logs["total"] >= 3
    assert any(item["action"] == "create" for item in logs["items"])

    deleted = client.delete(f"/api/v1/branches/{branch['id']}", headers=headers)
    assert deleted.status_code == 200


def test_employee_validation_plain_language(client):
    headers = auth_headers(login(client))
    response = client.post(
        "/api/v1/employees",
        headers=headers,
        json={"employee_code": "EMP-1", "full_name": "Demo Employee", "phone": "12345"},
    )
    assert response.status_code == 422
    assert "Mobile number must be 11 digits" in response.json()["detail"]

    missing = client.post(
        "/api/v1/employees",
        headers=headers,
        json={"employee_code": "EMP-2", "full_name": "No Phone Employee"},
    )
    assert missing.status_code == 422
    assert "Mobile number is required" in missing.json()["detail"]


def test_settings_and_modules(client):
    headers = auth_headers(login(client))
    settings = client.get("/api/v1/settings", headers=headers)
    assert settings.status_code == 200
    assert any(item["key"] == "company_name" for item in settings.json())

    saved = client.put(
        "/api/v1/settings/company_name", headers=headers, json={"value": "Sunset CRM Demo"}
    )
    assert saved.status_code == 200
    assert saved.json()["value"] == "Sunset CRM Demo"

    toggled = client.patch(
        "/api/v1/modules/crm", headers=headers, json={"is_enabled": True}
    )
    assert toggled.status_code == 200
    assert toggled.json()["is_enabled"] is True
    client.patch("/api/v1/modules/crm", headers=headers, json={"is_enabled": False})


def test_integration_secret_is_encrypted_and_masked(client):
    headers = auth_headers(login(client))
    secret = "super-secret-sms-token-9876"
    saved = client.put(
        "/api/v1/integrations/sms/api_key",
        headers=headers,
        json={"value": secret, "is_active": True},
    )
    assert saved.status_code == 200, saved.text
    assert secret not in saved.text
    assert saved.json()["masked_hint"].startswith("••••")

    listing = client.get("/api/v1/integrations", headers=headers)
    assert secret not in listing.text
    assert all("encrypted_value" not in item for item in listing.json())

    logs = client.get("/api/v1/audit-logs?entity_type=integration_credential", headers=headers)
    assert secret not in logs.text


def test_attachment_upload_download_and_permission(client, db):
    headers = auth_headers(login(client))
    branch = client.post(
        "/api/v1/branches",
        headers=headers,
        json={"name": "File Branch", "code": "FB", "is_active": True},
    ).json()

    uploaded = client.post(
        "/api/v1/attachments",
        headers=headers,
        data={"entity_type": "branch", "entity_id": branch["id"]},
        files={"file": ("demo-note.txt", b"demo attachment content", "text/plain")},
    )
    assert uploaded.status_code == 201, uploaded.text
    attachment = uploaded.json()
    assert attachment["filename"] == "demo-note.txt"

    downloaded = client.get(f"/api/v1/attachments/{attachment['id']}/download", headers=headers)
    assert downloaded.status_code == 200
    assert downloaded.content == b"demo attachment content"

    create_user_with_permissions(
        db, "files.none@example.com", "No Files", {"crm": (False, True, False, False)}
    )
    other_headers = auth_headers(login(client, "files.none@example.com", "TestPass123"))
    denied = client.get(f"/api/v1/attachments/{attachment['id']}/download", headers=other_headers)
    assert denied.status_code == 403


def test_financial_year_current_is_unique(client):
    headers = auth_headers(login(client))
    created = client.post(
        "/api/v1/financial-years",
        headers=headers,
        json={
            "name": "FY 2027-2028",
            "start_date": "2027-07-01",
            "end_date": "2028-06-30",
            "is_current": True,
            "is_closed": False,
        },
    )
    assert created.status_code == 201, created.text
    years = client.get("/api/v1/financial-years", headers=headers).json()
    current = [year for year in years["items"] if year["is_current"]]
    assert len(current) == 1
    assert current[0]["name"] == "FY 2027-2028"
