"""Passkeys (D40): real WebAuthn checks against a software passkey, adding and removing
them, and signing in with one."""

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from connect.hosts.bff import passkey_ticket
from connect.modules.identity.application.mfa import Mfa
from connect.modules.identity.application.passkeys import (
    PASSKEY_FAILED,
    Passkeys,
    PasskeySignIn,
)
from connect.modules.identity.application.services import SignInPolicy
from connect.modules.identity.domain.mfa import code_for, step_at
from connect.modules.identity.domain.passkey import MAX_PER_PERSON, Passkey, user_handle
from connect.modules.identity.domain.user import User
from connect.modules.identity.infrastructure.passkey_verifier import WebAuthnVerifier
from connect.modules.identity.tests.test_mfa import NOW, USER, Clock, MemoryAudit, MemoryMfa
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.config.settings import Settings
from connect.platform.security.secrets import SecretBox, generate_key
from soft_passkey import SoftPasskey, b64

RP = "app.example.test"
ORIGIN = "https://app.example.test"


def current_code(store: MemoryMfa, clock: Clock, *, confirmed: bool = False) -> str:
    row = next(r for r in store.factors.values() if (r["confirmed"] is not None) == confirmed)
    return code_for(row["secret"], step_at(clock.now))  # type: ignore[arg-type]


def _verifier() -> WebAuthnVerifier:
    return WebAuthnVerifier(rp_id=RP, origins=[ORIGIN])


class MemoryPasskeys:
    def __init__(self) -> None:
        self.rows: dict[UUID, Passkey] = {}
        self.challenges: dict[UUID, tuple[bytes, datetime]] = {}

    async def for_user(self, user_id: UUID) -> list[Passkey]:
        return [item for item in self.rows.values() if item.user_id == user_id]

    async def by_credential(self, credential_id: bytes) -> Passkey | None:
        return next((p for p in self.rows.values() if p.credential_id == credential_id), None)

    async def add(self, passkey: Passkey) -> bool:
        if await self.by_credential(passkey.credential_id) is not None:
            return False
        self.rows[passkey.id] = passkey
        return True

    async def used(self, passkey_id: UUID, *, sign_count: int, now: datetime) -> None:
        found = self.rows[passkey_id]
        self.rows[passkey_id] = replace(
            found, sign_count=max(found.sign_count, sign_count), last_used_at=now
        )

    async def remove(self, user_id: UUID, passkey_id: UUID) -> bool:
        found = self.rows.get(passkey_id)
        if found is None or found.user_id != user_id:
            return False
        del self.rows[passkey_id]
        return True

    async def keep_challenge(
        self, user_id: UUID, challenge: bytes, *, expires_at: datetime
    ) -> None:
        self.challenges[user_id] = (challenge, expires_at)

    async def take_challenge(self, user_id: UUID, *, now: datetime) -> bytes | None:
        found = self.challenges.pop(user_id, None)
        return found[0] if found and found[1] > now else None


class World:
    def __init__(self) -> None:
        self.store = MemoryPasskeys()
        self.mfa_store = MemoryMfa()
        self.audit = MemoryAudit()
        self.clock = Clock()
        self.mfa = Mfa(store=self.mfa_store, audit=self.audit, clock=self.clock)
        self.passkeys = Passkeys(
            store=self.store,
            verifier=_verifier(),
            mfa=self.mfa,
            audit=self.audit,
            clock=self.clock,
        )

    async def add(self, device: SoftPasskey, *, code: str = "", name: str = "Laptop") -> Passkey:
        options = await self.passkeys.start(USER, email="pat@example.com", full_name="Pat Lee")
        return await self.passkeys.finish(USER, device.create(options), name=name, code=code)


def _device(counter: int = 0) -> SoftPasskey:
    return SoftPasskey(rp_id=RP, origin=ORIGIN, counter=counter)


def test_the_verifier_checks_a_real_passkey_both_ways() -> None:
    verifier, device = _verifier(), _device(counter=7)
    challenge = b"c" * 32
    options = verifier.creation_options(
        user_handle=user_handle(USER),
        user_name="pat@example.com",
        display_name="Pat Lee",
        challenge=challenge,
        exclude=[],
    )
    assert options["rp"] == {"name": "Connect Answer", "id": RP}
    assert options["authenticatorSelection"]["residentKey"] == "required"
    assert options["authenticatorSelection"]["userVerification"] == "required"
    assert options["attestation"] == "none"
    made = verifier.verify_creation(device.create(options), challenge=challenge)
    assert made.credential_id == device.credential_id
    assert made.sign_count == 7 and made.backed_up
    assert made.transports == ("internal", "hybrid")

    asked = verifier.request_options(challenge=b"d" * 32)
    assert "allowCredentials" not in asked or asked["allowCredentials"] == []
    answer = device.get(asked)
    assert verifier.credential_id(answer) == device.credential_id
    count = verifier.verify_assertion(
        answer,
        challenge=b"d" * 32,
        public_key=made.public_key,
        sign_count=7,
        user_handle=user_handle(USER),
    )
    assert count == 8


@pytest.mark.parametrize(
    "spoil",
    ["challenge", "origin", "no_user_check", "user_handle", "counter_went_back", "other_key"],
)
def test_the_verifier_refuses_anything_that_does_not_check_out(spoil: str) -> None:
    verifier, device = _verifier(), _device(counter=5)
    options = verifier.creation_options(
        user_handle=user_handle(USER),
        user_name="pat@example.com",
        display_name="Pat",
        challenge=b"c" * 32,
        exclude=[],
    )
    made = verifier.verify_creation(device.create(options), challenge=b"c" * 32)
    asked = verifier.request_options(challenge=b"d" * 32)
    challenge, public_key, stored_count = b"d" * 32, made.public_key, 5
    if spoil == "origin":
        device.origin = "https://evil.example.test"
    answer = device.get(
        asked,
        verify_user=spoil != "no_user_check",
        user_handle=uuid4().bytes if spoil == "user_handle" else None,
    )
    if spoil == "challenge":
        challenge = b"e" * 32
    if spoil == "counter_went_back":
        stored_count = 50
    if spoil == "other_key":
        public_key = verifier.verify_creation(
            _device().create(options), challenge=b"c" * 32
        ).public_key
    with pytest.raises(ValidationError):
        verifier.verify_assertion(
            answer,
            challenge=challenge,
            public_key=public_key,
            sign_count=stored_count,
            user_handle=user_handle(USER),
        )


def test_a_new_passkey_needs_the_right_challenge_origin_and_a_user_check() -> None:
    verifier = _verifier()
    options = verifier.creation_options(
        user_handle=user_handle(USER),
        user_name="p",
        display_name="p",
        challenge=b"c" * 32,
        exclude=[],
    )
    with pytest.raises(ValidationError):
        verifier.verify_creation(_device().create(options), challenge=b"x" * 32)
    with pytest.raises(ValidationError):
        verifier.verify_creation(_device().create(options, verify_user=False), challenge=b"c" * 32)
    elsewhere = SoftPasskey(rp_id="evil.example.test", origin="https://evil.example.test")
    with pytest.raises(ValidationError):
        verifier.verify_creation(elsewhere.create(options), challenge=b"c" * 32)
    with pytest.raises(ValidationError):
        verifier.verify_creation({"id": "x", "response": {}}, challenge=b"c" * 32)


async def test_adding_listing_and_removing_passkeys() -> None:
    world, device = World(), _device()
    added = await world.add(device, name="  Work   laptop ")
    assert added.name == "Work laptop"
    assert [item.id for item in await world.passkeys.list(USER)] == [added.id]
    assert world.audit.actions == ["passkey.added"]

    # The challenge works once: answering it again is refused.
    options = await world.passkeys.start(USER, email="p@example.com", full_name="")
    assert options["excludeCredentials"][0]["id"] == b64(device.credential_id)
    answer = _device().create(options)
    await world.passkeys.finish(USER, answer, name="Phone", code="")
    with pytest.raises(ValidationError, match="too long"):
        await world.passkeys.finish(USER, answer, name="Phone", code="")

    # The same device key twice is refused.
    options = await world.passkeys.start(USER, email="p@example.com", full_name="")
    with pytest.raises(ConflictError, match="already added"):
        await world.passkeys.finish(USER, device.create(options), name="Again", code="")

    await world.passkeys.remove(USER, added.id)
    assert world.audit.actions[-1] == "passkey.removed"
    with pytest.raises(NotFoundError):
        await world.passkeys.remove(USER, added.id)
    with pytest.raises(NotFoundError):
        await world.passkeys.remove(uuid4(), next(iter(world.store.rows)))


async def test_a_challenge_expires_after_five_minutes() -> None:
    world = World()
    options = await world.passkeys.start(USER, email="p@example.com", full_name="")
    world.clock.now += timedelta(minutes=5, seconds=1)
    with pytest.raises(ValidationError, match="too long"):
        await world.passkeys.finish(USER, _device().create(options), name="", code="")


async def test_with_an_authenticator_on_adding_a_passkey_needs_its_code() -> None:
    world = World()
    await world.mfa.start(USER, email="pat@example.com")
    codes = await world.mfa.confirm(USER, current_code(world.mfa_store, world.clock))
    world.clock.now += timedelta(seconds=30)
    with pytest.raises(ValidationError, match="code from your authenticator"):
        await world.add(_device())
    with pytest.raises(ValidationError, match="not right"):
        await world.add(_device(), code="000000")
    with pytest.raises(ValidationError, match="not right"):
        await world.add(_device(), code=codes[0])  # a recovery code does not do
    code = current_code(world.mfa_store, world.clock, confirmed=True)
    assert (await world.add(_device(), code=code)).name == "Laptop"


async def test_ten_passkeys_at_most() -> None:
    world = World()
    for _ in range(MAX_PER_PERSON):
        await world.add(_device())
    with pytest.raises(ConflictError, match="Remove one"):
        await world.passkeys.start(USER, email="p@example.com", full_name="")


class Users:
    def __init__(self, user: User) -> None:
        self.user = user

    async def get(self, user_id: UUID) -> User | None:
        return self.user if user_id == self.user.id else None


class Events:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []

    async def record(self, **row: Any) -> None:
        self.rows.append(row)

    async def count_since(
        self,
        *,
        event_type: str,
        since: datetime,
        subject_hash: str | None = None,
        client_hash: str | None = None,
    ) -> int:
        return sum(
            1
            for row in self.rows
            if row["event_type"] == event_type
            and row["occurred_at"] >= since
            and (client_hash is None or row["client_hash"] == client_hash)
        )


def _person(**changes: Any) -> User:
    person = User(
        id=USER,
        email="pat@example.com",
        full_name="Pat Lee",
        phone="",
        status="active",
        email_verified_at=NOW,
        created_at=NOW,
        updated_at=NOW,
        terms_version="2026-11",
        terms_accepted_at=NOW,
    )
    return replace(person, **changes)


async def _sign_in_world(person: User) -> tuple[World, SoftPasskey, PasskeySignIn, Events]:
    world, device = World(), _device()
    await world.add(device)
    events = Events()
    sign_in = PasskeySignIn(
        store=world.store,
        verifier=_verifier(),
        users=Users(person),  # type: ignore[arg-type]
        events=events,  # type: ignore[arg-type]
        policy=SignInPolicy(),
        clock=world.clock,
    )
    return world, device, sign_in, events


async def test_signing_in_with_a_passkey() -> None:
    world, device, sign_in, events = await _sign_in_world(_person())
    challenge = b"s" * 32
    result = await sign_in.execute(
        device.get(sign_in.options(challenge)), challenge=challenge, client_key="1.2.3.4"
    )
    assert result.outcome == "passed" and result.user is not None and result.user.id == USER
    assert next(iter(world.store.rows.values())).last_used_at == NOW
    assert events.rows[-1]["event_type"] == "passkey_passed"

    # A device nobody added, and a stale challenge, are both just "wrong".
    stranger = _device()
    stranger.user_handle = USER.bytes
    for answer, asked in (
        (stranger.get(sign_in.options(challenge)), challenge),
        (device.get(sign_in.options(challenge)), b"t" * 32),
    ):
        assert (await sign_in.execute(answer, challenge=asked, client_key="")).outcome == "wrong"


@pytest.mark.parametrize("change", [{"status": "disabled"}, {"email_verified_at": None}])
async def test_a_closed_or_unverified_account_cannot_sign_in(change: dict[str, Any]) -> None:
    _, device, sign_in, _ = await _sign_in_world(_person(**change))
    challenge = b"s" * 32
    result = await sign_in.execute(
        device.get(sign_in.options(challenge)), challenge=challenge, client_key=""
    )
    assert result.outcome == "wrong" and result.user is None


async def test_many_failures_from_one_address_are_throttled() -> None:
    world, device, sign_in, events = await _sign_in_world(_person())
    challenge = b"s" * 32
    for _ in range(SignInPolicy().max_failures_per_client):
        result = await sign_in.execute({"id": "AAAA"}, challenge=challenge, client_key="9.9.9.9")
        assert result.outcome == "wrong"
    good = device.get(sign_in.options(challenge))
    assert (await sign_in.execute(good, challenge=challenge, client_key="9.9.9.9")).outcome == (
        "throttled"
    )
    assert (await sign_in.execute(good, challenge=challenge, client_key="8.8.8.8")).outcome == (
        "passed"
    )
    assert sum(1 for row in events.rows if row["event_type"] == PASSKEY_FAILED) == 20
    world.clock.now += timedelta(minutes=16)


def test_the_passkey_ticket_is_bound_to_its_sign_in_and_expires() -> None:
    box = SecretBox(generate_key())
    ticket = passkey_ticket.Ticket(tenant_id=uuid4(), tenant_key="acme", challenge=b"\x00" * 32)
    value = passkey_ticket.issue(box, ticket, login_challenge="challenge-1", now=NOW)
    assert passkey_ticket.read(box, value, login_challenge="challenge-1", now=NOW) == ticket
    assert passkey_ticket.read(box, value, login_challenge="challenge-2", now=NOW) is None
    later = NOW + passkey_ticket.LIFETIME + timedelta(seconds=1)
    assert passkey_ticket.read(box, value, login_challenge="challenge-1", now=later) is None
    other = SecretBox(generate_key())
    assert passkey_ticket.read(other, value, login_challenge="challenge-1", now=NOW) is None
    assert passkey_ticket.read(box, "junk", login_challenge="challenge-1", now=NOW) is None


def test_the_relying_party_is_the_login_domain_and_its_own_origins() -> None:
    settings = Settings(
        login_page_url="https://app.connectanswer.test/login",
        cors_origins="https://app.connectanswer.test,https://connectanswer.test,https://evil.test",
    )
    assert settings.passkey_rp == "app.connectanswer.test"
    assert settings.passkey_origins == ["https://app.connectanswer.test"]
    wider = Settings(
        login_page_url="https://app.connectanswer.test/login",
        passkey_rp_id="connectanswer.test",
        cors_origins="https://app.connectanswer.test,https://connectanswer.test,https://evil.test",
    )
    assert wider.passkey_origins == ["https://app.connectanswer.test", "https://connectanswer.test"]
