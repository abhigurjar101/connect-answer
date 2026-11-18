"""HTTP tests for sign-in, the session cookie, and cookie-backed access to other routes."""

from dataclasses import dataclass, field
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.modules.identity.api.dependencies import IdentityHandlers, get_handlers
from connect.modules.identity.application.services import (
    ResolveSession,
    SignIn,
    SignInPolicy,
    SignOut,
)
from connect.modules.identity.tests.fakes import (
    MemoryCredentials,
    MemoryDirectory,
    MemoryEvents,
    MemorySessions,
    MemoryUsers,
    PlainHasher,
    make_user,
)
from connect.modules.tenants.api.dependencies import TenantHandlers
from connect.modules.tenants.api.dependencies import get_handlers as get_tenant_handlers
from connect.modules.tenants.application.commands import CreateTenantCommand
from connect.modules.tenants.application.services import (
    AddMembership,
    CreateTenant,
    GetTenant,
    ListTenants,
)
from connect.modules.tenants.tests.fakes import MemoryMemberships, MemoryOutbox, MemoryTenants
from connect.platform.auth.principal import Principal
from connect.platform.config.settings import Settings
from connect.platform.tenancy.directory import TenantAccess

ORIGIN = "http://localhost:5173"
HEADERS = {"origin": ORIGIN}
PASSWORD = "correct horse battery"
LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"
COOKIE = "connect_session"
POLICY = SignInPolicy()


@dataclass
class Backend:
    users: MemoryUsers = field(default_factory=MemoryUsers)
    credentials: MemoryCredentials = field(default_factory=MemoryCredentials)
    sessions: MemorySessions = field(default_factory=MemorySessions)
    events: MemoryEvents = field(default_factory=MemoryEvents)
    hasher: PlainHasher = field(default_factory=PlainHasher)
    directory: MemoryDirectory = field(default_factory=MemoryDirectory)
    commits: int = 0

    def handlers(self) -> IdentityHandlers:
        async def commit() -> None:
            self.commits += 1

        return IdentityHandlers(
            sign_in=SignIn(
                users=self.users,
                credentials=self.credentials,
                sessions=self.sessions,
                events=self.events,
                hasher=self.hasher,
                policy=POLICY,
            ),
            resolve=ResolveSession(users=self.users, sessions=self.sessions, policy=POLICY),
            sign_out=SignOut(sessions=self.sessions, events=self.events),
            directory=self.directory,
            commit=commit,
            users=self.users,
        )

    async def authenticate(self, token: str) -> Principal | None:
        resolved = await self.handlers().resolve.execute(token)
        if resolved is None:
            return None
        tenants = await self.directory.tenants_for(resolved.user.id)
        return Principal(
            user_id=resolved.user.id,
            email=resolved.user.email,
            kind="client",
            tenant_ids=frozenset(item.tenant_id for item in tenants),
        )


def _settings(env: str = "local") -> Settings:
    return Settings(
        env="prod" if env == "prod" else "local",
        auth_dev_bypass=False,
        entra_tenant_id="",
        entra_audience="",
        cors_origins=ORIGIN,
        # Outside local, the secret store must be Key Vault.
        secret_store="azure_key_vault" if env == "prod" else "local",
        key_vault_url="https://example.vault.azure.net" if env == "prod" else "",
    )


async def _app(backend: Backend, env: str = "local") -> FastAPI:
    app = create_app(_settings(env))
    app.dependency_overrides[get_handlers] = backend.handlers
    app.state.session_authenticator = backend
    return app


async def _signed_up(backend: Backend, *, verified: bool = True) -> UUID:
    user = make_user(verified=verified)
    await backend.users.add(user)
    backend.credentials.hashes[user.id] = backend.hasher.hash(PASSWORD)
    return user.id


def _login(client: TestClient, password: str = PASSWORD) -> int:
    response = client.post(
        LOGIN, json={"email": "owner@example.test", "password": password}, headers=HEADERS
    )
    return response.status_code


async def test_login_sets_an_http_only_cookie_and_returns_the_user_and_tenants() -> None:
    backend = Backend()
    user_id = await _signed_up(backend)
    tenant_id = UUID("11111111-1111-4111-8111-111111111111")
    backend.directory.rows[user_id] = [
        TenantAccess(
            tenant_id=tenant_id,
            name="Example Clinic",
            slug="example",
            role="owner",
            code="CA-7KQ2M9XA",
            lifecycle_status="onboarding",
        )
    ]
    client = TestClient(await _app(backend))
    response = client.post(
        LOGIN, json={"email": "Owner@Example.test", "password": PASSWORD}, headers=HEADERS
    )
    assert response.status_code == 200
    assert response.json() == {
        "user": {"id": str(user_id), "email": "owner@example.test", "full_name": "Sam Owner"},
        "tenants": [
            {
                "id": str(tenant_id),
                "name": "Example Clinic",
                "slug": "example",
                "role": "owner",
                "code": "CA-7KQ2M9XA",
                "lifecycle_status": "onboarding",
            }
        ],
    }
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE}=")
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    assert "Path=/" in cookie
    assert "Max-Age=43200" in cookie
    assert "Secure" not in cookie
    assert PASSWORD not in response.text


async def test_the_cookie_is_secure_and_host_bound_outside_local() -> None:
    backend = Backend()
    await _signed_up(backend)
    client = TestClient(await _app(backend, env="prod"), base_url="https://testserver")
    response = client.post(
        LOGIN, json={"email": "owner@example.test", "password": PASSWORD}, headers=HEADERS
    )
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("__Host-connect_session=")
    assert "Secure" in cookie
    assert "Domain" not in cookie


async def test_a_wrong_password_and_an_unknown_email_get_the_same_answer() -> None:
    backend = Backend()
    await _signed_up(backend)
    client = TestClient(await _app(backend))
    wrong = client.post(
        LOGIN, json={"email": "owner@example.test", "password": "nope"}, headers=HEADERS
    )
    unknown = client.post(
        LOGIN, json={"email": "nobody@example.test", "password": "nope"}, headers=HEADERS
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert wrong.json()["error"]["code"] == "invalid_credentials"
    assert "set-cookie" not in wrong.headers


async def test_a_failed_attempt_is_committed_before_the_error_is_returned() -> None:
    backend = Backend()
    await _signed_up(backend)
    assert _login(TestClient(await _app(backend)), password="nope") == 401
    assert backend.commits == 1
    assert backend.events.types() == ["login_failed"]


async def test_an_unverified_account_is_told_to_verify() -> None:
    backend = Backend()
    await _signed_up(backend, verified=False)
    response = TestClient(await _app(backend)).post(
        LOGIN, json={"email": "owner@example.test", "password": PASSWORD}, headers=HEADERS
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "email_not_verified"


async def test_repeated_failures_are_rate_limited() -> None:
    backend = Backend()
    await _signed_up(backend)
    client = TestClient(await _app(backend))
    assert [_login(client, password="nope") for _ in range(5)] == [401] * 5
    assert _login(client) == 429


async def test_login_from_another_site_is_refused() -> None:
    backend = Backend()
    await _signed_up(backend)
    client = TestClient(await _app(backend))
    body = {"email": "owner@example.test", "password": PASSWORD}
    other = client.post(LOGIN, json=body, headers={"origin": "https://evil.example"})
    missing = client.post(LOGIN, json=body)
    assert other.status_code == missing.status_code == 403
    assert backend.sessions.rows == {}


async def test_me_needs_a_live_session() -> None:
    backend = Backend()
    await _signed_up(backend)
    client = TestClient(await _app(backend))
    assert client.get(ME).status_code == 401
    assert _login(client) == 200
    response = client.get(ME)
    assert response.status_code == 200
    assert response.json()["user"]["email"] == "owner@example.test"


async def test_logout_ends_the_session_and_clears_the_cookie() -> None:
    backend = Backend()
    await _signed_up(backend)
    client = TestClient(await _app(backend))
    assert _login(client) == 200
    token = client.cookies[COOKIE]
    response = client.post("/api/v1/auth/logout", headers=HEADERS)
    assert response.status_code == 204
    assert f'{COOKIE}=""' in response.headers["set-cookie"]
    assert "Max-Age=0" in response.headers["set-cookie"]
    client.cookies.set(COOKIE, token)
    assert client.get(ME).status_code == 401


async def test_logout_everywhere_ends_other_browsers_too() -> None:
    backend = Backend()
    await _signed_up(backend)
    app = await _app(backend)
    laptop, phone = TestClient(app), TestClient(app)
    assert _login(laptop) == 200
    assert _login(phone) == 200
    assert laptop.post("/api/v1/auth/logout-all", headers=HEADERS).status_code == 204
    phone_token = phone.cookies[COOKIE]
    phone.cookies.set(COOKIE, phone_token)
    assert phone.get(ME).status_code == 401


async def test_logout_all_without_a_session_is_unauthorized() -> None:
    client = TestClient(await _app(Backend()))
    assert client.post("/api/v1/auth/logout-all", headers=HEADERS).status_code == 401


async def _tenant_handlers() -> tuple[TenantHandlers, UUID, UUID]:
    tenants, memberships, outbox = MemoryTenants(), MemoryMemberships(), MemoryOutbox()
    create = CreateTenant(tenants, outbox)
    mine = await create.execute(
        CreateTenantCommand(name="Mine", slug="mine", healthcare_enabled=True)
    )
    other = await create.execute(
        CreateTenantCommand(name="Other", slug="other", healthcare_enabled=False)
    )
    handlers = TenantHandlers(
        create_tenant=create,
        get_tenant=GetTenant(tenants),
        list_tenants=ListTenants(tenants),
        add_membership=AddMembership(tenants, memberships, outbox),
    )
    return handlers, mine.id.value, other.id.value


async def test_a_session_cookie_gives_a_client_principal_limited_to_its_tenants() -> None:
    backend = Backend()
    user_id = await _signed_up(backend)
    handlers, mine, other = await _tenant_handlers()
    backend.directory.rows[user_id] = [
        TenantAccess(tenant_id=mine, name="Mine", slug="mine", role="owner")
    ]
    app = await _app(backend)
    app.dependency_overrides[get_tenant_handlers] = lambda: handlers
    client = TestClient(app)

    assert client.get("/api/v1/tenants").status_code == 401
    assert _login(client) == 200
    listed = client.get("/api/v1/tenants")
    assert listed.status_code == 200
    assert [item["slug"] for item in listed.json()["items"]] == ["mine"]
    assert client.get(f"/api/v1/tenants/{mine}").status_code == 200
    assert client.get(f"/api/v1/tenants/{other}").status_code == 403


async def test_a_cookie_backed_change_from_another_site_is_refused() -> None:
    backend = Backend()
    await _signed_up(backend)
    handlers, _mine, _other = await _tenant_handlers()
    app = await _app(backend)
    app.dependency_overrides[get_tenant_handlers] = lambda: handlers
    client = TestClient(app)
    assert _login(client) == 200
    body = {"name": "New", "slug": "new", "healthcare_enabled": False}

    forged = client.post("/api/v1/tenants", json=body, headers={"origin": "https://evil.example"})
    assert forged.status_code == 403
    assert forged.json()["error"]["message"] == "request origin is not allowed"

    own = client.post("/api/v1/tenants", json=body, headers=HEADERS)
    assert own.status_code == 403
    assert own.json()["error"]["message"] == "staff access required"
