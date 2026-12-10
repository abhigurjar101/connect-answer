"""Sign-in, session, and sign-out rules."""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

import pytest

from connect.modules.identity.application.commands import SignInCommand
from connect.modules.identity.application.services import (
    LOGIN_FAILED,
    LOGIN_SUCCEEDED,
    LOGIN_THROTTLED,
    LOGIN_UNVERIFIED,
    LOGOUT,
    LOGOUT_ALL,
    ResolveSession,
    SignIn,
    SignInPolicy,
    SignInResult,
    SignOut,
)
from connect.modules.identity.domain.session import hash_token
from connect.modules.identity.domain.user import User, normalize_email
from connect.modules.identity.infrastructure.passwords import Argon2PasswordHasher
from connect.modules.identity.tests.fakes import (
    MemoryCredentials,
    MemoryEvents,
    MemorySessions,
    MemoryUsers,
    PlainHasher,
    make_user,
)
from connect.platform.common.errors import ValidationError

NOW = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)
PASSWORD = "correct horse battery"
POLICY = SignInPolicy()


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now = self.now + timedelta(**kwargs)


@dataclass
class World:
    users: MemoryUsers = field(default_factory=MemoryUsers)
    credentials: MemoryCredentials = field(default_factory=MemoryCredentials)
    sessions: MemorySessions = field(default_factory=MemorySessions)
    events: MemoryEvents = field(default_factory=MemoryEvents)
    hasher: PlainHasher = field(default_factory=PlainHasher)
    clock: Clock = field(default_factory=Clock)

    async def add_user(self, user: User, password: str = PASSWORD) -> User:
        await self.users.add(user)
        self.credentials.hashes[user.id] = self.hasher.hash(password)
        return user

    async def sign_in(
        self,
        email: str = "owner@example.test",
        password: str = PASSWORD,
        client_key: str = "203.0.113.5",
    ) -> SignInResult:
        return await SignIn(
            users=self.users,
            credentials=self.credentials,
            sessions=self.sessions,
            events=self.events,
            hasher=self.hasher,
            policy=POLICY,
            clock=self.clock,
        ).execute(SignInCommand(email=email, password=password, client_key=client_key))

    async def resolve(self, token: str) -> User | None:
        resolved = await ResolveSession(
            users=self.users, sessions=self.sessions, policy=POLICY, clock=self.clock
        ).execute(token)
        return None if resolved is None else resolved.user

    def sign_out(self) -> SignOut:
        return SignOut(sessions=self.sessions, events=self.events, clock=self.clock)


async def test_a_verified_user_signs_in_and_gets_a_session() -> None:
    world = World()
    user = await world.add_user(make_user())
    result = await world.sign_in()
    assert result.outcome == "signed_in"
    assert result.user == user
    assert len(result.token) >= 40
    assert await world.resolve(result.token) == user
    assert world.events.types() == [LOGIN_SUCCEEDED]


async def test_only_the_hash_of_the_token_is_stored() -> None:
    world = World()
    await world.add_user(make_user())
    token = (await world.sign_in()).token
    assert token not in world.sessions.token_hashes
    assert hash_token(token) in world.sessions.token_hashes


async def test_email_case_and_spaces_do_not_matter() -> None:
    world = World()
    await world.add_user(make_user())
    assert (await world.sign_in(email="  Owner@Example.TEST ")).outcome == "signed_in"


async def test_a_wrong_password_is_refused_and_recorded() -> None:
    world = World()
    user = await world.add_user(make_user())
    result = await world.sign_in(password="wrong")
    assert result.outcome == "invalid"
    assert result.token == ""
    assert world.sessions.rows == {}
    assert [(row[0], row[1]) for row in world.events.rows] == [(LOGIN_FAILED, user.id)]


async def test_an_unknown_email_gets_the_same_answer_and_costs_a_verification() -> None:
    world = World()
    result = await world.sign_in(email="nobody@example.test")
    assert result.outcome == "invalid"
    assert world.hasher.burned == 1
    assert world.events.types() == [LOGIN_FAILED]


async def test_a_disabled_account_gets_the_same_answer_as_a_wrong_password() -> None:
    world = World()
    await world.add_user(make_user(status="disabled"))
    assert (await world.sign_in()).outcome == "invalid"
    assert world.hasher.verified == 1


async def test_an_unverified_user_is_told_to_verify_only_with_the_right_password() -> None:
    world = World()
    await world.add_user(make_user(verified=False))
    assert (await world.sign_in(password="wrong")).outcome == "invalid"
    assert (await world.sign_in()).outcome == "unverified"
    assert world.events.types() == [LOGIN_FAILED, LOGIN_UNVERIFIED]
    assert world.sessions.rows == {}


async def test_five_failures_lock_the_account_even_for_the_right_password() -> None:
    world = World()
    await world.add_user(make_user())
    for _ in range(5):
        assert (await world.sign_in(password="wrong")).outcome == "invalid"
    checks_before = world.hasher.verified
    assert (await world.sign_in()).outcome == "throttled"
    assert world.hasher.verified == checks_before
    assert world.events.types()[-1] == LOGIN_THROTTLED


async def test_the_lock_lifts_when_the_window_passes() -> None:
    world = World()
    await world.add_user(make_user())
    for _ in range(5):
        await world.sign_in(password="wrong")
    world.clock.advance(minutes=16)
    assert (await world.sign_in()).outcome == "signed_in"


async def test_an_unknown_email_is_throttled_the_same_way() -> None:
    world = World()
    for _ in range(5):
        await world.sign_in(email="nobody@example.test")
    assert (await world.sign_in(email="nobody@example.test")).outcome == "throttled"


async def test_one_address_trying_many_accounts_is_throttled() -> None:
    world = World()
    await world.add_user(make_user())
    for index in range(20):
        await world.sign_in(email=f"guess{index}@example.test")
    assert (await world.sign_in()).outcome == "throttled"
    assert (await world.sign_in(client_key="198.51.100.7")).outcome == "signed_in"


async def test_an_outdated_hash_is_replaced_at_sign_in() -> None:
    world = World()
    user = await world.add_user(make_user())
    world.credentials.hashes[user.id] = f"old${PASSWORD}"
    assert (await world.sign_in()).outcome == "signed_in"
    assert world.credentials.hashes[user.id] == f"plain${PASSWORD}"


async def test_a_session_ends_after_the_idle_timeout() -> None:
    world = World()
    await world.add_user(make_user())
    token = (await world.sign_in()).token
    world.clock.advance(minutes=29)
    assert await world.resolve(token) is not None
    world.clock.advance(minutes=29)
    assert await world.resolve(token) is not None
    world.clock.advance(minutes=31)
    assert await world.resolve(token) is None


async def test_a_session_ends_at_its_fixed_lifetime_even_when_in_use() -> None:
    world = World()
    await world.add_user(make_user())
    token = (await world.sign_in()).token
    for _ in range(47):
        world.clock.advance(minutes=15)
        assert await world.resolve(token) is not None
    world.clock.advance(minutes=15)
    assert await world.resolve(token) is None


async def test_a_disabled_user_loses_their_session() -> None:
    world = World()
    user = await world.add_user(make_user())
    token = (await world.sign_in()).token
    world.users.rows[user.id] = replace(user, status="disabled")
    assert await world.resolve(token) is None


async def test_an_unknown_or_empty_token_resolves_to_nobody() -> None:
    world = World()
    assert await world.resolve("") is None
    assert await world.resolve("not-a-token") is None


async def test_sign_out_ends_only_that_session() -> None:
    world = World()
    await world.add_user(make_user())
    first = (await world.sign_in()).token
    second = (await world.sign_in()).token
    await world.sign_out().execute(first)
    assert await world.resolve(first) is None
    assert await world.resolve(second) is not None
    assert world.events.types()[-1] == LOGOUT
    await world.sign_out().execute(first)
    await world.sign_out().execute("unknown")
    assert world.events.types().count(LOGOUT) == 1


async def test_sign_out_everywhere_ends_every_session() -> None:
    world = World()
    user = await world.add_user(make_user())
    tokens = [(await world.sign_in()).token for _ in range(3)]
    assert await world.sign_out().everywhere(user.id) == 3
    assert [await world.resolve(token) for token in tokens] == [None, None, None]
    assert world.events.types()[-1] == LOGOUT_ALL


def test_normalize_email() -> None:
    assert normalize_email("  Sam@Example.TEST ") == "sam@example.test"
    for bad in ["", "sam", "sam@", "sam@example", "a b@example.test", "x" * 250 + "@e.test"]:
        with pytest.raises(ValidationError):
            normalize_email(bad)


def test_argon2_hashes_verify_and_differ_per_call() -> None:
    hasher = Argon2PasswordHasher()
    first = hasher.hash(PASSWORD)
    assert first.startswith("$argon2id$")
    assert first != hasher.hash(PASSWORD)
    assert hasher.verify(first, PASSWORD) is True
    assert hasher.verify(first, "wrong") is False
    assert hasher.verify("not-a-hash", PASSWORD) is False
    assert hasher.needs_rehash(first) is False
    hasher.burn(PASSWORD)


async def test_password_expiry_is_off_by_default_and_a_rehash_keeps_the_age() -> None:
    world = World()
    user = await world.add_user(make_user())
    world.credentials.changed[user.id] = NOW - timedelta(days=400)
    assert (await world.sign_in()).outcome == "signed_in"

    expiring = SignIn(
        users=world.users,
        credentials=world.credentials,
        sessions=world.sessions,
        events=world.events,
        hasher=world.hasher,
        policy=replace(POLICY, password_max_days=90),
        clock=world.clock,
    )
    command = SignInCommand(email="owner@example.test", password=PASSWORD, client_key="x")
    assert (await expiring.execute(command)).outcome == "password_expired"
    assert world.events.types()[-1] == "login_password_expired"

    world.credentials.changed[user.id] = NOW - timedelta(days=10)
    world.credentials.hashes[user.id] = f"old${PASSWORD}"
    assert (await expiring.execute(command)).outcome == "signed_in"
    assert world.credentials.changed[user.id] == NOW - timedelta(days=10)
