"""Second factors (D39): authenticator codes, recovery codes, turning them on and off, and
the code step of a sign-in."""

import base64
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

import pytest

from connect.hosts.bff import mfa_ticket
from connect.modules.identity.application.mfa import (
    MFA_FAILED,
    FirstCode,
    Mfa,
    SignInSecondStep,
)
from connect.modules.identity.application.ports import TotpFactor
from connect.modules.identity.application.services import SignInPolicy
from connect.modules.identity.domain.mfa import (
    code_for,
    matching_step,
    otpauth_uri,
    recovery_hash,
    secret_text,
    step_at,
)
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import ConflictError, ValidationError
from connect.platform.security.secrets import SecretBox, generate_key

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
USER = UUID("33333333-3333-4333-8333-333333333333")


def test_codes_match_the_rfc_6238_test_vectors() -> None:
    secret = b"12345678901234567890"
    for seconds, expected in ((59, "287082"), (1111111109, "081804"), (2000000000, "279037")):
        assert code_for(secret, seconds // 30) == expected


def test_a_code_is_accepted_with_a_step_of_drift_and_never_twice() -> None:
    secret = b"12345678901234567890"
    step = step_at(NOW)
    assert matching_step(secret, code_for(secret, step), now=NOW, last_step=None) == step
    assert matching_step(secret, code_for(secret, step - 1), now=NOW, last_step=None) == step - 1
    assert matching_step(secret, code_for(secret, step + 1), now=NOW, last_step=None) == step + 1
    assert matching_step(secret, code_for(secret, step - 2), now=NOW, last_step=None) is None
    # Used once: that step and earlier ones are refused.
    assert matching_step(secret, code_for(secret, step), now=NOW, last_step=step) is None
    assert matching_step(secret, "12345", now=NOW, last_step=None) is None
    spaced = code_for(secret, step)[:3] + " " + code_for(secret, step)[3:]
    assert matching_step(secret, spaced, now=NOW, last_step=None) == step


def test_the_setup_link_is_what_authenticator_apps_read() -> None:
    secret = bytes(range(20))
    link = urlparse(otpauth_uri(secret, account="pat@example.com", issuer="Connect Answer"))
    assert (link.scheme, link.netloc) == ("otpauth", "totp")
    assert link.path == "/Connect%20Answer:pat@example.com"
    query = parse_qs(link.query)
    assert query["issuer"] == ["Connect Answer"] and query["digits"] == ["6"]
    key = query["secret"][0]
    assert base64.b32decode(key + "=" * (-len(key) % 8)) == secret
    assert secret_text(secret).replace(" ", "") == query["secret"][0]


class MemoryMfa:
    def __init__(self) -> None:
        self.factors: dict[UUID, dict[str, object]] = {}
        self.codes: dict[str, bool] = {}

    async def totp(self, user_id: UUID, *, confirmed: bool) -> TotpFactor | None:
        for factor_id, row in reversed(self.factors.items()):
            if row["user"] == user_id and (row["confirmed"] is not None) == confirmed:
                return TotpFactor(
                    id=factor_id,
                    user_id=user_id,
                    secret=row["secret"],  # type: ignore[arg-type]
                    confirmed=confirmed,
                    last_step=row["last_step"],  # type: ignore[arg-type]
                )
        return None

    async def add_totp(
        self, factor_id: UUID, user_id: UUID, secret: bytes, *, now: datetime
    ) -> None:
        self.factors = {k: v for k, v in self.factors.items() if v["confirmed"] is not None}
        self.factors[factor_id] = {
            "user": user_id,
            "secret": secret,
            "confirmed": None,
            "last_step": None,
        }

    async def confirm_totp(self, factor_id: UUID, *, step: int, now: datetime) -> None:
        self.factors[factor_id].update(confirmed=now, last_step=step)

    async def use_step(self, factor_id: UUID, *, step: int, now: datetime) -> bool:
        last = self.factors[factor_id]["last_step"]
        if last is not None and step <= last:  # type: ignore[operator]
            return False
        self.factors[factor_id]["last_step"] = step
        return True

    async def remove(self, user_id: UUID) -> None:
        self.factors.clear()
        self.codes.clear()

    async def replace_recovery_codes(
        self, user_id: UUID, code_hashes: list[str], *, now: datetime
    ) -> None:
        self.codes = dict.fromkeys(code_hashes, False)

    async def use_recovery_code(self, user_id: UUID, code_hash: str, *, now: datetime) -> bool:
        if self.codes.get(code_hash) is False:
            self.codes[code_hash] = True
            return True
        return False

    async def recovery_codes_left(self, user_id: UUID) -> int:
        return sum(1 for used in self.codes.values() if not used)


class MemoryAudit:
    def __init__(self) -> None:
        self.actions: list[str] = []

    async def record(self, entry: AuditRecord) -> None:
        self.actions.append(entry.action)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def _mfa() -> tuple[Mfa, MemoryMfa, MemoryAudit, Clock]:
    store, audit, clock = MemoryMfa(), MemoryAudit(), Clock()
    return Mfa(store=store, audit=audit, clock=clock), store, audit, clock


def _current(store: MemoryMfa, clock: Clock, *, confirmed: bool = False) -> str:
    row = next(row for row in store.factors.values() if (row["confirmed"] is not None) == confirmed)
    return code_for(row["secret"], step_at(clock.now))  # type: ignore[arg-type]


async def test_turning_on_with_a_first_code_gives_recovery_codes() -> None:
    mfa, store, audit, clock = _mfa()
    setup = await mfa.start(USER, email="pat@example.com")
    assert setup.uri.startswith("otpauth://totp/")
    assert not await mfa.required(USER)
    with pytest.raises(ValidationError, match="not right"):
        await mfa.confirm(USER, "000000")
    codes = await mfa.confirm(USER, _current(store, clock))
    assert len(codes) == 10 and len(set(codes)) == 10
    assert await mfa.required(USER)
    assert (await mfa.status(USER)).recovery_codes_left == 10
    assert audit.actions == ["mfa.authenticator_on"]
    with pytest.raises(ConflictError, match="already on"):
        await mfa.start(USER, email="pat@example.com")


async def test_signing_in_takes_a_new_code_or_a_recovery_code_once() -> None:
    mfa, store, _, clock = _mfa()
    await mfa.start(USER, email="pat@example.com")
    codes = await mfa.confirm(USER, _current(store, clock))
    clock.now += timedelta(seconds=30)
    code = _current(store, clock, confirmed=True)
    assert await mfa.check(USER, code) == "totp"
    assert await mfa.check(USER, code) is None  # the same code again
    assert await mfa.check(USER, codes[0].upper()) == "recovery"
    assert await mfa.check(USER, codes[0]) is None
    assert (await mfa.status(USER)).recovery_codes_left == 9
    assert recovery_hash(codes[1]) in store.codes


async def test_turning_off_needs_a_current_code() -> None:
    mfa, store, audit, clock = _mfa()
    await mfa.start(USER, email="pat@example.com")
    await mfa.confirm(USER, _current(store, clock))
    with pytest.raises(ValidationError):
        await mfa.turn_off(USER, "123456")
    clock.now += timedelta(seconds=30)
    await mfa.turn_off(USER, _current(store, clock, confirmed=True))
    assert not await mfa.required(USER)
    assert (await mfa.status(USER)).recovery_codes_left == 0
    assert audit.actions[-1] == "mfa.authenticator_off"


async def test_new_recovery_codes_need_a_code_from_the_app() -> None:
    mfa, store, _, clock = _mfa()
    await mfa.start(USER, email="pat@example.com")
    first = await mfa.confirm(USER, _current(store, clock))
    with pytest.raises(ValidationError):
        await mfa.new_recovery_codes(USER, first[0])  # a recovery code does not do
    clock.now += timedelta(seconds=30)
    second = await mfa.new_recovery_codes(USER, _current(store, clock, confirmed=True))
    assert not set(first) & set(second)
    assert await mfa.check(USER, first[1]) is None


class MemoryEvents:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, datetime]] = []

    async def record(
        self,
        *,
        event_type: str,
        user_id: UUID | None,
        subject_hash: str,
        client_hash: str,
        occurred_at: datetime,
    ) -> None:
        self.rows.append((event_type, subject_hash, occurred_at))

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
            for kind, subject, at in self.rows
            if kind == event_type and subject == subject_hash and at >= since
        )

    async def latest(self, *, event_type: str, subject_hash: str) -> datetime | None:
        return None


async def test_wrong_codes_lock_the_code_step_like_wrong_passwords() -> None:
    mfa, store, _, clock = _mfa()
    await mfa.start(USER, email="pat@example.com")
    await mfa.confirm(USER, _current(store, clock))
    events = MemoryEvents()
    step = SignInSecondStep(mfa=mfa, events=events, policy=SignInPolicy(), clock=clock)
    for _ in range(5):
        assert await step.execute(USER, "000000", client_key="1.2.3.4") == "wrong"
    clock.now += timedelta(seconds=30)
    good = _current(store, clock, confirmed=True)
    assert await step.execute(USER, good, client_key="1.2.3.4") == "throttled"
    assert sum(1 for row in events.rows if row[0] == MFA_FAILED) == 5
    clock.now += timedelta(minutes=16)
    assert await step.execute(USER, _current(store, clock, confirmed=True), client_key="") == (
        "passed"
    )


def test_the_ticket_is_bound_to_its_sign_in_and_expires() -> None:
    box = SecretBox(generate_key())
    ticket = mfa_ticket.Ticket(tenant_id=uuid4(), tenant_key="acme", user_id=USER)
    value = mfa_ticket.issue(box, ticket, login_challenge="challenge-1", now=NOW)
    assert mfa_ticket.read(box, value, login_challenge="challenge-1", now=NOW) == ticket
    assert mfa_ticket.read(box, value, login_challenge="challenge-2", now=NOW) is None
    later = NOW + mfa_ticket.LIFETIME + timedelta(seconds=1)
    assert mfa_ticket.read(box, value, login_challenge="challenge-1", now=later) is None
    assert (
        mfa_ticket.read(SecretBox(generate_key()), value, login_challenge="challenge-1", now=NOW)
        is None
    )
    forged = value.replace(".", "x.", 1)
    assert mfa_ticket.read(box, forged, login_challenge="challenge-1", now=NOW) is None
    assert mfa_ticket.read(box, "junk", login_challenge="challenge-1", now=NOW) is None


async def test_a_first_code_during_sign_in_turns_the_authenticator_on() -> None:
    mfa, store, audit, clock = _mfa()
    events = MemoryEvents()
    first = FirstCode(mfa=mfa, events=events, policy=SignInPolicy(), clock=clock)
    await mfa.start(USER, email="pat@example.com")
    assert await first.execute(USER, "000000", client_key="1.2.3.4") == "wrong"
    codes = await first.execute(USER, _current(store, clock), client_key="1.2.3.4")
    assert isinstance(codes, list) and len(codes) == 10
    assert await mfa.required(USER)
    assert audit.actions == ["mfa.authenticator_on"]
    assert [row[0] for row in events.rows] == [MFA_FAILED, "mfa_passed"]


async def test_wrong_first_codes_lock_like_the_code_step() -> None:
    mfa, store, _, clock = _mfa()
    events = MemoryEvents()
    first = FirstCode(mfa=mfa, events=events, policy=SignInPolicy(), clock=clock)
    await mfa.start(USER, email="pat@example.com")
    for _ in range(5):
        assert await first.execute(USER, "000000", client_key="") == "wrong"
    assert await first.execute(USER, _current(store, clock), client_key="") == "throttled"
    assert not await mfa.required(USER)


def test_the_setup_ticket_is_separate_from_the_code_step_ticket() -> None:
    box = SecretBox(generate_key())
    ticket = mfa_ticket.Ticket(tenant_id=uuid4(), tenant_key="acme", user_id=USER)
    value = mfa_ticket.issue(box, ticket, login_challenge="c", now=NOW, setup=True)
    assert mfa_ticket.read(box, value, login_challenge="c", now=NOW, setup=True) == ticket
    assert mfa_ticket.read(box, value, login_challenge="c", now=NOW) is None
    later = NOW + mfa_ticket.SETUP_LIFETIME + timedelta(seconds=1)
    assert mfa_ticket.read(box, value, login_challenge="c", now=later, setup=True) is None
