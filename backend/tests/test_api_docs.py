import base64

from app.core.config import Settings


def _basic(username: str, password: str) -> str:
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    return f"Basic {token}"


def _settings(**overrides) -> Settings:
    values = {"database_url": "sqlite:///./example.db", "jwt_secret": "test-secret"}
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_docs_paths_are_under_api_v1_in_development(client):
    docs = client.get("/api/v1/docs")
    assert docs.status_code == 200, docs.text
    assert "swagger" in docs.text.lower()

    redoc = client.get("/api/v1/redoc")
    assert redoc.status_code == 200, redoc.text

    schema = client.get("/api/v1/openapi.json")
    assert schema.status_code == 200, schema.text
    body = schema.json()
    assert "paths" in body
    assert "/api/v1/crm/leads" in body["paths"]

    # The old root paths are gone; nginx only proxies /api/v1/.
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


def test_docs_are_on_in_production_only_with_flag_and_credentials():
    production = _settings(environment="production")
    assert production.serve_api_docs is False

    flag_only = _settings(environment="production", api_docs_enabled=True)
    assert flag_only.serve_api_docs is False

    credentials_only = _settings(
        environment="production",
        api_docs_username="docs",
        api_docs_password="secret",
    )
    assert credentials_only.serve_api_docs is False

    enabled = _settings(
        environment="production",
        api_docs_enabled=True,
        api_docs_username="docs",
        api_docs_password="secret",
    )
    assert enabled.serve_api_docs is True
    assert enabled.api_docs_credentials_set is True


def test_api_docs_require_basic_auth_when_credentials_are_set(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "api_docs_username", "docs-user")
    monkeypatch.setattr(settings, "api_docs_password", "docs-pass")

    for path in ("/api/v1/docs", "/api/v1/redoc", "/api/v1/openapi.json", "/api/v1/docs/oauth2-redirect"):
        response = client.get(path)
        assert response.status_code == 401, path
        assert response.headers.get("www-authenticate", "").startswith("Basic")
        assert response.json()["code"] == "not_authenticated"

    wrong = client.get("/api/v1/docs", headers={"Authorization": _basic("docs-user", "wrong")})
    assert wrong.status_code == 401
    malformed = client.get("/api/v1/docs", headers={"Authorization": "Basic not-base64!"})
    assert malformed.status_code == 401

    headers = {"Authorization": _basic("docs-user", "docs-pass")}
    assert client.get("/api/v1/docs", headers=headers).status_code == 200
    assert client.get("/api/v1/redoc", headers=headers).status_code == 200
    schema = client.get("/api/v1/openapi.json", headers=headers)
    assert schema.status_code == 200
    assert "/api/v1/crm/leads" in schema.json()["paths"]

    # The rest of the API and health are not behind the docs password.
    normal = client.get("/api/v1/crm/leads")
    assert normal.status_code == 401
    assert normal.json()["detail"] != "API docs sign-in required."
    assert client.get("/health").status_code == 200
