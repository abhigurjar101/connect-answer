"""Sign-up, email verification, and password reset rules."""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest

from connect.modules.identity.application.commands import RegisterCommand, SignInCommand
from connect.modules.identity.application.emails import (
    duplicate_registration_email,
    password_reset_email,
    verification_email,
)
from connect.modules.identity.application.registration import (
    ACCOUNT_REGISTERED,
    AccountPolicy,
    IssueToken,
    Register,
    RequestAccountEmail,
    ResetPassword,
    VerifyEmail,
)
from connect.modules.identity.application.services import ResolveSession, SignIn, SignInPolicy
from connect.modules.identity.domain.registration import (
    TERMS_VERSION,
    normalize_phone,
    validate_password,
)
from connect.modules.identity.domain.session import hash_token
from connect.modules.identity.domain.token import TokenPurpose
from connect.modules.identity.tests.fakes import (
    MemoryCredentials,
    MemoryEvents,
    MemoryOutbox,
    MemoryRegistrar,
    MemorySessions,
    MemoryTokens,
    MemoryUsers,
    PlainHasher,
)
from connect.platform.common.errors import RateLimitedError, ValidationError
from connect.platform.messaging.contracts import (
    DUPLICATE_REGISTRATION,
    PASSWORD_CHANGED,
    PASSWORD_RESET_REQUESTED,
    VERIFICATION_REQUESTED,
)

NOW = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)
EMAIL = "sam@exampleclinic.test"
PASSWORD = "Correct-Horse-42"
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
    users: MemoryUsers = field(default_factory=MemoryUsers)
    credentials: MemoryCredentials = field(default_factory=MemoryCredentials)
    sessions: MemorySessions = field(default_factory=MemorySessions)
    tokens: MemoryTokens = field(default_factory=MemoryTokens)
    events: MemoryEvents = field(default_factory=MemoryEvents)
    hasher: PlainHasher = field(default_factory=PlainHasher)
    organizations: MemoryRegistrar = field(default_factory=MemoryRegistrar)
    outbox: MemoryOutbox = field(default_factory=MemoryOutbox)
    clock: Clock = field(default_factory=Clock)

    def register(self, **changes: Any) -> None:
        Register(
            users=self.users,
            credentials=self.credentials,
            events=self.events,
            hasher=self.hasher,
            organizations=self.organizations,
            outbox=self.outbox,
            policy=POLICY,
            clock=self.clock,
        ).execute(_form(**changes))

    def emails(self) -> RequestAccountEmail:
        return RequestAccountEmail(
            users=self.users,
            events=self.events,
            outbox=self.outbox,
            policy=POLICY,
            clock=self.clock,
        )

    def issue(self, user_id: UUID, purpose: TokenPurpose) -> str:
        return IssueToken(tokens=self.tokens, clock=self.clock).execute(user_id, purpose)

    def verify(self, token: str) -> bool:
        return VerifyEmail(
            users=self.users,
            tokens=self.tokens,
            events=self.events,
            organizations=self.organizations,
            clock=self.clock,
        ).execute(token)

    def reset(self, token: str, password: str) -> bool:
        return ResetPassword(
            users=self.users,
            credentials=self.credentials,
            tokens=self.tokens,
            sessions=self.sessions,
            events=self.events,
            hasher=self.hasher,
            outbox=self.outbox,
            clock=self.clock,
        ).execute(token, password)

    def sign_in(self, password: str = PASSWORD) -> tuple[str, str]:
        result = SignIn(
            users=self.users,
            credentials=self.credentials,
            sessions=self.sessions,
            events=self.events,
            hasher=self.hasher,
            policy=SIGN_IN,
            clock=self.clock,
        ).execute(SignInCommand(email=EMAIL, password=password, client_key="203.0.113.5"))
        return result.outcome, result.token

    def queued(self) -> list[str]:
        return [event_type for _tenant, event_type, _payload in self.outbox.events]

    def the_user(self) -> UUID:
        user = self.users.get_by_email(EMAIL)
        assert user is not None
        return user.id

    def registered_and_verified(self) -> UUID:
        self.register()
        user_id = self.the_user()
        assert self.verify(self.issue(user_id, "verify_email")) is True
        return user_id


def test_registration_creates_the_account_the_organization_and_asks_for_verification() -> None:
    world = World()
    world.register(email="  Sam@ExampleClinic.TEST ")
    user = world.users.get_by_email(EMAIL)
    assert user is not None
    assert user.full_name == "Sam Rivera"
    assert user.phone == "+17035550142"
    assert user.is_verified is False
    assert user.terms_version == TERMS_VERSION
    assert user.terms_accepted_at == NOW
    assert world.credentials.hashes[user.id] == f"plain${PASSWORD}"
    assert world.organizations.opened == [("Example Clinic", "clinic", user.id)]
    assert world.organizations.status[user.id] == "pending_verification"
    assert world.queued() == [VERIFICATION_REQUESTED.type]
    assert ACCOUNT_REGISTERED in world.events.types()


def test_the_queued_event_names_the_user_and_carries_no_secret() -> None:
    world = World()
    world.register()
    tenant_id, _event_type, payload = world.outbox.events[0]
    assert tenant_id is None
    assert payload == {"user_id": str(world.the_user())}


def test_a_new_account_cannot_sign_in_until_the_email_is_verified() -> None:
    world = World()
    world.register()
    assert world.sign_in()[0] == "unverified"
    assert world.verify(world.issue(world.the_user(), "verify_email")) is True
    assert world.sign_in()[0] == "signed_in"
    assert world.organizations.status[world.the_user()] == "onboarding"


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
def test_a_bad_form_is_refused_and_nothing_is_created(changes: dict[str, Any]) -> None:
    world = World()
    with pytest.raises(ValidationError):
        world.register(**changes)
    assert world.users.rows == {}
    assert world.organizations.opened == []
    assert world.queued() == []


def test_a_bad_form_is_refused_the_same_way_when_the_email_is_already_registered() -> None:
    world = World()
    world.registered_and_verified()
    with pytest.raises(ValidationError):
        world.register(organization_type="spaceship")
    with pytest.raises(ValidationError):
        world.register(password="weak")


def test_registering_a_known_email_creates_nothing_and_tells_the_owner_by_email() -> None:
    world = World()
    user_id = world.registered_and_verified()
    world.register(organization_name="Second Clinic", password="Another-Pass-99")
    assert len(world.users.rows) == 1
    assert len(world.organizations.opened) == 1
    assert world.credentials.hashes[user_id] == f"plain${PASSWORD}"
    assert world.queued()[-1] == DUPLICATE_REGISTRATION.type


def test_registering_again_before_verifying_sends_the_verification_link_again() -> None:
    world = World()
    world.register()
    world.register()
    assert len(world.users.rows) == 1
    assert world.queued() == [VERIFICATION_REQUESTED.type, VERIFICATION_REQUESTED.type]


def test_one_address_cannot_register_without_limit() -> None:
    world = World()
    for index in range(5):
        world.register(email=f"person{index}@example.test")
    with pytest.raises(RateLimitedError):
        world.register(email="person5@example.test")
    world.clock.advance(hours=1, minutes=1)
    world.register(email="person5@example.test")


def test_a_mailbox_gets_at_most_three_account_emails_an_hour() -> None:
    world = World()
    world.register()
    for _ in range(5):
        world.emails().resend_verification(email=EMAIL, client_key="198.51.100.9")
    assert world.queued().count(VERIFICATION_REQUESTED.type) == 3


def test_resend_does_nothing_for_an_unknown_or_verified_address() -> None:
    world = World()
    world.emails().resend_verification(email="nobody@example.test", client_key="k")
    world.emails().resend_verification(email="not an email", client_key="k")
    assert world.queued() == []
    world.registered_and_verified()
    before = len(world.queued())
    world.clock.advance(hours=2)
    world.emails().resend_verification(email=EMAIL, client_key="k")
    assert len(world.queued()) == before


def test_a_verification_link_works_once() -> None:
    world = World()
    world.register()
    token = world.issue(world.the_user(), "verify_email")
    assert world.verify(token) is True
    assert world.verify(token) is False
    assert world.verify("") is False
    assert world.verify("made-up") is False


def test_a_verification_link_expires_after_a_day() -> None:
    world = World()
    world.register()
    token = world.issue(world.the_user(), "verify_email")
    world.clock.advance(hours=24, minutes=1)
    assert world.verify(token) is False
    assert world.sign_in()[0] == "unverified"


def test_a_newer_link_retires_the_older_one() -> None:
    world = World()
    world.register()
    first = world.issue(world.the_user(), "verify_email")
    second = world.issue(world.the_user(), "verify_email")
    assert world.verify(first) is False
    assert world.verify(second) is True


def test_only_the_hash_of_an_emailed_token_is_stored() -> None:
    world = World()
    world.register()
    token = world.issue(world.the_user(), "verify_email")
    assert token not in world.tokens.hashes
    assert hash_token(token) in world.tokens.hashes


def test_a_reset_link_cannot_verify_and_a_verify_link_cannot_reset() -> None:
    world = World()
    world.register()
    user_id = world.the_user()
    assert world.verify(world.issue(user_id, "reset_password")) is False
    assert world.reset(world.issue(user_id, "verify_email"), "Brand-New-Pass-7") is False


def test_forgot_password_queues_a_reset_for_a_verified_account_only() -> None:
    world = World()
    world.emails().forgot_password(email="nobody@example.test", client_key="k")
    assert world.queued() == []
    world.register()
    world.emails().forgot_password(email=EMAIL, client_key="k")
    assert world.queued()[-1] == VERIFICATION_REQUESTED.type
    world.verify(world.issue(world.the_user(), "verify_email"))
    world.emails().forgot_password(email=EMAIL.upper(), client_key="k")
    assert world.queued()[-1] == PASSWORD_RESET_REQUESTED.type


def test_reset_sets_the_password_ends_every_session_and_tells_the_person() -> None:
    world = World()
    user_id = world.registered_and_verified()
    _outcome, session_token = world.sign_in()
    token = world.issue(user_id, "reset_password")

    assert world.reset(token, "Brand-New-Pass-7") is True
    assert world.credentials.hashes[user_id] == "plain$Brand-New-Pass-7"
    resolved = ResolveSession(
        users=world.users, sessions=world.sessions, policy=SIGN_IN, clock=world.clock
    ).execute(session_token)
    assert resolved is None
    assert world.queued()[-1] == PASSWORD_CHANGED.type
    assert world.sign_in()[0] == "invalid"
    assert world.sign_in("Brand-New-Pass-7")[0] == "signed_in"
    assert world.reset(token, "Another-New-Pass-8") is False


def test_a_weak_new_password_is_refused_and_the_link_still_works() -> None:
    world = World()
    user_id = world.registered_and_verified()
    token = world.issue(user_id, "reset_password")
    with pytest.raises(ValidationError):
        world.reset(token, "weak")
    assert world.reset(token, "Brand-New-Pass-7") is True


def test_a_reset_link_expires_after_an_hour() -> None:
    world = World()
    user_id = world.registered_and_verified()
    token = world.issue(user_id, "reset_password")
    world.clock.advance(minutes=61)
    assert world.reset(token, "Brand-New-Pass-7") is False


def test_a_password_reset_lifts_the_sign_in_lock() -> None:
    world = World()
    user_id = world.registered_and_verified()
    for _ in range(5):
        world.sign_in("Wrong-Password-1")
    assert world.sign_in()[0] == "throttled"
    world.clock.advance(seconds=1)
    assert world.reset(world.issue(user_id, "reset_password"), "Brand-New-Pass-7") is True
    assert world.sign_in("Brand-New-Pass-7")[0] == "signed_in"


def test_password_rules() -> None:
    assert validate_password(PASSWORD, email=EMAIL) == PASSWORD
    for bad in [
        "Short1a",
        "x" * 129 + "A1",
        "nouppercase1234",
        "NOLOWERCASE1234",
        "NoDigitsHereAtAll",
    ]:
        with pytest.raises(ValidationError):
            validate_password(bad, email=EMAIL)
    with pytest.raises(ValidationError):
        validate_password("Sam1@example.test", email="sam1@example.test")


def test_phone_numbers_are_normalized() -> None:
    assert normalize_phone("(703) 555-0142") == "+17035550142"
    assert normalize_phone("703.555.0142") == "+17035550142"
    assert normalize_phone("+44 20 7946 0958") == "+442079460958"
    for bad in ["", "12345", "call me", "+1 (703) 555-01x2"]:
        with pytest.raises(ValidationError):
            normalize_phone(bad)


def test_email_links_keep_the_token_out_of_the_request_path() -> None:
    verify = verification_email(
        full_name="Sam Rivera", web_base_url="https://app.example.test/", token="TOKEN"
    )
    reset = password_reset_email(
        full_name="Sam Rivera", web_base_url="https://app.example.test", token="TOKEN"
    )
    assert "https://app.example.test/verify-email#token=TOKEN" in verify.body
    assert "https://app.example.test/reset-password#token=TOKEN" in reset.body
    assert "?token=" not in verify.body + reset.body
    assert verify.body.startswith("Hello Sam,")
    duplicate = duplicate_registration_email(full_name="", web_base_url="https://app.example.test")
    assert duplicate.body.startswith("Hello,")
    assert "TOKEN" not in duplicate.body
