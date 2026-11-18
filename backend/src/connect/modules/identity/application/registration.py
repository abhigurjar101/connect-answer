"""Sign-up, email verification, and password reset.

None of these tell the caller whether an email address has an account. Sign-up, resend,
and forgot-password return the same answer either way, and the person learns the rest
from the email.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from connect.modules.identity.application.commands import RegisterCommand
from connect.modules.identity.application.ports import (
    AuthEventLog,
    CredentialStore,
    PasswordHasher,
    SessionStore,
    TokenStore,
    UserRepository,
)
from connect.modules.identity.application.services import PASSWORD_RESET
from connect.modules.identity.domain.errors import InvalidTokenError
from connect.modules.identity.domain.registration import (
    normalize_phone,
    require_terms,
    validate_full_name,
    validate_password,
)
from connect.modules.identity.domain.session import hash_key, hash_token, new_session_token
from connect.modules.identity.domain.token import TOKEN_LIFETIME, TokenPurpose, UserToken
from connect.modules.identity.domain.user import User, normalize_email
from connect.platform.common.errors import RateLimitedError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.contracts import (
    DUPLICATE_REGISTRATION,
    PASSWORD_CHANGED,
    PASSWORD_RESET_REQUESTED,
    VERIFICATION_REQUESTED,
    EventContract,
)
from connect.platform.messaging.ports import OutboxWriter
from connect.platform.tenancy.directory import OrganizationInvitationDesk, OrganizationRegistrar

REGISTER_ATTEMPT = "register_attempt"
ACCOUNT_REGISTERED = "account_registered"
ACCOUNT_EMAIL = "account_email"
EMAIL_VERIFIED = "email_verified"


@dataclass(frozen=True, slots=True)
class AccountPolicy:
    """Limits on the flows anyone can start without signing in."""

    max_registrations_per_client: int = 5
    registration_window: timedelta = timedelta(hours=1)
    max_emails_per_account: int = 3
    max_emails_per_client: int = 10
    email_window: timedelta = timedelta(hours=1)


class _AccountEmails:
    """Queue an account email, at most a few per address and per caller in a window."""

    def __init__(
        self,
        *,
        events: AuthEventLog,
        outbox: OutboxWriter,
        policy: AccountPolicy,
    ) -> None:
        self._events = events
        self._outbox = outbox
        self._policy = policy

    async def allowed(self, *, subject_hash: str, client_hash: str, now: datetime) -> bool:
        since = now - self._policy.email_window
        by_account = await self._events.count_since(
            event_type=ACCOUNT_EMAIL, since=since, subject_hash=subject_hash
        )
        if by_account >= self._policy.max_emails_per_account:
            return False
        by_client = await self._events.count_since(
            event_type=ACCOUNT_EMAIL, since=since, client_hash=client_hash
        )
        return by_client < self._policy.max_emails_per_client

    async def note_request(self, *, subject_hash: str, client_hash: str, now: datetime) -> None:
        """Count the request whether or not an account exists, so both cases throttle alike."""
        await self._events.record(
            event_type=ACCOUNT_EMAIL,
            user_id=None,
            subject_hash=subject_hash,
            client_hash=client_hash,
            occurred_at=now,
        )

    def queue(self, contract: EventContract, user_id: UUID, *, now: datetime) -> None:
        # The event names the user only. The worker creates the token when it sends.
        self._outbox.append(
            tenant_id=None,
            event_type=contract.type,
            payload={"user_id": str(user_id)},
            occurred_at=now,
        )


class Register:
    """Create the account, the organization, and the owner membership in one transaction."""

    def __init__(
        self,
        *,
        users: UserRepository,
        credentials: CredentialStore,
        events: AuthEventLog,
        hasher: PasswordHasher,
        organizations: OrganizationRegistrar,
        outbox: OutboxWriter,
        policy: AccountPolicy,
        invitations: OrganizationInvitationDesk | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._users = users
        self._credentials = credentials
        self._events = events
        self._hasher = hasher
        self._organizations = organizations
        self._invitations = invitations
        self._policy = policy
        self._clock = clock or utcnow
        self._emails = _AccountEmails(events=events, outbox=outbox, policy=policy)

    async def execute(self, command: RegisterCommand) -> bool:
        """True only when the person registered through an invitation from staff and can
        sign in straight away. Otherwise False, whether the email was new or already
        known: the two look the same to the caller."""
        # Validate everything first, so a known email cannot be told apart by which
        # error comes back.
        email = normalize_email(command.email)
        full_name = validate_full_name(command.full_name)
        phone = normalize_phone(command.phone)
        validate_password(command.password, email=email)
        terms_version = require_terms(command.accept_terms, command.terms_version)
        await self._organizations.check(
            name=command.organization_name, organization_type=command.organization_type
        )

        now = self._clock()
        subject_hash = hash_key(email)
        client_hash = hash_key(command.client_key)
        invited = await self._invited(command.invitation_token, email)
        attempts = await self._events.count_since(
            event_type=REGISTER_ATTEMPT,
            since=now - self._policy.registration_window,
            client_hash=client_hash,
        )
        if attempts >= self._policy.max_registrations_per_client:
            raise RateLimitedError("Too many registrations. Try again later.")
        await self._record(REGISTER_ATTEMPT, None, subject_hash, client_hash, now)

        # Hash in both branches so they take the same time.
        password_hash = await asyncio.to_thread(self._hasher.hash, command.password)
        may_email = await self._emails.allowed(
            subject_hash=subject_hash, client_hash=client_hash, now=now
        )
        await self._emails.note_request(subject_hash=subject_hash, client_hash=client_hash, now=now)

        existing = await self._users.get_by_email(email)
        if existing is not None:
            if may_email and existing.is_active:
                contract = (
                    DUPLICATE_REGISTRATION if existing.is_verified else VERIFICATION_REQUESTED
                )
                self._emails.queue(contract, existing.id, now=now)
            return False

        user = User(
            id=new_id(),
            email=email,
            full_name=full_name,
            phone=phone,
            status="active",
            # An invitation from staff was sent to this mailbox, so holding its token
            # proves the address, the same as a verification link.
            email_verified_at=now if invited else None,
            created_at=now,
            updated_at=now,
            terms_version=terms_version,
            terms_accepted_at=now,
        )
        await self._users.add(user)
        await self._credentials.set_hash(user.id, password_hash, now=now)
        await self._organizations.open(
            name=command.organization_name,
            organization_type=command.organization_type,
            owner_user_id=user.id,
            now=now,
        )
        await self._record(ACCOUNT_REGISTERED, user.id, subject_hash, client_hash, now)
        if invited and self._invitations is not None:
            await self._organizations.start_onboarding(user.id)
            await self._invitations.close(command.invitation_token, now=now)
            return True
        if may_email:
            self._emails.queue(VERIFICATION_REQUESTED, user.id, now=now)
        return False

    async def _invited(self, token: str, email: str) -> bool:
        """Whether a valid invitation from staff covers this registration."""
        if not token:
            return False
        found = await self._invitations.preview(token) if self._invitations is not None else None
        if found is None:
            raise InvalidTokenError("This invitation is not valid any more. Ask for a new one.")
        if found.email != email:
            raise ValidationError("register with the email address the invitation was sent to")
        return True

    async def _record(
        self,
        event_type: str,
        user_id: UUID | None,
        subject_hash: str,
        client_hash: str,
        now: datetime,
    ) -> None:
        await self._events.record(
            event_type=event_type,
            user_id=user_id,
            subject_hash=subject_hash,
            client_hash=client_hash,
            occurred_at=now,
        )


class RequestAccountEmail:
    """Resend the verification link, or start a password reset. Always answers the same."""

    def __init__(
        self,
        *,
        users: UserRepository,
        events: AuthEventLog,
        outbox: OutboxWriter,
        policy: AccountPolicy,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._users = users
        self._clock = clock or utcnow
        self._emails = _AccountEmails(events=events, outbox=outbox, policy=policy)

    async def resend_verification(self, *, email: str, client_key: str) -> None:
        user, now = await self._eligible(email, client_key)
        if user is not None and not user.is_verified:
            self._emails.queue(VERIFICATION_REQUESTED, user.id, now=now)

    async def forgot_password(self, *, email: str, client_key: str) -> None:
        """An unverified account gets the verification link instead: it has to prove
        the mailbox before it can set a password by email."""
        user, now = await self._eligible(email, client_key)
        if user is None:
            return
        contract = PASSWORD_RESET_REQUESTED if user.is_verified else VERIFICATION_REQUESTED
        self._emails.queue(contract, user.id, now=now)

    async def _eligible(self, email: str, client_key: str) -> tuple[User | None, datetime]:
        now = self._clock()
        try:
            cleaned = normalize_email(email)
        except ValidationError:
            return None, now
        subject_hash = hash_key(cleaned)
        client_hash = hash_key(client_key)
        allowed = await self._emails.allowed(
            subject_hash=subject_hash, client_hash=client_hash, now=now
        )
        await self._emails.note_request(subject_hash=subject_hash, client_hash=client_hash, now=now)
        if not allowed:
            return None, now
        user = await self._users.get_by_email(cleaned)
        if user is None or not user.is_active:
            return None, now
        return user, now


class IssueToken:
    """Make a one-time token for an email link. The worker calls this when it sends."""

    def __init__(self, *, tokens: TokenStore, clock: Callable[[], datetime] | None = None) -> None:
        self._tokens = tokens
        self._clock = clock or utcnow

    async def execute(self, user_id: UUID, purpose: TokenPurpose) -> str:
        now = self._clock()
        await self._tokens.retire_open(user_id, purpose, now=now)
        raw = new_session_token()
        await self._tokens.add(
            UserToken(
                id=new_id(),
                user_id=user_id,
                purpose=purpose,
                created_at=now,
                expires_at=now + TOKEN_LIFETIME[purpose],
                used_at=None,
            ),
            token_hash=hash_token(raw),
        )
        return raw


class VerifyEmail:
    def __init__(
        self,
        *,
        users: UserRepository,
        tokens: TokenStore,
        events: AuthEventLog,
        organizations: OrganizationRegistrar,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._users = users
        self._tokens = tokens
        self._events = events
        self._organizations = organizations
        self._clock = clock or utcnow

    async def execute(self, token: str) -> bool:
        """True when the token was good. The person's pending organization moves to onboarding."""
        now = self._clock()
        found = await _usable(self._tokens, token, "verify_email", now)
        user = await self._users.get(found.user_id) if found is not None else None
        if found is None or user is None or not user.is_active:
            return False
        await self._tokens.mark_used(found.id, now=now)
        if not user.is_verified:
            await self._users.mark_verified(user.id, now=now)
            await self._events.record(
                event_type=EMAIL_VERIFIED,
                user_id=user.id,
                subject_hash=hash_key(user.email),
                client_hash="",
                occurred_at=now,
            )
        await self._organizations.start_onboarding(user.id)
        return True


class ResetPassword:
    def __init__(
        self,
        *,
        users: UserRepository,
        credentials: CredentialStore,
        tokens: TokenStore,
        sessions: SessionStore,
        events: AuthEventLog,
        hasher: PasswordHasher,
        outbox: OutboxWriter,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._users = users
        self._credentials = credentials
        self._tokens = tokens
        self._sessions = sessions
        self._events = events
        self._hasher = hasher
        self._outbox = outbox
        self._clock = clock or utcnow

    async def execute(self, token: str, password: str) -> bool:
        """Set a new password, end every session, and tell the person by email.

        False for a bad token. A weak password raises `ValidationError` and leaves the
        token usable, so the person can try again from the same link.
        """
        now = self._clock()
        found = await _usable(self._tokens, token, "reset_password", now)
        user = await self._users.get(found.user_id) if found is not None else None
        if found is None or user is None or not user.is_active:
            return False
        validate_password(password, email=user.email)
        await self._credentials.set_hash(
            user.id, await asyncio.to_thread(self._hasher.hash, password), now=now
        )
        await self._tokens.mark_used(found.id, now=now)
        await self._sessions.revoke_all(user.id, now=now)
        await self._events.record(
            event_type=PASSWORD_RESET,
            user_id=user.id,
            subject_hash=hash_key(user.email),
            client_hash="",
            occurred_at=now,
        )
        self._outbox.append(
            tenant_id=None,
            event_type=PASSWORD_CHANGED.type,
            payload={"user_id": str(user.id)},
            occurred_at=now,
        )
        return True


async def _usable(
    tokens: TokenStore, token: str, purpose: TokenPurpose, now: datetime
) -> UserToken | None:
    if not token:
        return None
    found = await tokens.get_by_hash(hash_token(token))
    if found is None or found.purpose != purpose or not found.is_usable(now=now):
        return None
    return found
