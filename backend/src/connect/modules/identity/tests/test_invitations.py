"""Accepting an invitation: new people, existing accounts, and unverified accounts."""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

import pytest

from connect.modules.identity.application.commands import SignInCommand
from connect.modules.identity.application.invitations import (
    INVITATION_ACCEPTED,
    AcceptCommand,
    Invitations,
)
from connect.modules.identity.application.services import SignIn, SignInPolicy
from connect.modules.identity.domain.registration import TERMS_VERSION
from connect.modules.identity.tests.fakes import (
    MemoryCredentials,
    MemoryDesk,
    MemoryEvents,
    MemoryRegistrar,
    MemorySessions,
    MemoryUsers,
    PlainHasher,
    make_user,
)
from connect.platform.common.errors import ValidationError

NOW = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)
EMAIL = "new.person@example.test"
PASSWORD = "Correct-Horse-42"
TOKEN = "invite-token"


@dataclass
class World:
    users: MemoryUsers = field(default_factory=MemoryUsers)
    credentials: MemoryCredentials = field(default_factory=MemoryCredentials)
    sessions: MemorySessions = field(default_factory=MemorySessions)
    events: MemoryEvents = field(default_factory=MemoryEvents)
    hasher: PlainHasher = field(default_factory=PlainHasher)
    desk: MemoryDesk = field(default_factory=MemoryDesk)
    organizations: MemoryRegistrar = field(default_factory=MemoryRegistrar)

    @property
    def invitations(self) -> Invitations:
        return Invitations(
            users=self.users,
            credentials=self.credentials,
            sessions=self.sessions,
            events=self.events,
            hasher=self.hasher,
            desk=self.desk,
            organizations=self.organizations,
            clock=lambda: NOW,
        )

    def accept(self, **changes: object) -> bool:
        command = AcceptCommand(
            token=TOKEN,
            full_name="New Person",
            password=PASSWORD,
            accept_terms=True,
            terms_version=TERMS_VERSION,
        )
        return self.invitations.accept(replace(command, **changes))  # pyright: ignore[reportArgumentType]

    def sign_in(self, password: str) -> str:
        return (
            SignIn(
                users=self.users,
                credentials=self.credentials,
                sessions=self.sessions,
                events=self.events,
                hasher=self.hasher,
                policy=SignInPolicy(),
                clock=lambda: NOW,
            )
            .execute(SignInCommand(email=EMAIL, password=password, client_key="203.0.113.5"))
            .outcome
        )


def test_a_new_person_gets_a_verified_account_and_the_membership() -> None:
    world = World()
    tenant_id = world.desk.offer(TOKEN, EMAIL, role="admin")
    preview = world.invitations.preview(TOKEN)
    assert preview is not None
    assert (preview.organization_name, preview.email, preview.role) == (
        "Example Clinic",
        EMAIL,
        "admin",
    )
    assert preview.needs_account is True

    assert world.accept() is True
    user = world.users.get_by_email(EMAIL)
    assert user is not None
    assert user.is_verified
    assert user.full_name == "New Person"
    assert user.terms_version == TERMS_VERSION
    assert world.desk.accepted == [(tenant_id, user.id, "admin")]
    assert world.events.types() == [INVITATION_ACCEPTED]
    assert world.sign_in(PASSWORD) == "signed_in"


def test_the_account_uses_the_invited_address_not_one_the_caller_supplies() -> None:
    world = World()
    world.desk.offer(TOKEN, EMAIL)
    world.accept()
    assert [user.email for user in world.users.rows.values()] == [EMAIL]


@pytest.mark.parametrize(
    "changes",
    [
        {"password": "weak"},
        {"full_name": ""},
        {"accept_terms": False},
        {"terms_version": "2020-01-01"},
    ],
)
def test_a_new_person_must_give_a_name_a_strong_password_and_accept_the_terms(
    changes: dict[str, object],
) -> None:
    world = World()
    world.desk.offer(TOKEN, EMAIL)
    with pytest.raises(ValidationError):
        world.accept(**changes)
    assert world.users.rows == {}
    assert world.desk.accepted == []
    assert world.invitations.preview(TOKEN) is not None


def test_someone_with_a_verified_account_joins_without_a_password() -> None:
    world = World()
    existing = make_user(EMAIL)
    world.users.add(existing)
    world.credentials.hashes[existing.id] = "plain$Their-Own-Pass-1"
    tenant_id = world.desk.offer(TOKEN, EMAIL)

    preview = world.invitations.preview(TOKEN)
    assert preview is not None and preview.needs_account is False
    assert world.invitations.accept(AcceptCommand(token=TOKEN)) is True
    assert world.desk.accepted == [(tenant_id, existing.id, "member")]
    assert world.credentials.hashes[existing.id] == "plain$Their-Own-Pass-1"
    assert len(world.users.rows) == 1


def test_an_unverified_account_is_taken_over_by_the_invited_person() -> None:
    # Someone registered this address first and chose a password, but never verified.
    world = World()
    squatter = make_user(EMAIL, verified=False)
    world.users.add(squatter)
    world.credentials.hashes[squatter.id] = "plain$Squatters-Pass-1"
    world.desk.offer(TOKEN, EMAIL)

    preview = world.invitations.preview(TOKEN)
    assert preview is not None and preview.needs_account is True
    with pytest.raises(ValidationError):
        world.invitations.accept(AcceptCommand(token=TOKEN))

    assert world.accept() is True
    user = world.users.get(squatter.id)
    assert user is not None and user.is_verified
    assert user.full_name == "New Person"
    assert world.sign_in("Squatters-Pass-1") == "invalid"
    assert world.sign_in(PASSWORD) == "signed_in"


def test_an_unknown_used_or_disabled_invitation_is_refused() -> None:
    world = World()
    assert world.invitations.preview("unknown") is None
    assert world.invitations.accept(AcceptCommand(token="unknown")) is False

    world.desk.offer(TOKEN, EMAIL)
    assert world.accept() is True
    assert world.accept() is False

    disabled = make_user("off@example.test", status="disabled")
    world.users.add(disabled)
    world.desk.offer("second", "off@example.test")
    assert world.invitations.preview("second") is None
    assert world.invitations.accept(AcceptCommand(token="second")) is False
    assert world.desk.accepted == [world.desk.accepted[0]]
