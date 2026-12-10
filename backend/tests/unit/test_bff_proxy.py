"""The BFF's API proxy for signed-out pages: forgot and reset password, register and
invitations call the API with no session. The BFF forwards them without a token, so the API
decides, and passes on where the call came from."""

from typing import Any

import httpx
from fastapi.testclient import TestClient

from connect.hosts.bff.app import create_app
from connect.platform.config.settings import Settings
from connect.platform.security.secrets import generate_key

ORIGIN = "http://localhost:4174"


def _app() -> Any:
    return create_app(
        Settings(
            secret_key=generate_key(),
            hydra_public_url="https://hydra.example.test",
            hydra_admin_url="https://hydra-admin.example.test",
            bff_client_secret="test-client-secret",
            bff_api_url="http://api.internal",
            cors_origins=ORIGIN,
        )
    )


def test_signed_out_calls_go_on_without_a_token() -> None:
    seen: list[httpx.Request] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(202, json={"status": "accepted"})

    app = _app()
    with TestClient(app) as client:
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        answer = client.post(
            "/bff/api/auth/forgot-password",
            json={"organization": "CA-TEST0001", "email": "pat@example.test"},
            headers={"x-connect-bff": "1", "origin": ORIGIN},
        )
        assert answer.status_code == 202
        sent = seen[0]
        assert str(sent.url) == "http://api.internal/api/v1/auth/forgot-password"
        assert "authorization" not in sent.headers
        assert sent.headers["origin"] == ORIGIN
        assert sent.headers["x-forwarded-for"]

        # An origin that is not ours is not passed on (the API then refuses the change).
        client.post(
            "/bff/api/auth/forgot-password",
            json={},
            headers={"x-connect-bff": "1", "origin": "https://evil.example.test"},
        )
        assert "origin" not in seen[1].headers

        # A stale cookie is treated as no session, not as an error.
        client.cookies.set("connect-bff", "")
        assert client.get("/bff/api/auth/terms").status_code == 202


def test_changes_still_need_the_csrf_header() -> None:
    app = _app()
    with TestClient(app) as client:
        refused = client.post("/bff/api/auth/forgot-password", json={})
        assert refused.status_code == 403


def test_the_patient_portal_session_lives_in_a_cookie_of_its_own() -> None:
    seen: list[httpx.Request] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/verify"):
            return httpx.Response(200, json={}, headers={"x-portal-session-set": "opaque-1"})
        if request.url.path.endswith("/sign-out"):
            return httpx.Response(200, json={}, headers={"x-portal-session-set": ""})
        return httpx.Response(200, json={})

    app = _app()
    portal = "/bff/api/public/portal/00000000-0000-4000-8000-000000000001"
    changes = {"x-connect-bff": "1", "origin": ORIGIN}
    with TestClient(app) as client:
        app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
        signed = client.post(f"{portal}/sign-in/c1/verify", json={"code": "1"}, headers=changes)
        assert "x-portal-session-set" not in signed.headers
        assert "HttpOnly" in signed.headers["set-cookie"]
        assert client.cookies.get("connect-portal") == "opaque-1"
        client.get(f"{portal}/home")
        assert seen[-1].headers["x-portal-session"] == "opaque-1"
        # Not sent anywhere else.
        client.get("/bff/api/auth/terms")
        assert "x-portal-session" not in seen[-1].headers
        client.post(f"{portal}/sign-out", headers=changes)
        assert client.cookies.get("connect-portal") is None
