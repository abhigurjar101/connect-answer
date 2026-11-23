"""Passkeys for the organization's people (D40).

A person adds a passkey while signed in: the browser makes a key pair on their device (or
in their password manager) and we keep the public key. From then on they can sign in with
the organization code and the passkey alone; the device checks it is them (fingerprint,
face or PIN), so a passkey stands in for both the password and the code from an app.

Adding one needs a current code from the authenticator app when that is on, so a stolen
session cannot add a way back in that skips it.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal
from uuid import UUID

from connect.modules.identity.application.mfa import Mfa
from connect.modules.identity.application.ports import (
    AuthEventLog,
    PasskeyStore,
    PasskeyVerifier,
    UserRepository,
)
from connect.modules.identity.application.services import SignInPolicy
from connect.modules.identity.domain.passkey import (
    MAX_PER_PERSON,
    Passkey,
    clean_name,
    user_handle,
)
from connect.modules.identity.domain.session import hash_key
from connect.modules.identity.domain.user import User
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

CHALLENGE_LIFETIME = timedelta(minutes=5)
CODE_NEEDED = "Type the code from your authenticator app to add a passkey."
WRONG_CODE = "That code is not right. Try the newest code in your app."


def new_challenge() -> bytes:
    return secrets.token_bytes(32)


class Passkeys:
    def __init__(
        self,
        *,
        store: PasskeyStore,
        verifier: PasskeyVerifier,
        mfa: Mfa,
        audit: AuditLog,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._verifier = verifier
        self._mfa = mfa
        self._audit = audit
        self._clock = clock or utcnow

    async def list(self, user_id: UUID) -> list[Passkey]:
        return await self._store.for_user(user_id)

    async def start(self, user_id: UUID, *, email: str, full_name: str) -> dict[str, Any]:
        """What the browser needs to make a new passkey. Its challenge works once, for five
        minutes."""
        existing = await self._store.for_user(user_id)
        if len(existing) >= MAX_PER_PERSON:
            raise ConflictError(f"you have {MAX_PER_PERSON} passkeys. Remove one first")
        challenge = new_challenge()
        await self._store.keep_challenge(
            user_id, challenge, expires_at=self._clock() + CHALLENGE_LIFETIME
        )
        return self._verifier.creation_options(
            user_handle=user_handle(user_id),
            user_name=email,
            display_name=full_name or email,
            challenge=challenge,
            exclude=[item.credential_id for item in existing],
        )

    async def finish(
        self, user_id: UUID, credential: dict[str, Any], *, name: str, code: str
    ) -> Passkey:
        now = self._clock()
        if await self._mfa.required(user_id):
            if not code.strip():
                raise ValidationError(CODE_NEEDED)
            if await self._mfa.check(user_id, code.strip(), allow_recovery=False) is None:
                raise ValidationError(WRONG_CODE)
        challenge = await self._store.take_challenge(user_id, now=now)
        if challenge is None:
            raise ValidationError("that took too long. Start adding the passkey again")
        if len(await self._store.for_user(user_id)) >= MAX_PER_PERSON:
            raise ConflictError(f"you have {MAX_PER_PERSON} passkeys. Remove one first")
        made = self._verifier.verify_creation(credential, challenge=challenge)
        passkey = Passkey(
            id=new_id(),
            user_id=user_id,
            credential_id=made.credential_id,
            public_key=made.public_key,
            sign_count=made.sign_count,
            transports=made.transports,
            backed_up=made.backed_up,
            name=clean_name(name),
            created_at=now,
            last_used_at=None,
        )
        if not await self._store.add(passkey):
            raise ConflictError("that passkey is already added")
        await self._record(user_id, "passkey.added", passkey)
        return passkey

    async def remove(self, user_id: UUID, passkey_id: UUID) -> None:
        found = next(
            (item for item in await self._store.for_user(user_id) if item.id == passkey_id), None
        )
        if found is None or not await self._store.remove(user_id, passkey_id):
            raise NotFoundError("passkey not found")
        await self._record(user_id, "passkey.removed", found)

    async def _record(self, user_id: UUID, action: str, passkey: Passkey) -> None:
        await self._audit.record(
            AuditRecord(
                actor_kind="user",
                actor_id=user_id,
                action=action,
                target_type="passkey",
                target_id=str(passkey.id),
                detail={"name": passkey.name},
            )
        )


PASSKEY_PASSED = "passkey_passed"
PASSKEY_FAILED = "passkey_failed"
PasskeyOutcome = Literal["passed", "wrong", "throttled"]


@dataclass(frozen=True, slots=True)
class PasskeySignInResult:
    outcome: PasskeyOutcome
    user: User | None = None


class PasskeySignIn:
    """Signing in with a passkey alone. Failures are counted per caller address, like wrong
    passwords; one answer for an unknown key, a wrong signature and a closed account."""

    def __init__(
        self,
        *,
        store: PasskeyStore,
        verifier: PasskeyVerifier,
        users: UserRepository,
        events: AuthEventLog,
        policy: SignInPolicy,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._verifier = verifier
        self._users = users
        self._events = events
        self._policy = policy
        self._clock = clock or utcnow

    def options(self, challenge: bytes) -> dict[str, Any]:
        return self._verifier.request_options(challenge=challenge)

    async def execute(
        self, credential: dict[str, Any], *, challenge: bytes, client_key: str
    ) -> PasskeySignInResult:
        now = self._clock()
        client = hash_key(client_key)
        failures = await self._events.count_since(
            event_type=PASSKEY_FAILED, since=now - self._policy.window, client_hash=client
        )
        if failures >= self._policy.max_failures_per_client:
            return PasskeySignInResult(outcome="throttled")
        user = await self._check(credential, challenge=challenge, now=now)
        await self._events.record(
            event_type=PASSKEY_PASSED if user else PASSKEY_FAILED,
            user_id=user.id if user else None,
            subject_hash=hash_key(f"passkey:{user.id if user else 'unknown'}"),
            client_hash=client,
            occurred_at=now,
        )
        if user is None:
            return PasskeySignInResult(outcome="wrong")
        return PasskeySignInResult(outcome="passed", user=user)

    async def _check(
        self, credential: dict[str, Any], *, challenge: bytes, now: datetime
    ) -> User | None:
        try:
            passkey = await self._store.by_credential(self._verifier.credential_id(credential))
            if passkey is None:
                return None
            count = self._verifier.verify_assertion(
                credential,
                challenge=challenge,
                public_key=passkey.public_key,
                sign_count=passkey.sign_count,
                user_handle=user_handle(passkey.user_id),
            )
        except ValidationError:
            return None
        user = await self._users.get(passkey.user_id)
        if user is None or not user.is_active or not user.is_verified:
            return None
        await self._store.used(passkey.id, sign_count=count, now=now)
        return user
