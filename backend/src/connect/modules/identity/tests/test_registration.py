"""Sign-up, email verification, and password reset rules.

A sign-up waits in the control plane until the owner verifies (D34); the owner's account then
appears in the organization's own database, where password reset happens (D30).
"""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from connect.modules.identity.application.commands import RegisterCommand, SignInCommand
from connect.modules.identity.application.emails import password_reset_email, verification_email
from connect.modules.identity.application.registration import (
    ACCOUNT_REGISTERED,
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
from connect.modules.identity.application.services import ResolveSession, SignIn, SignInPolicy
from connect.modules.identity.domain.registration import (
    TERMS_VERSION,
    PendingRegistration,
    normalize_phone,
    validate_password,
)
from connect.modules.identity.domain.session import hash_token
from connect.modules.identity.domain.token import TokenPurpose
from connect.modules.identity.tests.fakes import (
    MemoryCredentials,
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
from connect.platform.common.errors import RateLimitedError, ValidationError
from connect.platform.messaging.contracts import (
    PASSWORD_CHANGED,
    PASSWORD_RESET_REQUESTED,
    VERIFICATION_REQUESTED,
)

NOW = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)
EMAIL = "sam@exampleclinic.test"
PASSWORD = "Correct-Horse-42"
CODE = "CA-TEST2345"
POLICY = AccountPolicy()
SIGN_IN = SignInPolicy()


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now = self.now + timedelta(**kwargs)


def _form(**changes: Any) -> RegisterCommand:
    base = RegisterCommand(
        organization_name="Example Clinic",
        organization_type="clinic",
        full_name="Sam Rivera",
        email=EMAIL,
        phone="(703) 555-0142",
        password=PASSWORD,
        accept_terms=True,
        terms_version=TERMS_VERSION,
        client_key="203.0.113.5",
    )
    return replace(base, **changes)


@dataclass
class World:
    # The control plane: sign-ups wait here until verified.
    pending: MemoryPending = field(default_factory=MemoryPending)
    signup_events: MemoryEvents = field(default_factory=MemoryEvents)
    control_outbox: MemoryOutbox = field(default_factory=MemoryOutbox)
    organizations: MemoryRegistrar = field(default_factory=MemoryRegistrar)
    staff_invitations: MemoryOrganizationDesk = field(default_factory=MemoryOrganizationDesk)
    # The organization's own database, once it exists.
    users: MemoryUsers = field(default_factory=MemoryUsers)
    credentials: MemoryCredentials = field(default_factory=MemoryCredentials)
    sessions: MemorySessions = field(default_factory=MemorySessions)
    tokens: MemoryTokens = field(default_factory=MemoryTokens)
    events: MemoryEvents = field(default_factory=MemoryEvents)
    outbox: MemoryOutbox = field(default_factory=MemoryOutbox)
    hasher: PlainHasher = field(default_factory=PlainHasher)
    clock: Clock = field(default_factory=Clock)
    tenant_id: UUID = field(default_factory=uuid4)

    async def register(self, **changes: Any) -> bool:
        return await Register(
            pending=self.pending,
            events=self.signup_events,
            hasher=self.hasher,
            organizations=self.organizations,
            outbox=self.control_outbox,
            policy=POLICY,
            invitations=self.staff_invitations,
            clock=self.clock,
        ).execute(_form(**changes))

    async def resend(self, email: str = EMAIL) -> None:
        await ResendVerification(
            pending=self.pending,
            events=self.signup_events,
            outbox=self.control_outbox,
            policy=POLICY,
            clock=self.clock,
        ).execute(email=email, client_key="203.0.113.5")

    async def verification_link(self, pending_id: UUID | None = None) -> str:
        """What the worker does when it sends the verification email."""
        target = pending_id or (await self.the_pending()).id
        issued = await IssueVerification(pending=self.pending, clock=self.clock).execute(target)
        assert issued is not None
        return issued[1]

    async def verify(self, token: str) -> bool:
        return await VerifyEmail(
            pending=self.pending,
            events=self.signup_events,
            organizations=self.organizations,
            clock=self.clock,
        ).execute(token)

    async def seed(self) -> UUID:
        """What the worker does once the organization's database exists."""
        pending = await self.the_pending()
        assert pending.is_verified
        await self.users.add(new_owner(pending, now=self.clock()))
        await self.credentials.set_hash(pending.id, pending.password_hash, now=self.clock())
        await self.pending.delete(pending.id)
        return pending.id

    async def forgot(self, email: str = EMAIL) -> None:
        await ForgotPassword(
            users=self.users,
            events=self.events,
            outbox=self.outbox,
            policy=POLICY,
            tenant_id=self.tenant_id,
            organization_code=CODE,
            clock=self.clock,
        ).execute(email=email, client_key="203.0.113.5")

    async def issue(self, user_id: UUID, purpose: TokenPurpose) -> str:
        return await IssueToken(tokens=self.tokens, clock=self.clock).execute(user_id, purpose)

    async def reset(self, token: str, password: str) -> bool:
        return await ResetPassword(
            users=self.users,
            credentials=self.credentials,
            tokens=self.tokens,
            sessions=self.sessions,
            events=self.events,
            hasher=self.hasher,
            outbox=self.outbox,
            tenant_id=self.tenant_id,
            clock=self.clock,
        ).execute(token, password)

    async def sign_in(self, password: str = PASSWORD) -> tuple[str, str]:
        result = await SignIn(
            users=self.users,
            credentials=self.credentials,
            sessions=self.sessions,
            events=self.events,
            hasher=self.hasher,
            policy=SIGN_IN,
            clock=self.clock,
        ).execute(SignInCommand(email=EMAIL, password=password, client_key="203.0.113.5"))
        return result.outcome, result.token

    def sign_up_emails(self) -> list[str]:
        return [event_type for _t, event_type, _p in self.control_outbox.events]

    def queued(self) -> list[str]:
        return [event_type for _t, event_type, _p in self.outbox.events]

    async def the_pending(self) -> PendingRegistration:
        found = next(iter(self.pending.rows.values()), None)
        assert found is not None
        return found

    async def owner(self) -> UUID:
        await self.register()
        assert await self.verify(await self.verification_link()) is True
        return await self.seed()


async def test_a_sign_up_opens_the_organization_and_waits_for_verification() -> None:
    world = World()
    assert await world.register(email="  Sam@ExampleClinic.TEST ") is False
    pending = await world.the_pending()
    assert (pending.email, pending.full_name, pending.phone) == (
        EMAIL,
        "Sam Rivera",
        "+17035550142",
    )
    assert pending.password_hash == f"plain${PASSWORD}"
    assert (pending.terms_version, pending.terms_accepted_at) == (TERMS_VERSION, NOW)
    assert pending.is_verified is False
    assert world.organizations.status[pending.tenant_id] == "pending_verification"
    # No account and no database yet (D22, D34).
    assert world.users.rows == {}
    assert world.organizations.provisioning == []
    assert world.sign_up_emails() == [VERIFICATION_REQUESTED.type]
    assert ACCOUNT_REGISTERED in world.signup_events.types()


async def test_the_queued_event_names_the_sign_up_and_carries_no_secret() -> None:
    world = World()
    await world.register()
    tenant_id, _event_type, payload = world.control_outbox.events[0]
    assert tenant_id is None
    assert payload == {"pending_id": str((await world.the_pending()).id)}


async def test_verifying_starts_onboarding_and_the_owner_signs_in_once_the_database_exists() -> (
    None
):
    world = World()
    await world.register()
    tenant_id = (await world.the_pending()).tenant_id
    assert (await world.sign_in())[0] == "invalid"  # nothing to sign in to yet
    assert await world.verify(await world.verification_link()) is True
    assert world.organizations.status[tenant_id] == "onboarding"
    assert world.organizations.provisioning == [tenant_id]
    owner = await world.seed()
    user = await world.users.get(owner)
    assert user is not None and user.is_verified and user.email == EMAIL
    assert (await world.sign_in())[0] == "signed_in"
    assert world.pending.rows == {}


@pytest.mark.parametrize(
    "changes",
    [
        {"email": "not-an-email"},
        {"full_name": "S"},
        {"phone": "12345"},
        {"password": "short1A"},
        {"password": "alllowercase1234"},
        {"password": "NoNumbersInHere!"},
        {"accept_terms": False},
        {"terms_version": "2020-01-01"},
        {"organization_name": "  "},
        {"organization_type": "spaceship"},
    ],
)
async def test_a_bad_form_is_refused_and_nothing_is_created(changes: dict[str, Any]) -> None:
    world = World()
    with pytest.raises(ValidationError):
        await world.register(**changes)
    assert world.pending.rows == {}
    assert world.organizations.opened == []
    assert world.sign_up_emails() == []


async def test_the_same_address_may_open_another_organization() -> None:
    """One account per organization (D30): a second sign-up is a second organization."""
    world = World()
    await world.register()
    await world.register(organization_name="Second Clinic")
    assert len(world.pending.rows) == 2
    assert [name for name, _kind, _id in world.organizations.opened] == [
        "Example Clinic",
        "Second Clinic",
    ]
    assert world.sign_up_emails() == [VERIFICATION_REQUESTED.type] * 2


async def test_an_invitation_from_staff_proves_the_address() -> None:
    world = World()
    world.staff_invitations.offer("staff-token", EMAIL)
    assert await world.register(invitation_token="staff-token") is True
    pending = await world.the_pending()
    assert pending.is_verified
    assert world.organizations.status[pending.tenant_id] == "onboarding"
    assert world.staff_invitations.closed == ["staff-token"]
    assert world.sign_up_emails() == []


async def test_an_invitation_from_staff_is_for_its_own_address_only() -> None:
    world = World()
    world.staff_invitations.offer("staff-token", "someone@else.test")
    with pytest.raises(ValidationError):
        await world.register(invitation_token="staff-token")
    assert world.pending.rows == {}


async def test_one_address_cannot_register_without_limit() -> None:
    world = World()
    for _ in range(POLICY.max_registrations_per_client):
        await world.register(email=f"{uuid4().hex[:8]}@example.test")
    with pytest.raises(RateLimitedError):
        await world.register()


async def test_a_mailbox_gets_at_most_three_account_emails_an_hour() -> None:
    world = World()
    await world.register()
    for _ in range(4):
        await world.resend()
    assert world.sign_up_emails().count(VERIFICATION_REQUESTED.type) == 3


async def test_resend_does_nothing_for_an_unknown_or_verified_address() -> None:
    world = World()
    await world.resend("nobody@example.test")
    assert world.sign_up_emails() == []
    await world.owner()
    before = len(world.sign_up_emails())
    await world.resend()
    assert len(world.sign_up_emails()) == before


async def test_a_verification_link_works_once() -> None:
    world = World()
    await world.register()
    token = await world.verification_link()
    assert await world.verify(token) is True
    assert await world.verify(token) is False
    assert await world.verify("") is False
    assert await world.verify("made-up") is False


async def test_a_verification_link_expires_after_a_day() -> None:
    world = World()
    await world.register()
    token = await world.verification_link()
    world.clock.advance(hours=24, seconds=1)
    assert await world.verify(token) is False
    assert (await world.the_pending()).is_verified is False


async def test_a_newer_link_retires_the_older_one() -> None:
    world = World()
    await world.register()
    first = await world.verification_link()
    second = await world.verification_link()
    assert await world.verify(first) is False
    assert await world.verify(second) is True


async def test_only_the_hash_of_an_emailed_token_is_stored() -> None:
    world = World()
    await world.register()
    token = await world.verification_link()
    stored = list(world.pending.token_hashes.values())
    assert token not in stored and hash_token(token) in stored


async def test_forgot_password_queues_a_reset_naming_the_organization() -> None:
    world = World()
    await world.forgot("nobody@example.test")
    assert world.queued() == []
    owner = await world.owner()
    await world.forgot()
    tenant_id, event_type, payload = world.outbox.events[-1]
    assert event_type == PASSWORD_RESET_REQUESTED.type
    assert tenant_id == world.tenant_id
    assert payload == {"user_id": str(owner), "organization": CODE}


async def test_reset_sets_the_password_ends_every_session_and_tells_the_person() -> None:
    world = World()
    user_id = await world.owner()
    _outcome, session_token = await world.sign_in()
    token = await world.issue(user_id, "reset_password")
    assert await world.reset(token, "Brand-New-Pass-7") is True
    assert world.credentials.hashes[user_id] == "plain$Brand-New-Pass-7"
    resolved = await ResolveSession(
        users=world.users, sessions=world.sessions, policy=SIGN_IN, clock=world.clock
    ).execute(session_token)
    assert resolved is None
    assert world.queued()[-1] == PASSWORD_CHANGED.type
    assert world.outbox.events[-1][0] == world.tenant_id
    assert (await world.sign_in())[0] == "invalid"
    assert (await world.sign_in("Brand-New-Pass-7"))[0] == "signed_in"
    assert await world.reset(token, "Another-New-Pass-8") is False


async def test_a_verify_link_cannot_reset() -> None:
    world = World()
    user_id = await world.owner()
    assert (
        await world.reset(await world.issue(user_id, "verify_email"), "Brand-New-Pass-7") is False
    )


async def test_a_weak_new_password_is_refused_and_the_link_still_works() -> None:
    world = World()
    user_id = await world.owner()
    token = await world.issue(user_id, "reset_password")
    with pytest.raises(ValidationError):
        await world.reset(token, "weak")
    assert await world.reset(token, "Brand-New-Pass-7") is True


async def test_a_reset_link_expires_after_an_hour() -> None:
    world = World()
    user_id = await world.owner()
    token = await world.issue(user_id, "reset_password")
    world.clock.advance(hours=1, seconds=1)
    assert await world.reset(token, "Brand-New-Pass-7") is False


async def test_a_password_reset_lifts_the_sign_in_lock() -> None:
    world = World()
    user_id = await world.owner()
    for _ in range(SIGN_IN.max_failures_per_account):
        await world.sign_in("Wrong-Password-1")
    assert (await world.sign_in())[0] == "throttled"
    world.clock.advance(seconds=1)
    token = await world.issue(user_id, "reset_password")
    assert await world.reset(token, "Brand-New-Pass-7") is True
    assert (await world.sign_in("Brand-New-Pass-7"))[0] == "signed_in"


def test_password_rules() -> None:
    assert validate_password(PASSWORD, email=EMAIL) == PASSWORD
    for bad in ("short1A", "alllowercase1234", "ALLUPPERCASE1234", "NoNumbersInHere!"):
        with pytest.raises(ValidationError):
            validate_password(bad, email=EMAIL)
    with pytest.raises(ValidationError):
        validate_password("Sam@ExampleClinic.test1", email="sam@exampleclinic.test1")


def test_phone_numbers_are_normalized() -> None:
    assert normalize_phone("(703) 555-0142") == "+17035550142"
    assert normalize_phone("703.555.0142") == "+17035550142"
    assert normalize_phone("+44 20 7946 0958") == "+442079460958"
    with pytest.raises(ValidationError):
        normalize_phone("12345")


def test_email_links_keep_the_token_out_of_the_request_path() -> None:
    verify = verification_email(
        full_name="Sam Rivera", web_base_url="https://app.example.test/", token="TOKEN"
    )
    reset = password_reset_email(
        full_name="Sam Rivera",
        web_base_url="https://app.example.test",
        token="TOKEN",
        organization=CODE,
    )
    assert "https://app.example.test/verify-email#token=TOKEN" in verify.body
    assert f"https://app.example.test/reset-password#token=TOKEN&org={CODE}" in reset.body
    assert "?token=" not in verify.body + reset.body
    assert verify.body.startswith("Hello Sam,")
