"""One-time sign-in codes by text or email, the digital PIN, and the organization's options,
with in-memory stores and a fake sender. Nothing is sent anywhere."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from connect.modules.identity.application.digital_pin import DigitalPins
from connect.modules.identity.application.mfa import Mfa, SignInSecondStep
from connect.modules.identity.application.services import SignInPolicy
from connect.modules.identity.application.sign_in_codes import (
    CodeMethod,
    SignInCodes,
    StoredCode,
)
from connect.modules.identity.application.single_sign_on import (
    Editor,
    OrganizationSignInOptions,
)
from connect.modules.identity.domain.digital_pin import DigitalPin, check_pin
from connect.modules.identity.domain.sign_in_codes import (
    CodeChannel,
    CodePurpose,
    SignInOptions,
    check_options,
    clean_phone,
    mask_email,
    mask_phone,
)
from connect.modules.identity.tests.test_mfa import MemoryEvents, MemoryMfa
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    RateLimitedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.ids import new_id

USER = UUID("11111111-1111-4111-8111-111111111111")
TENANT = UUID("22222222-2222-4222-8222-222222222222")
START = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


class PlainHasher:
    """Readable stand-in for argon2."""

    def hash(self, password: str) -> str:
        return f"plain${password}"

    def verify(self, password_hash: str, password: str) -> bool:
        return password_hash == f"plain${password}"

    def needs_rehash(self, password_hash: str) -> bool:
        del password_hash
        return False

    def burn(self, password: str) -> None:
        del password


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now

    def forward(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


class MemoryAudit:
    def __init__(self) -> None:
        self.rows: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.rows.append(entry)

    def actions(self) -> list[str]:
        return [row.action for row in self.rows]


class MemoryOptions:
    def __init__(self, options: SignInOptions | None = None) -> None:
        self.value = options or SignInOptions()

    async def options(self) -> SignInOptions:
        return self.value

    async def get(self) -> SignInOptions:
        return self.value

    async def save(
        self, tenant_id: UUID, options: SignInOptions, *, by: UUID, now: datetime
    ) -> None:
        del tenant_id
        self.value = replace(options, updated_at=now, updated_by=by)


class MemoryMethods:
    def __init__(self) -> None:
        self.rows: dict[UUID, CodeMethod] = {}

    async def get(self, user_id: UUID) -> CodeMethod | None:
        return self.rows.get(user_id)

    async def set_pending(
        self, user_id: UUID, *, channel: CodeChannel, phone: str, now: datetime
    ) -> None:
        del now
        found = self.rows.get(user_id) or CodeMethod(None, "", None, None, "")
        self.rows[user_id] = replace(found, pending_channel=channel, pending_phone=phone)

    async def turn_on(self, user_id: UUID, *, now: datetime) -> None:
        found = self.rows[user_id]
        sms = found.pending_channel == "sms"
        self.rows[user_id] = CodeMethod(
            channel=found.pending_channel,
            phone=found.pending_phone if sms else found.phone,
            phone_verified_at=now if sms else found.phone_verified_at,
            pending_channel=None,
            pending_phone="",
        )

    async def turn_off(self, user_id: UUID, *, now: datetime) -> None:
        del now
        self.rows[user_id] = replace(self.rows[user_id], channel=None, pending_channel=None)


class MemoryCodes:
    def __init__(self) -> None:
        self.rows: list[tuple[UUID, StoredCode, datetime | None, bool]] = []

    async def add(
        self,
        code_id: UUID,
        user_id: UUID,
        *,
        channel: CodeChannel,
        purpose: CodePurpose,
        code_hash: str,
        now: datetime,
        expires_at: datetime,
    ) -> None:
        self.rows = [
            (user, code, used, retired or (user == user_id and code.purpose == purpose))
            for user, code, used, retired in self.rows
        ]
        self.rows.append(
            (
                user_id,
                StoredCode(code_id, channel, purpose, code_hash, now, expires_at, 0),
                None,
                False,
            )
        )

    async def latest_open(
        self, user_id: UUID, purpose: CodePurpose, *, now: datetime
    ) -> StoredCode | None:
        for user, code, used, retired in reversed(self.rows):
            if user == user_id and code.purpose == purpose and used is None and not retired:
                return code if code.expires_at > now else None
        return None

    async def count_since(self, user_id: UUID, since: datetime) -> int:
        return sum(
            1 for user, code, _u, _r in self.rows if user == user_id and code.created_at >= since
        )

    async def newest_at(self, user_id: UUID) -> datetime | None:
        times = [code.created_at for user, code, _u, _r in self.rows if user == user_id]
        return max(times) if times else None

    async def add_attempt(self, code_id: UUID) -> int:
        for index, (user, code, used, retired) in enumerate(self.rows):
            if code.id == code_id:
                bumped = replace(code, attempts=code.attempts + 1)
                self.rows[index] = (user, bumped, used, retired)
                return bumped.attempts
        return 0

    async def use(self, code_id: UUID, *, now: datetime) -> bool:
        for index, (user, code, used, retired) in enumerate(self.rows):
            if code.id == code_id and used is None and not retired:
                self.rows[index] = (user, code, now, retired)
                return True
        return False


class FakeSender:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, *, channel: CodeChannel, to: str, text: str, reference: str) -> None:
        del reference
        self.sent.append((channel, to, text))

    def last_code(self) -> str:
        return next(word for word in self.sent[-1][2].split() if word.rstrip(".").isdigit()).rstrip(
            "."
        )


def _codes(
    options: SignInOptions | None = None, sender: FakeSender | None = None
) -> tuple[SignInCodes, FakeSender, MemoryCodes, MemoryAudit, Clock]:
    clock = Clock()
    sender = sender or FakeSender()
    codes = MemoryCodes()
    audit = MemoryAudit()
    service = SignInCodes(
        methods=MemoryMethods(),
        codes=codes,
        sender=sender,
        hasher=PlainHasher(),
        options=MemoryOptions(options or SignInOptions(sms_codes=True, email_codes=True)),
        audit=audit,
        clock=clock,
    )
    return service, sender, codes, audit, clock


# ---- domain --------------------------------------------------------------------------------


def test_phone_numbers_are_cleaned_and_masked() -> None:
    assert clean_phone("(555) 123-4567") == "+15551234567"
    assert clean_phone("1 555 123 4567") == "+15551234567"
    assert clean_phone("+44 7700 900123") == "+447700900123"
    with pytest.raises(ValidationError):
        clean_phone("12345")
    assert mask_phone("+15551234567") == "***-***-4567"
    assert mask_email("pat@example.test") == "p***@example.test"


def test_pin_rules() -> None:
    assert check_pin("4826") == "4826"
    for weak in ("123", "1111", "1234", "9876", "12a4", "123456789"):
        with pytest.raises(ValidationError):
            check_pin(weak)


def test_options_are_off_by_default_and_checked() -> None:
    assert SignInOptions() == SignInOptions(
        sms_codes=False, email_codes=False, digital_pin=False, pin_lockout=5
    )
    with pytest.raises(ValidationError):
        check_options(sms_codes=True, email_codes=False, digital_pin=False, pin_lockout=2)


# ---- codes ---------------------------------------------------------------------------------


async def test_a_text_code_turns_codes_on_only_when_it_comes_back() -> None:
    service, sender, codes, audit, clock = _codes()
    sent = await service.start(USER, email="pat@example.test", channel="sms", phone="5551234567")
    assert sent == "***-***-4567"
    assert sender.sent[0][:2] == ("sms", "+15551234567")
    # Only a hash is stored.
    assert all(code.code_hash != sender.last_code() for _u, code, _x, _y in codes.rows)
    assert await service.active_channel(USER) is None
    with pytest.raises(ValidationError):
        await service.confirm(USER, "000000")
    assert await service.confirm(USER, sender.last_code()) == "sms"
    assert await service.active_channel(USER) == "sms"
    assert "sign_in_codes.sms_on" in audit.actions()
    # Nothing secret in the audit log.
    assert all(sender.last_code() not in str(row.detail) for row in audit.rows)
    clock.forward(seconds=31)
    assert (await service.status(USER, email="pat@example.test")).phone_masked == "***-***-4567"


async def test_a_way_the_organization_does_not_allow_is_refused() -> None:
    service, _sender, _codes_store, _audit, _clock = _codes(SignInOptions(email_codes=True))
    with pytest.raises(ValidationError):
        await service.start(USER, email="pat@example.test", channel="sms", phone="5551234567")


async def test_sign_in_codes_work_once_expire_and_stop_after_five_wrong_tries() -> None:
    service, sender, _codes_store, _audit, clock = _codes()
    await service.start(USER, email="pat@example.test", channel="email")
    assert sender.sent[-1][:2] == ("email", "pat@example.test")
    await service.confirm(USER, sender.last_code())
    clock.forward(seconds=31)
    assert await service.send_sign_in(USER, email="pat@example.test") == "p***@example.test"
    code = sender.last_code()
    assert await service.check_sign_in(USER, code)
    assert not await service.check_sign_in(USER, code)  # once
    clock.forward(seconds=31)
    await service.send_sign_in(USER, email="pat@example.test")
    code = sender.last_code()
    for _ in range(5):
        assert not await service.check_sign_in(USER, "999999")
    assert not await service.check_sign_in(USER, code)  # attempts used up
    clock.forward(seconds=31)
    await service.send_sign_in(USER, email="pat@example.test")
    code = sender.last_code()
    clock.forward(minutes=11)
    assert not await service.check_sign_in(USER, code)  # expired


async def test_codes_are_rate_limited() -> None:
    service, _sender, _codes_store, _audit, clock = _codes()
    await service.start(USER, email="pat@example.test", channel="email")
    with pytest.raises(RateLimitedError):
        await service.start(USER, email="pat@example.test", channel="email")
    for _ in range(4):
        clock.forward(seconds=31)
        await service.start(USER, email="pat@example.test", channel="email")
    clock.forward(seconds=31)
    with pytest.raises(RateLimitedError):
        await service.start(USER, email="pat@example.test", channel="email")
    clock.forward(hours=1)
    await service.start(USER, email="pat@example.test", channel="email")


async def test_turning_codes_off_needs_a_code_and_a_switched_off_way_stops_counting() -> None:
    options = SignInOptions(sms_codes=True)
    service, sender, _codes_store, audit, clock = _codes(options)
    await service.start(USER, email="pat@example.test", channel="sms", phone="+15551234567")
    await service.confirm(USER, sender.last_code())
    clock.forward(seconds=31)
    await service.send_turn_off(USER, email="pat@example.test")
    with pytest.raises(ValidationError):
        await service.turn_off(USER, "000000")
    await service.turn_off(USER, sender.last_code())
    assert await service.active_channel(USER) is None
    assert "sign_in_codes.sms_off" in audit.actions()
    with pytest.raises(ConflictError):
        await service.send_turn_off(USER, email="pat@example.test")


async def test_no_sender_means_not_set_up() -> None:
    service = SignInCodes(
        methods=MemoryMethods(),
        codes=MemoryCodes(),
        sender=None,
        hasher=PlainHasher(),
        options=MemoryOptions(SignInOptions(email_codes=True)),
        audit=MemoryAudit(),
    )
    with pytest.raises(ServiceUnavailableError):
        await service.start(USER, email="pat@example.test", channel="email")


async def test_the_sign_in_step_takes_a_texted_code_and_counts_wrong_ones() -> None:
    service, sender, _codes_store, _audit, clock = _codes()
    await service.start(USER, email="pat@example.test", channel="sms", phone="5551234567")
    await service.confirm(USER, sender.last_code())
    clock.forward(seconds=31)
    await service.send_sign_in(USER, email="pat@example.test")
    events = MemoryEvents()
    step = SignInSecondStep(
        mfa=Mfa(store=MemoryMfa(), audit=MemoryAudit()),
        events=events,
        policy=SignInPolicy(
            max_failures_per_account=3,
            max_failures_per_client=12,
            window=timedelta(minutes=15),
            session_lifetime=timedelta(hours=12),
            idle_timeout=timedelta(minutes=30),
        ),
        clock=clock,
        codes=service,
    )
    assert await step.execute(USER, "000000", client_key="198.51.100.1") == "wrong"
    assert await step.execute(USER, sender.last_code(), client_key="198.51.100.1") == "passed"
    assert [row[0] for row in events.rows] == ["mfa_failed", "mfa_passed"]


# ---- digital PIN ---------------------------------------------------------------------------


class MemoryPins:
    def __init__(self) -> None:
        self.rows: dict[UUID, DigitalPin] = {}

    async def get(self, user_id: UUID) -> DigitalPin | None:
        return self.rows.get(user_id)

    async def put(self, user_id: UUID, pin_hash: str, *, now: datetime) -> None:
        self.rows[user_id] = DigitalPin(pin_hash, now, 0, None, None)

    async def failed(self, user_id: UUID, *, lock_at: int, now: datetime) -> int:
        found = self.rows[user_id]
        count = found.failed_count + 1
        self.rows[user_id] = replace(
            found,
            failed_count=count,
            locked_at=found.locked_at or (now if count >= lock_at else None),
        )
        return count

    async def used(self, user_id: UUID, *, now: datetime) -> None:
        self.rows[user_id] = replace(self.rows[user_id], failed_count=0, last_used_at=now)

    async def clear(self, user_id: UUID) -> bool:
        return self.rows.pop(user_id, None) is not None


def _pins(options: SignInOptions) -> tuple[DigitalPins, MemoryPins, MemoryAudit]:
    store = MemoryPins()
    audit = MemoryAudit()
    return (
        DigitalPins(store=store, hasher=PlainHasher(), options=MemoryOptions(options), audit=audit),
        store,
        audit,
    )


async def test_the_pin_is_not_asked_for_when_the_organization_has_it_off() -> None:
    pins, _store, _audit = _pins(SignInOptions())
    assert (await pins.confirm(USER, None, purpose="scribe.sign")).outcome == "off"


async def test_pin_set_confirm_lock_and_clear() -> None:
    pins, store, audit = _pins(SignInOptions(digital_pin=True, pin_lockout=3))
    assert (await pins.confirm(USER, "4826", purpose="scribe.sign")).outcome == "not_set"
    await pins.set(USER, pin="4826")
    assert store.rows[USER].pin_hash != "4826"
    assert (await pins.confirm(USER, None, purpose="scribe.sign")).outcome == "missing"
    assert (await pins.confirm(USER, "4826", purpose="scribe.sign")).outcome == "confirmed"
    wrong = await pins.confirm(USER, "1357", purpose="scribe.sign")
    assert (wrong.outcome, wrong.tries_left) == ("wrong", 2)
    await pins.confirm(USER, "1357", purpose="scribe.sign")
    assert (await pins.confirm(USER, "1357", purpose="scribe.sign")).outcome == "locked"
    # Locked: even the right PIN does not work, and it cannot be changed.
    assert (await pins.confirm(USER, "4826", purpose="scribe.sign")).outcome == "locked"
    with pytest.raises(ConflictError):
        await pins.set(USER, pin="5937", current="4826")
    admin = new_id()
    await pins.clear(by=admin, by_kind="user", user_id=USER)
    assert (await pins.status(USER)).is_set is False
    assert "pin.locked" in audit.actions() and "pin.cleared" in audit.actions()
    assert all("4826" not in str(row.detail) for row in audit.rows)
    with pytest.raises(ConflictError):
        await pins.clear(by=admin, by_kind="user", user_id=USER)


async def test_changing_a_pin_needs_the_current_one() -> None:
    pins, _store, audit = _pins(SignInOptions(digital_pin=True))
    await pins.set(USER, pin="4826")
    with pytest.raises(ValidationError):
        await pins.set(USER, pin="5937", current="0000")
    with pytest.raises(ValidationError):
        await pins.set(USER, pin="5937")
    await pins.set(USER, pin="5937", current="4826")
    assert (await pins.confirm(USER, "5937", purpose="test")).outcome == "confirmed"
    assert audit.actions().count("pin.wrong") == 2
    assert "pin.changed" in audit.actions()


async def test_organization_options_are_audited_with_labels_only() -> None:
    store = MemoryOptions()
    audit = MemoryAudit()
    options = OrganizationSignInOptions(store=store, audit=audit)
    editor = Editor(user_id=USER, kind="user")
    saved = await options.save(
        editor, TENANT, sms_codes=True, email_codes=False, digital_pin=True, pin_lockout=4
    )
    assert saved.sms_codes and saved.digital_pin and saved.pin_lockout == 4
    assert audit.rows[-1].action == "sign_in_options.change"
    assert dict(audit.rows[-1].detail) == {"sms_codes": True, "digital_pin": True, "pin_lockout": 4}
    await options.save(
        editor, TENANT, sms_codes=True, email_codes=False, digital_pin=True, pin_lockout=4
    )
    assert len(audit.rows) == 1  # no change, no entry
