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
