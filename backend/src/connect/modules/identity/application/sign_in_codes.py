"""One-time sign-in codes by text message or email, as a second step after the password.

A person turns them on for themselves on the Sign-in security page, when the organization
allows that way: the code sent to the phone or mailbox proves it works, and only then is the
way switched on. Turning it off needs a code sent the same way, so a stolen session alone
cannot remove it. At sign-in, after the right password, the page asks for a code to be
sent; wrong codes count with wrong authenticator codes toward the lockout.

The code is sent straight away through the text and email ports (no outbox: it is only
useful for ten minutes). It is hashed with the password hasher before it is stored, and
never logged or written to the audit log.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.identity.application.ports import AuthEventLog, PasswordHasher
from connect.modules.identity.domain.session import hash_key
from connect.modules.identity.domain.sign_in_codes import (
    CODE_LIFETIME,
    CODE_MAX_ATTEMPTS,
    HOURLY_LIMIT,
    RESEND_GAP,
    CodeChannel,
    CodePurpose,
    SignInOptions,
    clean_code,
    clean_phone,
    code_text,
    mask_email,
    mask_phone,
    new_code,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    RateLimitedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

CODE_SENT = "code_sent"
WRONG_CODE = "That code is not right, or it has expired. Ask for a new one."


@dataclass(frozen=True, slots=True)
class CodeMethod:
    """A person's way of getting codes. `channel` None: off."""

    channel: CodeChannel | None
    phone: str
    phone_verified_at: datetime | None
    pending_channel: CodeChannel | None
    pending_phone: str


@dataclass(frozen=True, slots=True)
class StoredCode:
    id: UUID
    channel: CodeChannel
    purpose: CodePurpose
    code_hash: str
    created_at: datetime
    expires_at: datetime
    attempts: int


class CodeMethodStore(Protocol):
    async def get(self, user_id: UUID) -> CodeMethod | None: ...

    async def set_pending(
        self, user_id: UUID, *, channel: CodeChannel, phone: str, now: datetime
    ) -> None: ...

    async def turn_on(self, user_id: UUID, *, now: datetime) -> None:
        """The pending way becomes the person's way (and its phone, verified)."""
        ...

    async def turn_off(self, user_id: UUID, *, now: datetime) -> None: ...


class OneTimeCodeStore(Protocol):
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
        """Store a new code and retire any older open code for the same purpose."""
        ...

    async def latest_open(
        self, user_id: UUID, purpose: CodePurpose, *, now: datetime
    ) -> StoredCode | None: ...

    async def count_since(self, user_id: UUID, since: datetime) -> int: ...

    async def newest_at(self, user_id: UUID) -> datetime | None: ...

    async def add_attempt(self, code_id: UUID) -> int:
        """One more wrong try. Returns the new count."""
        ...

    async def use(self, code_id: UUID, *, now: datetime) -> bool:
        """Mark it used; False when it was used already (two requests at once)."""
        ...


class CodeSender(Protocol):
    def send(self, *, channel: CodeChannel, to: str, text: str, reference: str) -> None:
        """Send one code. Raises when the provider refused or is not set up."""
        ...


class OptionsReader(Protocol):
    async def options(self) -> SignInOptions: ...


@dataclass(frozen=True, slots=True)
class CodeStatus:
    sms_allowed: bool
    email_allowed: bool
    channel: CodeChannel | None
    phone_masked: str
    email_masked: str
    pending_channel: CodeChannel | None


class SignInCodes:
    """Everything about one person's codes. `email` is the account's own address."""

    def __init__(
        self,
        *,
        methods: CodeMethodStore,
        codes: OneTimeCodeStore,
        sender: CodeSender | None,
        hasher: PasswordHasher,
        options: OptionsReader,
        audit: AuditLog,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._methods = methods
        self._codes = codes
        self._sender = sender
        self._hasher = hasher
        self._options = options
        self._audit = audit
        self._clock = clock or utcnow

    async def status(self, user_id: UUID, *, email: str) -> CodeStatus:
        options = await self._options.options()
        method = await self._methods.get(user_id)
        return CodeStatus(
            sms_allowed=options.sms_codes,
            email_allowed=options.email_codes,
            channel=method.channel if method else None,
            phone_masked=mask_phone(method.phone) if method and method.phone else "",
            email_masked=mask_email(email),
            pending_channel=method.pending_channel if method else None,
        )

    async def active_channel(self, user_id: UUID) -> CodeChannel | None:
        """The person's way, when the organization still allows it."""
        method = await self._methods.get(user_id)
        if method is None or method.channel is None:
            return None
        options = await self._options.options()
        return method.channel if options.allows(method.channel) else None

    async def start(
        self, user_id: UUID, *, email: str, channel: CodeChannel, phone: str = ""
    ) -> str:
        """Send a code to the new phone or the account's mailbox. Returns where it went,
        masked. The way turns on only once that code comes back."""
        options = await self._options.options()
        if not options.allows(channel):
            raise ValidationError("your organization does not allow codes this way")
        cleaned = clean_phone(phone) if channel == "sms" else ""
        await self._methods.set_pending(user_id, channel=channel, phone=cleaned, now=self._clock())
        to = cleaned if channel == "sms" else email
        await self._send(user_id, channel=channel, to=to, purpose="setup")
        return mask_phone(cleaned) if channel == "sms" else mask_email(email)

    async def confirm(self, user_id: UUID, code: str) -> CodeChannel:
        method = await self._methods.get(user_id)
        if method is None or method.pending_channel is None:
            raise ConflictError("ask for a code first")
        if not await self._check(user_id, "setup", code):
            raise ValidationError(WRONG_CODE)
        await self._methods.turn_on(user_id, now=self._clock())
        await self._record(user_id, f"sign_in_codes.{method.pending_channel}_on")
        return method.pending_channel

    async def send_turn_off(self, user_id: UUID, *, email: str) -> str:
        method = await self._methods.get(user_id)
        if method is None or method.channel is None:
            raise ConflictError("codes by text or email are already off")
        to = method.phone if method.channel == "sms" else email
        await self._send(user_id, channel=method.channel, to=to, purpose="turn_off")
        return mask_phone(to) if method.channel == "sms" else mask_email(to)

    async def turn_off(self, user_id: UUID, code: str) -> None:
        method = await self._methods.get(user_id)
        if method is None or method.channel is None:
            return
        if not await self._check(user_id, "turn_off", code):
            raise ValidationError(WRONG_CODE)
        await self._methods.turn_off(user_id, now=self._clock())
        await self._record(user_id, f"sign_in_codes.{method.channel}_off")

    async def send_sign_in(self, user_id: UUID, *, email: str) -> str:
        """During sign-in, after the right password."""
        channel = await self.active_channel(user_id)
        method = await self._methods.get(user_id)
        if channel is None or method is None:
            raise ConflictError("codes by text or email are not on for this account")
        to = method.phone if channel == "sms" else email
        await self._send(user_id, channel=channel, to=to, purpose="sign_in")
        return mask_phone(to) if channel == "sms" else mask_email(to)

    async def check_sign_in(self, user_id: UUID, code: str) -> bool:
        if await self.active_channel(user_id) is None:
            return False
        return await self._check(user_id, "sign_in", code)

    async def _send(
        self, user_id: UUID, *, channel: CodeChannel, to: str, purpose: CodePurpose
    ) -> None:
        if self._sender is None:
            raise ServiceUnavailableError("sending codes is not set up yet")
        now = self._clock()
        newest = await self._codes.newest_at(user_id)
        if newest is not None and now - newest < RESEND_GAP:
            raise RateLimitedError("wait 30 seconds before asking for another code")
        if await self._codes.count_since(user_id, now - CODE_LIFETIME * 6) >= HOURLY_LIMIT:
            raise RateLimitedError("too many codes asked for. Try again in an hour")
        code = new_code()
        code_hash = await asyncio.to_thread(self._hasher.hash, code)
        code_id = new_id()
        await self._codes.add(
            code_id,
            user_id,
            channel=channel,
            purpose=purpose,
            code_hash=code_hash,
            now=now,
            expires_at=now + CODE_LIFETIME,
        )
        await asyncio.to_thread(
            self._sender.send, channel=channel, to=to, text=code_text(code), reference=str(code_id)
        )

    async def _check(self, user_id: UUID, purpose: CodePurpose, code: str) -> bool:
        cleaned = clean_code(code)
        found = await self._codes.latest_open(user_id, purpose, now=self._clock())
        if found is None or found.attempts >= CODE_MAX_ATTEMPTS or len(cleaned) != 6:
            if found is not None:
                await self._codes.add_attempt(found.id)
            return False
        if not await asyncio.to_thread(self._hasher.verify, found.code_hash, cleaned):
            await self._codes.add_attempt(found.id)
            return False
        return await self._codes.use(found.id, now=self._clock())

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


async def record_code_sent(events: AuthEventLog, user_id: UUID, client_key: str) -> None:
    """A code sent during sign-in, kept with the sign-in history (no code, no address)."""
    await events.record(
        event_type=CODE_SENT,
        user_id=user_id,
        subject_hash=hash_key(f"code:{user_id}"),
        client_hash=hash_key(client_key),
        occurred_at=utcnow(),
    )
