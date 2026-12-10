"""Sign-in, session lookup, and sign-out."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.modules.identity.application.commands import SignInCommand
from connect.modules.identity.application.ports import (
    AuthEventLog,
    CredentialStore,
    PasswordHasher,
    SessionStore,
    UserRepository,
)
from connect.modules.identity.domain.session import (
    UserSession,
    hash_key,
    hash_token,
    new_session_token,
)
from connect.modules.identity.domain.user import User
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

LOGIN_SUCCEEDED = "login_succeeded"
LOGIN_FAILED = "login_failed"
LOGIN_THROTTLED = "login_throttled"
LOGIN_UNVERIFIED = "login_unverified"
LOGIN_PASSWORD_EXPIRED = "login_password_expired"
LOGOUT = "logout"
LOGOUT_ALL = "logout_all"
PASSWORD_RESET = "password_reset"
ACCOUNT_UNLOCKED = "account_unlocked"
"""An administrator lifted a lock: failures before it no longer count."""

_TOUCH_EVERY = timedelta(minutes=1)

SignInOutcome = Literal["signed_in", "invalid", "unverified", "throttled", "password_expired"]


@dataclass(frozen=True, slots=True)
class SignInPolicy:
    """Failures are counted per email and per caller address inside `window`."""

    max_failures_per_account: int = 5
    max_failures_per_client: int = 20
    window: timedelta = timedelta(minutes=15)
    session_lifetime: timedelta = timedelta(hours=12)
    idle_timeout: timedelta = timedelta(minutes=30)
    # The organization's password expiry; None (the default) never expires a password.
    password_max_days: int | None = None


@dataclass(frozen=True, slots=True)
class SignInResult:
    outcome: SignInOutcome
    user: User | None = None
    token: str = ""


@dataclass(frozen=True, slots=True)
class ResolvedSession:
    user: User
    session: UserSession


class SignIn:
    """Check a password and start a session.

    A failure is returned, not raised, so the caller can commit the recorded attempt
    before it answers. Unknown email, wrong password, and a disabled account all give
    `invalid`, and all cost one password verification.
    """

    def __init__(
        self,
        *,
        users: UserRepository,
        credentials: CredentialStore,
        sessions: SessionStore,
        events: AuthEventLog,
        hasher: PasswordHasher,
        policy: SignInPolicy,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._users = users
        self._credentials = credentials
        self._sessions = sessions
        self._events = events
        self._hasher = hasher
        self._policy = policy
        self._clock = clock or utcnow

    async def execute(self, command: SignInCommand) -> SignInResult:
        now = self._clock()
        email = command.email.strip().lower()
        subject_hash = hash_key(email)
        client_hash = hash_key(command.client_key)

        async def record(event_type: str, user_id: UUID | None) -> None:
            await self._events.record(
                event_type=event_type,
                user_id=user_id,
                subject_hash=subject_hash,
                client_hash=client_hash,
                occurred_at=now,
            )

        if await self._throttled(subject_hash=subject_hash, client_hash=client_hash, now=now):
            await record(LOGIN_THROTTLED, None)
            return SignInResult(outcome="throttled")

        user = await self._users.get_by_email(email)
        password_hash = await self._credentials.get_hash(user.id) if user is not None else None
        if user is None or password_hash is None:
            # The same work as a real check, so timing does not reveal unknown accounts.
            await asyncio.to_thread(self._hasher.burn, command.password)
            await record(LOGIN_FAILED, None)
            return SignInResult(outcome="invalid")
        if (
            not await asyncio.to_thread(self._hasher.verify, password_hash, command.password)
            or not user.is_active
        ):
            await record(LOGIN_FAILED, user.id)
            return SignInResult(outcome="invalid")
        if not user.is_verified:
            await record(LOGIN_UNVERIFIED, user.id)
            return SignInResult(outcome="unverified")
        if self._policy.password_max_days is not None:
            changed = await self._credentials.changed_at(user.id)
            if changed is not None and now - changed > timedelta(
                days=self._policy.password_max_days
            ):
                await record(LOGIN_PASSWORD_EXPIRED, user.id)
                return SignInResult(outcome="password_expired")

        if self._hasher.needs_rehash(password_hash):
            # The same password, stored stronger: its age does not start again.
            await self._credentials.set_hash(
                user.id,
                await asyncio.to_thread(self._hasher.hash, command.password),
                now=now,
                changed=False,
            )
        token = new_session_token()
        await self._sessions.add(
            UserSession(
                id=new_id(),
                user_id=user.id,
                created_at=now,
                last_seen_at=now,
                expires_at=now + self._policy.session_lifetime,
                revoked_at=None,
            ),
            token_hash=hash_token(token),
            user_agent=command.user_agent[:300],
            client_hash=client_hash,
        )
        await record(LOGIN_SUCCEEDED, user.id)
        return SignInResult(outcome="signed_in", user=user, token=token)

    async def _throttled(self, *, subject_hash: str, client_hash: str, now: datetime) -> bool:
        since = now - self._policy.window
        # A password reset clears the lock on that account: failures before it do not count.
        # So does an administrator's unlock.
        account_since = since
        for event_type in (PASSWORD_RESET, ACCOUNT_UNLOCKED):
            cleared = await self._events.latest(event_type=event_type, subject_hash=subject_hash)
            if cleared is not None and cleared > account_since:
                account_since = cleared
        by_account = await self._events.count_since(
            event_type=LOGIN_FAILED, since=account_since, subject_hash=subject_hash
        )
        if by_account >= self._policy.max_failures_per_account:
            return True
        by_client = await self._events.count_since(
            event_type=LOGIN_FAILED, since=since, client_hash=client_hash
        )
        return by_client >= self._policy.max_failures_per_client


class ResolveSession:
    """Turn a session token into its user, if the session is live and the user may sign in."""

    def __init__(
        self,
        *,
        users: UserRepository,
        sessions: SessionStore,
        policy: SignInPolicy,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._users = users
        self._sessions = sessions
        self._policy = policy
        self._clock = clock or utcnow

    async def execute(self, token: str) -> ResolvedSession | None:
        if not token:
            return None
        now = self._clock()
        session = await self._sessions.get_by_token_hash(hash_token(token))
        if session is None or not session.is_live(now=now, idle_timeout=self._policy.idle_timeout):
            return None
        user = await self._users.get(session.user_id)
        if user is None or not user.is_active or not user.is_verified:
            return None
        if now - session.last_seen_at >= _TOUCH_EVERY:
            await self._sessions.touch(session.id, now=now)
        return ResolvedSession(user=user, session=session)


class SignOut:
    def __init__(
        self,
        *,
        sessions: SessionStore,
        events: AuthEventLog,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._sessions = sessions
        self._events = events
        self._clock = clock or utcnow

    async def execute(self, token: str) -> None:
        """End the session this token belongs to. An unknown token is not an error."""
        if not token:
            return
        session = await self._sessions.get_by_token_hash(hash_token(token))
        if session is None or session.revoked_at is not None:
            return
        now = self._clock()
        await self._sessions.revoke(session.id, now=now)
        await self._events.record(
            event_type=LOGOUT,
            user_id=session.user_id,
            subject_hash="",
            client_hash="",
            occurred_at=now,
        )

    async def everywhere(self, user_id: UUID) -> int:
        """End every session the person has, on every device."""
        now = self._clock()
        ended = await self._sessions.revoke_all(user_id, now=now)
        await self._events.record(
            event_type=LOGOUT_ALL,
            user_id=user_id,
            subject_hash="",
            client_hash="",
            occurred_at=now,
        )
        return ended
