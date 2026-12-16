"""HTTP tests for sign-up, email verification, password reset and invitations.

Sign-up and verification run on the control plane (D34); reset and invitations run in one
organization's database, named by its code (D30, D33). Both are swapped for in-memory stores.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from connect.hosts.api.app import create_app
from connect.hosts.continuous_worker.handlers import build_handlers
from connect.modules.identity.api import routes
from connect.modules.identity.api.dependencies import (
    AccountHandlers,
    IdentityRuntime,
    OrganizationHandlers,
    get_account_handlers,
)
from connect.modules.identity.application.invitations import Invitations
from connect.modules.identity.application.registration import (
    AccountPolicy,
    ForgotPassword,
    IssueToken,
    IssueVerification,
    Register,
    ResendVerification,
    ResetPassword,
    VerifyEmail,
    new_owner,
)
from connect.modules.identity.domain.registration import TERMS_VERSION
from connect.modules.identity.tests.fakes import (
    MemoryCredentials,
    MemoryDesk,
    MemoryEvents,
    MemoryOrganizationDesk,
    MemoryOutbox,
    MemoryPending,
    MemoryRegistrar,
    MemorySessions,
    MemoryTokens,
    MemoryUsers,
    PlainHasher,
)
from connect.modules.orders.domain.events import ORDER_CREATED, ORDER_STATUS_CHANGED
from connect.platform.common.errors import tenant_not_found
from connect.platform.config.settings import Settings
from connect.platform.messaging.contracts import (
    EMAIL_REQUESTED,
    INVITATION_REQUESTED,
    ORGANIZATION_INVITATION_REQUESTED,
    PASSWORD_CHANGED,
    PASSWORD_RESET_REQUESTED,
    VERIFICATION_REQUESTED,
)
from connect.platform.tenancy.registry import TenantRecord

ORIGIN = "http://localhost:5173"
HEADERS = {"origin": ORIGIN}
EMAIL = "sam@exampleclinic.test"
PASSWORD = "Correct-Horse-42"
CODE = "CA-TEST2345"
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
    # Control plane.
    pending: MemoryPending = field(default_factory=MemoryPending)
    signup_events: MemoryEvents = field(default_factory=MemoryEvents)
    control_outbox: MemoryOutbox = field(default_factory=MemoryOutbox)
    organizations: MemoryRegistrar = field(default_factory=MemoryRegistrar)
    staff_invitations: MemoryOrganizationDesk = field(default_factory=MemoryOrganizationDesk)
    # The organization's own database.
    users: MemoryUsers = field(default_factory=MemoryUsers)
    credentials: MemoryCredentials = field(default_factory=MemoryCredentials)
    sessions: MemorySessions = field(default_factory=MemorySessions)
    tokens: MemoryTokens = field(default_factory=MemoryTokens)
    events: MemoryEvents = field(default_factory=MemoryEvents)
    outbox: MemoryOutbox = field(default_factory=MemoryOutbox)
    desk: MemoryDesk = field(default_factory=MemoryDesk)
    hasher: PlainHasher = field(default_factory=PlainHasher)
    tenant_id: UUID = field(default_factory=uuid4)

    def handlers(self) -> AccountHandlers:
        return AccountHandlers(
            register=Register(
                pending=self.pending,
                events=self.signup_events,
                hasher=self.hasher,
                organizations=self.organizations,
                outbox=self.control_outbox,
                policy=POLICY,
                invitations=self.staff_invitations,
            ),
            resend_verification=ResendVerification(
                pending=self.pending,
                events=self.signup_events,
                outbox=self.control_outbox,
                policy=POLICY,
            ),
            verify_email=VerifyEmail(
                pending=self.pending, events=self.signup_events, organizations=self.organizations
            ),
            organization_invitations=self.staff_invitations,
        )

    def organization(self) -> OrganizationHandlers:
        record = TenantRecord(
            id=self.tenant_id,
            key="texampleclinic",
            status="active",
            database_name="t_texampleclinic",
            database_reference="tenants/texampleclinic/db",
            credential_generation=1,
            schema_version="t_0003",
            pooled_endpoint_ref="",
            direct_endpoint_ref="",
            code=CODE,
            name="Example Clinic",
            lifecycle_status="onboarding",
        )

        async def commit() -> None:
            return None

        return OrganizationHandlers(
            organization=record,
            forgot_password=ForgotPassword(
                users=self.users,
                events=self.events,
                outbox=self.outbox,
                policy=POLICY,
                tenant_id=self.tenant_id,
                organization_code=CODE,
            ),
            reset_password=ResetPassword(
                users=self.users,
                credentials=self.credentials,
                tokens=self.tokens,
                sessions=self.sessions,
                events=self.events,
                hasher=self.hasher,
                outbox=self.outbox,
                tenant_id=self.tenant_id,
            ),
            invitations=Invitations(
                users=self.users,
                credentials=self.credentials,
                sessions=self.sessions,
                events=self.events,
                hasher=self.hasher,
                desk=self.desk,
            ),
            users=self.users,
            commit=commit,
        )

    def sign_up_emails(self) -> list[str]:
        return [event_type for _t, event_type, _p in self.control_outbox.events]

    def queued(self) -> list[str]:
        return [event_type for _t, event_type, _p in self.outbox.events]

    async def verification_token(self) -> str:
        pending = next(iter(self.pending.rows.values()))
        issued = await IssueVerification(pending=self.pending).execute(pending.id)
        assert issued is not None
        return issued[1]

    async def owner(self) -> UUID:
        """A verified sign-up whose database exists: the worker has seeded the owner."""
        pending = next(iter(self.pending.rows.values()))
        await self.pending.mark_verified(pending.id, now=pending.created_at)
        pending = next(iter(self.pending.rows.values()))
        await self.users.add(new_owner(pending, now=pending.created_at))
        await self.credentials.set_hash(pending.id, pending.password_hash, now=pending.created_at)
        return pending.id


@pytest.fixture
def backend(monkeypatch: pytest.MonkeyPatch) -> Backend:
    found = Backend()

    @asynccontextmanager
    async def organization_handlers(
        _runtime: IdentityRuntime, _settings: Settings, code: str
    ) -> AsyncGenerator[OrganizationHandlers]:
        if code.strip().upper() != CODE:
            raise tenant_not_found()
        yield found.organization()

    monkeypatch.setattr(routes, "organization_handlers", organization_handlers)
    return found


def _client(backend: Backend) -> TestClient:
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


def test_the_form_options_are_public(backend: Backend) -> None:
    client = _client(backend)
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


def test_a_sign_up_is_accepted_and_waits_for_verification(backend: Backend) -> None:
    response = _post(_client(backend), "register", FORM)
    assert response.status_code == 202
    assert response.json() == {"ok": True, "verified": False}
    assert len(backend.pending.rows) == 1
    assert backend.users.rows == {}
    assert backend.sign_up_emails() == [VERIFICATION_REQUESTED.type]
    assert "set-cookie" not in response.headers


def test_the_same_address_may_sign_up_another_organization(backend: Backend) -> None:
    client = _client(backend)
    first = _post(client, "register", FORM)
    second = _post(client, "register", {**FORM, "organization_name": "Another Clinic"})
    assert (first.status_code, first.json()) == (second.status_code, second.json())
    assert len(backend.pending.rows) == 2


def test_a_bad_form_gets_a_plain_message_and_creates_nothing(backend: Backend) -> None:
    client = _client(backend)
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
    assert backend.pending.rows == {}


def test_registration_from_another_site_is_refused(backend: Backend) -> None:
    client = _client(backend)
    forged = client.post(
        "/api/v1/auth/register", json=FORM, headers={"origin": "https://evil.example"}
    )
    assert forged.status_code == 403
    assert backend.pending.rows == {}


def test_registration_is_rate_limited_per_address(backend: Backend) -> None:
    client = _client(backend)
    for index in range(5):
        assert (
            _post(client, "register", {**FORM, "email": f"p{index}@example.test"})
        ).status_code == 202
    limited = _post(client, "register", {**FORM, "email": "p5@example.test"})
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == "rate_limited"


async def test_verify_email_accepts_a_good_token_once(backend: Backend) -> None:
    client = _client(backend)
    _post(client, "register", FORM)
    token = await backend.verification_token()
    assert (_post(client, "verify-email", {"token": token})).status_code == 200
    again = _post(client, "verify-email", {"token": token})
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_token"
    pending = next(iter(backend.pending.rows.values()))
    assert pending.is_verified
    assert backend.organizations.status[pending.tenant_id] == "onboarding"


def test_resend_and_forgot_answer_the_same_for_any_address(backend: Backend) -> None:
    client = _client(backend)
    _post(client, "register", FORM)
    for path, extra in (("resend-verification", {}), ("forgot-password", {"organization": CODE})):
        known = _post(client, path, {"email": EMAIL, **extra})
        unknown = _post(client, path, {"email": "nobody@example.test", **extra})
        garbage = _post(client, path, {"email": "not an email", **extra})
        assert known.status_code == unknown.status_code == garbage.status_code == 202
        assert known.json() == unknown.json() == garbage.json() == {"ok": True}


def test_forgot_password_answers_the_same_for_an_unknown_organization(backend: Backend) -> None:
    client = _client(backend)
    real = _post(client, "forgot-password", {"organization": CODE, "email": EMAIL})
    made_up = _post(client, "forgot-password", {"organization": "CA-NOPE0000", "email": EMAIL})
    assert (real.status_code, real.json()) == (made_up.status_code, made_up.json())


async def test_reset_password_changes_the_password_with_a_good_token(backend: Backend) -> None:
    client = _client(backend)
    _post(client, "register", FORM)
    user_id = await backend.owner()
    assert (
        _post(client, "forgot-password", {"organization": CODE, "email": EMAIL})
    ).status_code == 202
    assert backend.queued()[-1] == PASSWORD_RESET_REQUESTED.type
    token = await IssueToken(tokens=backend.tokens).execute(user_id, "reset_password")

    body = {"organization": CODE, "token": token}
    weak = _post(client, "reset-password", {**body, "password": "weak"})
    assert weak.status_code == 400
    done = _post(client, "reset-password", {**body, "password": "Brand-New-Pass-7"})
    assert done.status_code == 200
    assert backend.credentials.hashes[user_id] == "plain$Brand-New-Pass-7"
    assert backend.queued()[-1] == PASSWORD_CHANGED.type
    reused = _post(client, "reset-password", {**body, "password": "Another-Pass-88"})
    assert reused.status_code == 400
    unknown = _post(
        client,
        "reset-password",
        {"organization": "CA-NOPE0000", "token": token, "password": "Brand-New-Pass-7"},
    )
    assert unknown.status_code == 404


def test_the_worker_has_a_handler_for_every_account_event_and_order_message() -> None:
    handlers = build_handlers(Settings(env="local"))
    assert set(handlers) == {
        EMAIL_REQUESTED.type,
        INVITATION_REQUESTED.type,
        ORGANIZATION_INVITATION_REQUESTED.type,
        VERIFICATION_REQUESTED.type,
        PASSWORD_RESET_REQUESTED.type,
        PASSWORD_CHANGED.type,
        ORDER_CREATED,
        ORDER_STATUS_CHANGED,
        "importing.analyze.requested",
        "importing.commit.requested",
    }


async def test_an_invitation_is_previewed_and_accepted_by_a_new_person(backend: Backend) -> None:
    client = _client(backend)
    tenant_id = backend.desk.offer("invite-token", "new.person@example.test")

    preview = _post(client, "invitations/preview", {"organization": CODE, "token": "invite-token"})
    assert preview.status_code == 200
    assert preview.json() == {
        "organization_name": "Example Clinic",
        "email": "new.person@example.test",
        "role": "member",
        "needs_account": True,
    }

    weak = _post(
        client,
        "invitations/accept",
        {"organization": CODE, "token": "invite-token", "full_name": "New"},
    )
    assert weak.status_code == 400
    assert backend.users.rows == {}

    accepted = _post(
        client,
        "invitations/accept",
        {
            "organization": CODE,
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

    again = _post(client, "invitations/accept", {"organization": CODE, "token": "invite-token"})
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_token"
    missing = _post(client, "invitations/preview", {"organization": CODE, "token": "nope"})
    assert missing.status_code == 400


def test_registering_through_an_invitation_from_staff_skips_email_verification(
    backend: Backend,
) -> None:
    client = _client(backend)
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
    assert backend.pending.rows == {}

    response = _post(client, "register", {**FORM, "invitation_token": "staff-invite"})
    assert response.status_code == 202
    assert response.json() == {"ok": True, "verified": True}
    pending = next(iter(backend.pending.rows.values()))
    assert pending.is_verified
    assert backend.organizations.status[pending.tenant_id] == "onboarding"
    assert backend.staff_invitations.closed == ["staff-invite"]
    assert backend.sign_up_emails() == []

    used = _post(
        client,
        "register",
        {**FORM, "email": "p9@example.test", "invitation_token": "staff-invite"},
    )
    assert used.status_code == 400
    assert used.json()["error"]["code"] == "invalid_token"
    assert (_post(client, "organization-invitations/preview", {"token": "x"})).status_code == 400
