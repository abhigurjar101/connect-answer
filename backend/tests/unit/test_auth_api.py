"""The API has no sign-in of its own (D32): browsers sign in through the BFF and Hydra, and
the API accepts their platform tokens. These checks keep the old cookie path from returning."""

from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.platform.config.settings import Settings

ORIGIN = "http://localhost:5173"
HEADERS = {"origin": ORIGIN}


def _client() -> TestClient:
    settings = Settings(
        env="local",
        auth_dev_bypass=False,
        entra_tenant_id="",
        entra_audience="",
        cors_origins=ORIGIN,
    )
    return TestClient(create_app(settings))


def test_the_old_cookie_sign_in_routes_are_gone() -> None:
    client = _client()
    body = {"email": "owner@example.test", "password": "correct horse battery"}
    for path in ("/api/v1/auth/login", "/api/v1/auth/logout", "/api/v1/auth/logout-all"):
        assert client.post(path, json=body, headers=HEADERS).status_code in (404, 405)


def test_who_am_i_needs_a_platform_token() -> None:
    response = _client().get("/api/v1/auth/me")
    assert response.status_code == 401


def test_a_session_cookie_alone_opens_nothing() -> None:
    client = _client()
    client.cookies.set("connect_session", "a-token-from-before")
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/tenants").status_code == 401
