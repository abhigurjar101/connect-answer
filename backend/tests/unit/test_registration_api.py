"""HTTP tests for sign-up, email verification, and password reset."""

from dataclasses import dataclass, field
from typing import Any

from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.hosts.worker.handlers import build_handlers
from connect.modules.identity.api.dependencies import AccountHandlers, get_account_handlers
from connect.modules.identity.application.invitations import Invitations
from connect.modules.identity.application.registration import (
    AccountPolicy,
    IssueToken,
    Register,
    RequestAccountEmail,
    ResetPassword,
    VerifyEmail,
)
from connect.modules.identity.domain.registration import TERMS_VERSION
from connect.modules.identity.tests.fakes import (
    MemoryCredentials,
    MemoryDesk,
    MemoryEvents,
    MemoryOrganizationDesk,
    MemoryOutbox,
    MemoryRegistrar,
    MemorySessions,
    MemoryTokens,
    MemoryUsers,
    PlainHasher,
)
from connect.platform.config.settings import Settings
from connect.platform.messaging.contracts import (
    DUPLICATE_REGISTRATION,
    EMAIL_REQUESTED,
    INVITATION_REQUESTED,
    ORGANIZATION_INVITATION_REQUESTED,
    PASSWORD_CHANGED,
    PASSWORD_RESET_REQUESTED,
    VERIFICATION_REQUESTED,
)

ORIGIN = "http://localhost:5173"
HEADERS = {"origin": ORIGIN}
EMAIL = "sam@exampleclinic.test"
PASSWORD = "Correct-Horse-42"
POLICY = AccountPolicy()
FORM: dict[str, Any] = {
    "organization_name": "Example Clinic",
    "organization_type": "clinic",
    "full_name": "Sam Rivera",
    "email": EMAIL,
    "phone": "(703) 555-0142",
    "password": PASSWORD,
    "accept_terms": True,
    "terms_version": TERMS_VERSION,
}


@dataclass
class Backend:
    users: MemoryUsers = field(default_factory=MemoryUsers)
    credentials: MemoryCredentials = field(default_factory=MemoryCredentials)
    sessions: MemorySessions = field(default_factory=MemorySessions)
    tokens: MemoryTokens = field(default_factory=MemoryTokens)
    events: MemoryEvents = field(default_factory=MemoryEvents)
    hasher: PlainHasher = field(default_factory=PlainHasher)
    organizations: MemoryRegistrar = field(default_factory=MemoryRegistrar)
    outbox: MemoryOutbox = field(default_factory=MemoryOutbox)
    desk: MemoryDesk = field(default_factory=MemoryDesk)
    staff_invitations: MemoryOrganizationDesk = field(default_factory=MemoryOrganizationDesk)

    def handlers(self) -> AccountHandlers:
        return AccountHandlers(
            register=Register(
                users=self.users,
                credentials=self.credentials,
                events=self.events,
                hasher=self.hasher,
                organizations=self.organizations,
                outbox=self.outbox,
                policy=POLICY,
                invitations=self.staff_invitations,
            ),
            request_email=RequestAccountEmail(
                users=self.users, events=self.events, outbox=self.outbox, policy=POLICY
            ),
            verify_email=VerifyEmail(
                users=self.users,
                tokens=self.tokens,
                events=self.events,
                organizations=self.organizations,
            ),
            reset_password=ResetPassword(
                users=self.users,
                credentials=self.credentials,
                tokens=self.tokens,
                sessions=self.sessions,
                events=self.events,
                hasher=self.hasher,
                outbox=self.outbox,
            ),
            invitations=Invitations(
                users=self.users,
                credentials=self.credentials,
                sessions=self.sessions,
                events=self.events,
                hasher=self.hasher,
                desk=self.desk,
                organizations=self.organizations,
            ),
            organization_invitations=self.staff_invitations,
        )

    def queued(self) -> list[str]:
        return [event_type for _tenant, event_type, _payload in self.outbox.events]

    async def token(self, purpose: Any) -> str:
        user = await self.users.get_by_email(EMAIL)
        assert user is not None
        return await IssueToken(tokens=self.tokens).execute(user.id, purpose)


async def _client(backend: Backend) -> TestClient:
    app = create_app(
        Settings(
            env="local",
            auth_dev_bypass=False,
            entra_tenant_id="",
            entra_audience="",
            cors_origins=ORIGIN,
        )
    )
    app.dependency_overrides[get_account_handlers] = backend.handlers
    return TestClient(app)


def _post(client: TestClient, path: str, body: dict[str, Any]) -> Any:
    return client.post(f"/api/v1/auth/{path}", json=body, headers=HEADERS)


async def test_the_form_options_are_public() -> None:
    client = await _client(Backend())
    terms = client.get("/api/v1/auth/terms")
    assert terms.status_code == 200
    assert terms.json() == {"version": TERMS_VERSION, "password_min_length": 12}
    types = client.get("/api/v1/tenants/organization-types")
    assert types.status_code == 200
    values = {item["value"]: item["medical"] for item in types.json()}
    assert values["hospital"] is True
    assert values["dme_provider"] is True
    assert values["business"] is False
    assert len(values) == 7


async def test_registration_is_accepted_and_creates_one_account() -> None:
    backend = Backend()
    response = _post(await _client(backend), "register", FORM)
    assert response.status_code == 202
    assert response.json() == {"ok": True, "verified": False}
    assert len(backend.users.rows) == 1
    assert backend.queued() == [VERIFICATION_REQUESTED.type]
    assert "set-cookie" not in response.headers


async def test_a_known_email_gets_the_same_answer_as_a_new_one() -> None:
    backend = Backend()
    client = await _client(backend)
    first = _post(client, "register", FORM)
    await backend.users.mark_verified(next(iter(backend.users.rows)), now=backend.events.rows[0][4])
    second = _post(client, "register", {**FORM, "organization_name": "Another Clinic"})
    assert (first.status_code, first.json()) == (second.status_code, second.json())
    assert len(backend.users.rows) == 1
    assert backend.queued()[-1] == DUPLICATE_REGISTRATION.type


async def test_a_bad_form_gets_a_plain_message_and_creates_nothing() -> None:
    backend = Backend()
    client = await _client(backend)
    for change, fragment in [
        ({"password": "short"}, "at least 12"),
        ({"accept_terms": False}, "Terms of Service"),
        ({"organization_type": "spaceship"}, "organization type"),
        ({"email": "nope"}, "valid email"),
        ({"phone": "123"}, "phone"),
    ]:
        response = _post(client, "register", {**FORM, **change})
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "validation_error"
        assert fragment in response.json()["error"]["message"]
        assert PASSWORD not in response.text
    assert backend.users.rows == {}


async def test_registration_from_another_site_is_refused() -> None:
    backend = Backend()
    client = await _client(backend)
    forged = client.post(
        "/api/v1/auth/register", json=FORM, headers={"origin": "https://evil.example"}
    )
    assert forged.status_code == 403
    assert backend.users.rows == {}


async def test_registration_is_rate_limited_per_address() -> None:
    backend = Backend()
    client = await _client(backend)
    for index in range(5):
        assert (
            _post(client, "register", {**FORM, "email": f"p{index}@example.test"})
        ).status_code == 202
    limited = _post(client, "register", {**FORM, "email": "p5@example.test"})
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "rate_limited"


async def test_verify_email_accepts_a_good_token_once() -> None:
    backend = Backend()
    client = await _client(backend)
    _post(client, "register", FORM)
    token = await backend.token("verify_email")
    assert (_post(client, "verify-email", {"token": token})).status_code == 200
    again = _post(client, "verify-email", {"token": token})
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_token"
    user = await backend.users.get_by_email(EMAIL)
    assert user is not None and user.is_verified
    assert backend.organizations.status[user.id] == "onboarding"


async def test_resend_and_forgot_answer_the_same_for_any_address() -> None:
    backend = Backend()
    client = await _client(backend)
    _post(client, "register", FORM)
    for path in ("resend-verification", "forgot-password"):
        known = _post(client, path, {"email": EMAIL})
        unknown = _post(client, path, {"email": "nobody@example.test"})
        garbage = _post(client, path, {"email": "not an email"})
        assert known.status_code == unknown.status_code == garbage.status_code == 202
        assert known.json() == unknown.json() == garbage.json() == {"ok": True}


async def test_reset_password_changes_the_password_with_a_good_token() -> None:
    backend = Backend()
    client = await _client(backend)
    _post(client, "register", FORM)
    _post(client, "verify-email", {"token": await backend.token("verify_email")})
    assert (_post(client, "forgot-password", {"email": EMAIL})).status_code == 202
    assert backend.queued()[-1] == PASSWORD_RESET_REQUESTED.type
    token = await backend.token("reset_password")

    weak = _post(client, "reset-password", {"token": token, "password": "weak"})
    assert weak.status_code == 400
    done = _post(client, "reset-password", {"token": token, "password": "Brand-New-Pass-7"})
    assert done.status_code == 200
    user = await backend.users.get_by_email(EMAIL)
    assert user is not None
    assert backend.credentials.hashes[user.id] == "plain$Brand-New-Pass-7"
    assert backend.queued()[-1] == PASSWORD_CHANGED.type
    reused = _post(client, "reset-password", {"token": token, "password": "Another-Pass-88"})
    assert reused.status_code == 400


def test_the_worker_has_a_handler_for_every_account_event() -> None:
    handlers = build_handlers(Settings(env="local"))
    assert set(handlers) == {
        EMAIL_REQUESTED.type,
        INVITATION_REQUESTED.type,
        ORGANIZATION_INVITATION_REQUESTED.type,
        VERIFICATION_REQUESTED.type,
        PASSWORD_RESET_REQUESTED.type,
        DUPLICATE_REGISTRATION.type,
        PASSWORD_CHANGED.type,
    }


async def test_an_invitation_is_previewed_and_accepted_by_a_new_person() -> None:
    backend = Backend()
    client = await _client(backend)
    tenant_id = backend.desk.offer("invite-token", "new.person@example.test")

    preview = _post(client, "invitations/preview", {"token": "invite-token"})
    assert preview.status_code == 200
    assert preview.json() == {
        "organization_name": "Example Clinic",
        "email": "new.person@example.test",
        "role": "member",
        "needs_account": True,
    }

    weak = _post(client, "invitations/accept", {"token": "invite-token", "full_name": "New"})
    assert weak.status_code == 400
    assert backend.users.rows == {}

    accepted = _post(
        client,
        "invitations/accept",
        {
            "token": "invite-token",
            "full_name": "New Person",
            "password": PASSWORD,
            "accept_terms": True,
            "terms_version": TERMS_VERSION,
        },
    )
    assert accepted.status_code == 200
    user = await backend.users.get_by_email("new.person@example.test")
    assert user is not None and user.is_verified
    assert backend.desk.accepted == [(tenant_id, user.id, "member")]

    again = _post(client, "invitations/accept", {"token": "invite-token"})
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_token"
    assert (_post(client, "invitations/preview", {"token": "nope"})).status_code == 400


async def test_registering_through_an_invitation_from_staff_skips_email_verification() -> None:
    backend = Backend()
    client = await _client(backend)
    backend.staff_invitations.offer("staff-invite", EMAIL)

    preview = _post(client, "organization-invitations/preview", {"token": "staff-invite"})
    assert preview.status_code == 200
    assert preview.json() == {
        "email": EMAIL,
        "organization_name": "Example Clinic",
        "organization_type": "clinic",
    }

    other = _post(
        client,
        "register",
        {**FORM, "email": "someone.else@example.test", "invitation_token": "staff-invite"},
    )
    assert other.status_code == 400
    assert "invitation was sent to" in other.json()["error"]["message"]
    assert backend.users.rows == {}

    response = _post(client, "register", {**FORM, "invitation_token": "staff-invite"})
    assert response.status_code == 202
    assert response.json() == {"ok": True, "verified": True}
    user = await backend.users.get_by_email(EMAIL)
    assert user is not None and user.is_verified
    assert backend.organizations.status[user.id] == "onboarding"
    assert backend.staff_invitations.closed == ["staff-invite"]
    assert backend.queued() == []

    used = _post(
        client,
        "register",
        {**FORM, "email": "p9@example.test", "invitation_token": "staff-invite"},
    )
    assert used.status_code == 400
    assert used.json()["error"]["code"] == "invalid_token"
    assert (_post(client, "organization-invitations/preview", {"token": "x"})).status_code == 400
