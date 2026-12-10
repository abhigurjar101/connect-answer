"""The Clients switcher and the agency overview in the BFF (campaigns Phase 6).

A browser holds one session per organization it signed in to. The overview asks each
organization with that organization's own token, so the API checks the person against
each one; the browser names no tenant and holds no token. A person who never signed in to
organization B gets nothing from B, whatever the request says."""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import httpx
from fastapi.testclient import TestClient

from connect.hosts.bff.app import create_app
from connect.hosts.bff.store import BffSession, Tokens
from connect.platform.config.settings import Settings
from connect.platform.security.secrets import generate_key

ORIGIN = "http://localhost:4174"
A = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
B = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
ORGS = {
    "token-a": {"id": str(A), "name": "Acme Supply", "code": "CA-AAAA0001"},
    "token-b": {"id": str(B), "name": "Bright Medical", "code": "CA-BBBB0002"},
}
SUMMARIES = {
    str(A): {"hired": True, "live_campaigns": 2, "sends_today": 14, "needs_person": 1},
    str(B): {"hired": True, "live_campaigns": 1, "sends_today": 3, "needs_person": 0},
}


def _session(token: str) -> BffSession:
    far = datetime.now(UTC) + timedelta(hours=1)
    return BffSession(
        id=uuid4(),
        user_id=uuid4(),
        tenant_key=token,
        hydra_sid="",
        tokens=Tokens(
            access_token=token, refresh_token=f"r-{token}", id_token="", access_expires_at=far
        ),
        last_seen_at=datetime.now(UTC),
        absolute_expires_at=far,
    )


@dataclass
class FakeStore:
    sessions: dict[str, BffSession] = field(default_factory=lambda: {})
    deleted: list[UUID] = field(default_factory=lambda: [])

    async def get(self, cookie: str, *, idle: timedelta) -> BffSession | None:
        return self.sessions.get(cookie)

    async def delete(self, session_id: UUID) -> None:
        self.deleted.append(session_id)
        self.sessions = {k: v for k, v in self.sessions.items() if v.id != session_id}

    async def replace_tokens(self, session_id: UUID, tokens: Tokens) -> None:
        return None

    async def begin_login(self, *, verifier: str, return_to: str) -> str:
        return "state-1"

    async def take_login(self, state: str) -> tuple[str, str] | None:
        return ("verifier", "/app") if state == "state-1" else None

    async def create(self, **values: Any) -> str:
        cookie = f"cookie-{len(self.sessions) + 1}"
        self.sessions[cookie] = replace(_session("token-new"), user_id=values["user_id"])
        return cookie


@dataclass
class FakeHydra:
    revoked: list[str] = field(default_factory=lambda: [])
    prompts: list[str] = field(default_factory=lambda: [])

    def authorize_url(self, *, state: str, challenge: str, prompt: str = "") -> str:
        self.prompts.append(prompt)
        return f"https://hydra.example.test/oauth2/auth?state={state}&prompt={prompt}"

    def revoke(self, token: str) -> None:
        self.revoked.append(token)

    def exchange(self, *, code: str, verifier: str) -> Tokens:
        return _session("token-new").tokens

    def claims(self, token: str) -> dict[str, Any]:
        return {"sub": str(uuid4()), "tid": "key-new"}


def _app(store: FakeStore, hydra: FakeHydra, seen: list[httpx.Request]) -> TestClient:
    app = create_app(
        Settings(
            secret_key=generate_key(),
            hydra_public_url="https://hydra.example.test",
            hydra_admin_url="https://hydra-admin.example.test",
            bff_client_secret="test-client-secret",
            bff_api_url="http://api.internal",
            cors_origins=ORIGIN,
        )
    )

    def upstream(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        token = request.headers.get("authorization", "").removeprefix("Bearer ")
        org = ORGS.get(token)
        if org is None:
            return httpx.Response(401, json={"detail": "sign-in required"})
        if request.url.path == "/api/v1/auth/me":
            return httpx.Response(200, json={"user": {}, "tenants": [org]})
        # The API checks the token against the tenant in the path, as every route does.
        if request.url.path == f"/api/v1/tenants/{org['id']}/sales-agent/agency-summary":
            return httpx.Response(200, json=SUMMARIES[org["id"]])
        return httpx.Response(403, json={"detail": "tenant access denied"})

    client = TestClient(app)
    client.__enter__()
    app.state.http = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
    app.state.bff.store = store
    app.state.bff.hydra = hydra
    return client


def _setup(*held: str) -> tuple[TestClient, FakeStore, FakeHydra, list[httpx.Request]]:
    store = FakeStore({f"c-{token}": _session(token) for token in held})
    hydra = FakeHydra()
    seen: list[httpx.Request] = []
    client = _app(store, hydra, seen)
    client.cookies.set("connect-bff", f"c-{held[0]}", domain="testserver.local")
    if len(held) > 1:
        client.cookies.set(
            "connect-bff-linked",
            ".".join(f"c-{token}" for token in held[1:]),
            domain="testserver.local",
        )
    return client, store, hydra, seen


def test_the_overview_asks_each_organization_with_its_own_token() -> None:
    client, _, _, seen = _setup("token-a", "token-b")
    answer = client.get("/bff/agency")
    assert answer.status_code == 200
    items = answer.json()["items"]
    assert [(item["name"], item["active"]) for item in items] == [
        ("Acme Supply", True),
        ("Bright Medical", False),
    ]
    assert items[0]["summary"]["sends_today"] == 14 and items[1]["summary"]["sends_today"] == 3
    for request in seen:
        if "agency-summary" in request.url.path:
            token = request.headers["authorization"].removeprefix("Bearer ")
            assert ORGS[token]["id"] in request.url.path


def test_a_person_never_signed_in_to_b_gets_nothing_from_b() -> None:
    client, _, _, seen = _setup("token-a")
    # B's id or code in the request changes nothing: the BFF only uses its own sessions.
    client.cookies.set(
        "connect-bff-linked", f"{B}.c-token-b.not-a-session", domain="testserver.local"
    )
    answer = client.get(f"/bff/agency?tenant_id={B}", headers={"x-tenant-id": str(B)})
    names = [item["name"] for item in answer.json()["items"]]
    assert names == ["Acme Supply"]
    assert all(str(B) not in str(request.url) for request in seen)
    assert all(request.headers["authorization"] == "Bearer token-a" for request in seen)
    organizations = client.get("/bff/organizations").json()["items"]
    assert [item["code"] for item in organizations] == ["CA-AAAA0001"]
    refused = client.post(
        "/bff/switch", json={"code": "CA-BBBB0002"}, headers={"x-connect-bff": "1"}
    )
    assert refused.status_code == 401


def test_switching_makes_a_held_organization_active() -> None:
    client, _, _, _ = _setup("token-a", "token-b")
    answer = client.post(
        "/bff/switch", json={"code": "ca-bbbb0002"}, headers={"x-connect-bff": "1"}
    )
    assert answer.status_code == 200
    assert client.cookies.get("connect-bff") == "c-token-b"
    assert client.cookies.get("connect-bff-linked") == "c-token-a"
    # Switching changes the browser's own cookie only; it needs the CSRF header.
    assert client.post("/bff/switch", json={"code": "CA-AAAA0001"}).status_code == 403


def test_adding_an_organization_always_asks_for_its_own_sign_in() -> None:
    client, store, hydra, _ = _setup("token-a")
    answer = client.get("/bff/login?add=1&return_to=/app/agency", follow_redirects=False)
    assert answer.status_code == 303 and hydra.prompts == ["login"]
    back = client.get("/bff/callback?code=c&state=state-1", follow_redirects=False)
    assert back.status_code == 303
    # The organization that was active is kept beside the new one.
    assert client.cookies.get("connect-bff-linked") == "c-token-a"
    assert "c-token-a" in store.sessions


def test_an_ordinary_sign_in_ends_the_other_organizations_on_this_browser() -> None:
    client, store, hydra, _ = _setup("token-a", "token-b")
    client.get("/bff/login", follow_redirects=False)
    assert hydra.prompts == [""]
    client.get("/bff/callback?code=c&state=state-1", follow_redirects=False)
    assert "c-token-a" not in store.sessions and "c-token-b" not in store.sessions
    assert sorted(hydra.revoked) == ["r-token-a", "r-token-b"]
    assert client.cookies.get("connect-bff-linked") is None


def test_signing_out_signs_out_of_every_held_organization() -> None:
    client, store, hydra, _ = _setup("token-a", "token-b")
    hydra_logout = "https://hydra.example.test/logout"
    client.app.state.bff.hydra.logout_url = lambda **_: hydra_logout  # type: ignore[attr-defined]
    answer = client.post("/bff/logout", headers={"x-connect-bff": "1"})
    assert answer.status_code == 200
    assert store.sessions == {}
    assert sorted(hydra.revoked) == ["r-token-a", "r-token-b"]
