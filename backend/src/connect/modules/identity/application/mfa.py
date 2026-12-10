"""Turning on, using and turning off a person's second factor (D39).

A person adds an authenticator app by scanning a code and typing its first code; they then
get ten recovery codes, shown once. From then on signing in needs a code from the app, or
one recovery code, after the password. Turning it off, or getting new recovery codes, needs
a current code too, so a stolen session alone cannot remove it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from connect.modules.identity.application.ports import AuthEventLog, MfaStore
from connect.modules.identity.application.services import ACCOUNT_UNLOCKED, SignInPolicy
from connect.modules.identity.domain.mfa import (
    looks_like_recovery_code,
    matching_step,
    new_recovery_codes,
    new_secret,
    otpauth_uri,
    recovery_hash,
    secret_text,
)
from connect.modules.identity.domain.session import hash_key
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

ISSUER = "Connect Answer"
WRONG_CODE = "That code is not right. Check the time on your phone and try the newest code."

SecondFactor = Literal["totp", "recovery"]


class OneTimeCodeCheck(Protocol):
    async def check_sign_in(self, user_id: UUID, code: str) -> bool: ...


@dataclass(frozen=True, slots=True)
class MfaStatus:
    authenticator: bool
    recovery_codes_left: int


@dataclass(frozen=True, slots=True)
class AuthenticatorSetup:
    # The key as typed into an app, and the link a QR code carries. Shown once, then only
    # the sealed copy remains.
    key: str
    uri: str


class Mfa:
    def __init__(
        self,
        *,
        store: MfaStore,
        audit: AuditLog,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._audit = audit
        self._clock = clock or utcnow

    async def status(self, user_id: UUID) -> MfaStatus:
        on = await self._store.totp(user_id, confirmed=True) is not None
        left = await self._store.recovery_codes_left(user_id) if on else 0
        return MfaStatus(authenticator=on, recovery_codes_left=left)

    async def required(self, user_id: UUID) -> bool:
        return await self._store.totp(user_id, confirmed=True) is not None

    async def start(self, user_id: UUID, *, email: str) -> AuthenticatorSetup:
        if await self.required(user_id):
            raise ConflictError("an authenticator app is already on. Turn it off first")
        secret = new_secret()
        await self._store.add_totp(new_id(), user_id, secret, now=self._clock())
        return AuthenticatorSetup(
            key=secret_text(secret), uri=otpauth_uri(secret, account=email, issuer=ISSUER)
        )

    async def confirm(self, user_id: UUID, code: str) -> list[str]:
        """Turn the waiting authenticator on with its first code. Returns the recovery
        codes, which are never shown again."""
        now = self._clock()
        if await self.required(user_id):
            raise ConflictError("an authenticator app is already on")
        waiting = await self._store.totp(user_id, confirmed=False)
        if waiting is None:
            raise ConflictError("start adding an authenticator app first")
        step = matching_step(waiting.secret, code, now=now, last_step=None)
        if step is None:
            raise ValidationError(WRONG_CODE)
        await self._store.confirm_totp(waiting.id, step=step, now=now)
        codes = await self._new_codes(user_id, now)
        await self._record(user_id, "mfa.authenticator_on")
        return codes

    async def new_recovery_codes(self, user_id: UUID, code: str) -> list[str]:
        """Replace every recovery code. Needs a current code from the app."""
        if await self.check(user_id, code, allow_recovery=False) is None:
            raise ValidationError(WRONG_CODE)
        codes = await self._new_codes(user_id, self._clock())
        await self._record(user_id, "mfa.recovery_codes_replaced")
        return codes

    async def turn_off(self, user_id: UUID, code: str) -> None:
        """Remove the authenticator and the recovery codes. Needs a current code."""
        if not await self.required(user_id):
            return
        if await self.check(user_id, code) is None:
            raise ValidationError(WRONG_CODE)
        await self._store.remove(user_id)
        await self._record(user_id, "mfa.authenticator_off")

    async def check(
        self, user_id: UUID, code: str, *, allow_recovery: bool = True
    ) -> SecondFactor | None:
        """Which second factor this code is, or None. A code works once."""
        now = self._clock()
        factor = await self._store.totp(user_id, confirmed=True)
        if factor is None:
            return None
        step = matching_step(factor.secret, code, now=now, last_step=factor.last_step)
        if step is not None and await self._store.use_step(factor.id, step=step, now=now):
            return "totp"
        if (
            allow_recovery
            and looks_like_recovery_code(code)
            and await self._store.use_recovery_code(user_id, recovery_hash(code), now=now)
        ):
            await self._record(user_id, "mfa.recovery_code_used")
            return "recovery"
        return None

    async def _new_codes(self, user_id: UUID, now: datetime) -> list[str]:
        codes = new_recovery_codes()
        await self._store.replace_recovery_codes(
            user_id, [recovery_hash(code) for code in codes], now=now
        )
        return codes

    async def _record(self, user_id: UUID, action: str) -> None:
        await self._audit.record(
            AuditRecord(
                actor_kind="user",
                actor_id=user_id,
                action=action,
                target_type="person",
                target_id=str(user_id),
            )
        )


MFA_PASSED = "mfa_passed"
MFA_FAILED = "mfa_failed"
SecondStepOutcome = Literal["passed", "wrong", "throttled"]


class SignInSecondStep:
    """The code asked for after a correct password. Wrong codes are counted like wrong
    passwords: after `max_failures_per_account` inside the window the step is locked, and a
    returned failure lets the caller commit the count before it answers."""

    def __init__(
        self,
        *,
        mfa: Mfa,
        events: AuthEventLog,
        policy: SignInPolicy,
        clock: Callable[[], datetime] | None = None,
        codes: OneTimeCodeCheck | None = None,
    ) -> None:
        self._mfa = mfa
        self._events = events
        self._policy = policy
        self._clock = clock or utcnow
        self._codes = codes

    async def locked(self, user_id: UUID, *, now: datetime) -> bool:
        subject = hash_key(f"mfa:{user_id}")
        since = now - self._policy.window
        # An administrator's unlock clears the wrong codes before it.
        unlocked = await self._events.latest(event_type=ACCOUNT_UNLOCKED, subject_hash=subject)
        if unlocked is not None and unlocked > since:
            since = unlocked
        failures = await self._events.count_since(
            event_type=MFA_FAILED, since=since, subject_hash=subject
        )
        return failures >= self._policy.max_failures_per_account

    async def execute(self, user_id: UUID, code: str, *, client_key: str) -> SecondStepOutcome:
        now = self._clock()
        subject = hash_key(f"mfa:{user_id}")
        client = hash_key(client_key)
        if await self.locked(user_id, now=now):
            return "throttled"
        passed = await self._mfa.check(user_id, code) is not None
        if not passed and self._codes is not None:
            # A code sent by text message or email (final parity).
            passed = await self._codes.check_sign_in(user_id, code)
        await self._events.record(
            event_type=MFA_PASSED if passed else MFA_FAILED,
            user_id=user_id,
            subject_hash=subject,
            client_hash=client,
            occurred_at=now,
        )
        return "passed" if passed else "wrong"


class FirstCode:
    """During a sign-in to an organization that requires two-step sign-in, a person with no
    authenticator adds one: its first code turns it on and passes the step. Wrong codes count
    as the code step's do. Returns the new recovery codes, shown once."""

    def __init__(
        self,
        *,
        mfa: Mfa,
        events: AuthEventLog,
        policy: SignInPolicy,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._mfa = mfa
        self._events = events
        self._step = SignInSecondStep(mfa=mfa, events=events, policy=policy, clock=clock)
        self._clock = clock or utcnow

    async def execute(
        self, user_id: UUID, code: str, *, client_key: str
    ) -> list[str] | Literal["wrong", "throttled"]:
        now = self._clock()
        if await self._step.locked(user_id, now=now):
            return "throttled"
        try:
            codes: list[str] | None = await self._mfa.confirm(user_id, code)
        except ValidationError:
            codes = None
        await self._events.record(
            event_type=MFA_FAILED if codes is None else MFA_PASSED,
            user_id=user_id,
            subject_hash=hash_key(f"mfa:{user_id}"),
            client_hash=hash_key(client_key),
            occurred_at=now,
        )
        return "wrong" if codes is None else codes
