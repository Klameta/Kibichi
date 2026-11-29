from fastapi.testclient import TestClient

from kibichi_api.main import app
from kibichi_api.realtime import verify_access_token


def _set_demo_environment(monkeypatch):
    monkeypatch.setenv("DEMO_AUTH_ENABLED", "true")
    monkeypatch.setenv("DEMO_ADMIN_PASSWORD", "admin")
    monkeypatch.setenv("DEMO_USER_PASSWORD", "user")
    monkeypatch.setenv(
        "CONSOLE_TOKEN_SECRET",
        "demo-auth-test-token-secret-longer-than-thirty-two-bytes",
    )


def test_demo_auth_is_disabled_by_default(monkeypatch):
    monkeypatch.setenv("DEMO_AUTH_ENABLED", "false")
    with TestClient(app) as client:
        response = client.post(
            "/v1/auth/demo/login",
            json={"username": "admin", "password": "admin"},
        )
    assert response.status_code == 404


def test_demo_accounts_issue_tokens_for_the_expected_roles(monkeypatch):
    _set_demo_environment(monkeypatch)
    with TestClient(app) as client:
        admin = client.post(
            "/v1/auth/demo/login",
            json={"username": "admin", "password": "admin"},
        )
        operator = client.post(
            "/v1/auth/demo/login",
            json={"username": "user", "password": "user"},
        )

    assert admin.status_code == 200
    assert operator.status_code == 200
    assert verify_access_token(admin.json()["access_token"])["role"] == "admin"
    assert verify_access_token(operator.json()["access_token"])["role"] == "operator"
    assert admin.json()["expires_in"] == 300


def test_demo_login_rejects_invalid_passwords(monkeypatch):
    _set_demo_environment(monkeypatch)
    with TestClient(app) as client:
        response = client.post(
            "/v1/auth/demo/login",
            json={"username": "admin", "password": "wrong"},
        )
    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid username or password."
