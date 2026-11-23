"""Sign-up, email verification, and password reset.

A sign-up creates the organization (pending verification) and a pending registration in the
control plane; the owner's account appears in the organization's own database once the address
is verified and the database exists (decisions D22, D34). Password reset happens inside one
organization's database (D30): the person names the organization first (D33).

None of these tell the caller whether an email address has an account. Resend and
forgot-password answer the same either way, and the person learns the rest from the email.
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
    PendingRegistrations,
    SessionStore,
    TokenStore,
    UserRepository,
)
from connect.modules.identity.application.services import PASSWORD_RESET
from connect.modules.identity.domain.errors import InvalidTokenError
from connect.modules.identity.domain.registration import (
    PendingRegistration,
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

    def queue(
        self,
        contract: EventContract,
        payload: dict[str, object],
        *,
        tenant_id: UUID | None,
        now: datetime,
    ) -> None:
        # The event names who and where only. The worker creates the token when it sends.
        self._outbox.append(
            tenant_id=tenant_id, event_type=contract.type, payload=payload, occurred_at=now
        )


class Register:
    """Create the organization (pending verification) and its pending registration."""

    def __init__(
        self,
        *,
        pending: PendingRegistrations,
        events: AuthEventLog,
        hasher: PasswordHasher,
        organizations: OrganizationRegistrar,
        outbox: OutboxWriter,
        policy: AccountPolicy,
        invitations: OrganizationInvitationDesk | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._pending = pending
        self._events = events
        self._hasher = hasher
        self._organizations = organizations
        self._invitations = invitations
        self._policy = policy
        self._clock = clock or utcnow
        self._emails = _AccountEmails(events=events, outbox=outbox, policy=policy)

    async def execute(self, command: RegisterCommand) -> bool:
        """True only when the person registered through an invitation from staff: the
        address is proven, so the organization's database is on its way and they can sign
        in once it is ready. Otherwise False, and a verification email is on its way."""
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
        await self._record(REGISTER_ATTEMPT, subject_hash, client_hash, now)

        password_hash = await asyncio.to_thread(self._hasher.hash, command.password)
        may_email = await self._emails.allowed(
            subject_hash=subject_hash, client_hash=client_hash, now=now
        )
        await self._emails.note_request(subject_hash=subject_hash, client_hash=client_hash, now=now)

        organization = await self._organizations.open(
            name=command.organization_name,
            organization_type=command.organization_type,
            now=now,
        )
        pending = PendingRegistration(
            id=new_id(),
            tenant_id=organization.tenant_id,
            email=email,
            full_name=full_name,
            phone=phone,
            password_hash=password_hash,
            terms_version=terms_version,
            terms_accepted_at=now,
            created_at=now,
            # An invitation from staff was sent to this mailbox, so holding its token
            # proves the address, the same as a verification link.
            verified_at=now if invited else None,
        )
        await self._pending.add(pending)
        await self._record(ACCOUNT_REGISTERED, subject_hash, client_hash, now)
        if invited and self._invitations is not None:
            await self._organizations.start_onboarding(organization.tenant_id)
            await self._invitations.close(command.invitation_token, now=now)
            return True
        if may_email:
            self._emails.queue(
                VERIFICATION_REQUESTED, {"pending_id": str(pending.id)}, tenant_id=None, now=now
            )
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
        self, event_type: str, subject_hash: str, client_hash: str, now: datetime
    ) -> None:
        await self._events.record(
            event_type=event_type,
            user_id=None,
            subject_hash=subject_hash,
            client_hash=client_hash,
            occurred_at=now,
        )


class ResendVerification:
    """Send the verification link again for every unverified sign-up of this address."""

    def __init__(
        self,
        *,
        pending: PendingRegistrations,
        events: AuthEventLog,
        outbox: OutboxWriter,
        policy: AccountPolicy,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._pending = pending
        self._clock = clock or utcnow
        self._emails = _AccountEmails(events=events, outbox=outbox, policy=policy)

    async def execute(self, *, email: str, client_key: str) -> None:
        now = self._clock()
        try:
            cleaned = normalize_email(email)
        except ValidationError:
            return
        subject_hash, client_hash = hash_key(cleaned), hash_key(client_key)
        allowed = await self._emails.allowed(
            subject_hash=subject_hash, client_hash=client_hash, now=now
        )
        await self._emails.note_request(subject_hash=subject_hash, client_hash=client_hash, now=now)
        if not allowed:
            return
        for pending in await self._pending.unverified_for_email(cleaned):
            self._emails.queue(
                VERIFICATION_REQUESTED, {"pending_id": str(pending.id)}, tenant_id=None, now=now
            )


class ForgotPassword:
    """Start a password reset in one organization. Always answers the same."""

    def __init__(
        self,
        *,
        users: UserRepository,
        events: AuthEventLog,
        outbox: OutboxWriter,
        policy: AccountPolicy,
        tenant_id: UUID,
        organization_code: str,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._users = users
        self._tenant_id = tenant_id
        self._code = organization_code
        self._clock = clock or utcnow
        self._emails = _AccountEmails(events=events, outbox=outbox, policy=policy)

    async def execute(self, *, email: str, client_key: str) -> None:
        now = self._clock()
        try:
            cleaned = normalize_email(email)
        except ValidationError:
            return
        subject_hash, client_hash = hash_key(cleaned), hash_key(client_key)
        allowed = await self._emails.allowed(
            subject_hash=subject_hash, client_hash=client_hash, now=now
        )
        await self._emails.note_request(subject_hash=subject_hash, client_hash=client_hash, now=now)
        if not allowed:
            return
        user = await self._users.get_by_email(cleaned)
        if user is None or not user.is_active:
            return
        self._emails.queue(
            PASSWORD_RESET_REQUESTED,
            {"user_id": str(user.id), "organization": self._code},
            tenant_id=self._tenant_id,
            now=now,
        )


class IssueVerification:
    """Make the one-time verification token for a pending sign-up. The worker calls this
    when it sends the email; a newer token replaces an older one."""

    def __init__(
        self, *, pending: PendingRegistrations, clock: Callable[[], datetime] | None = None
    ) -> None:
        self._pending = pending
        self._clock = clock or utcnow

    async def execute(self, pending_id: UUID) -> tuple[PendingRegistration, str] | None:
        found = await self._pending.get(pending_id)
        if found is None or found.is_verified:
            return None
        raw = new_session_token()
        await self._pending.set_token(
            found.id,
            hash_token(raw),
            expires_at=self._clock() + TOKEN_LIFETIME["verify_email"],
        )
        return found, raw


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
    """The owner proved the address: the organization moves to onboarding and its database
    is queued. The account itself is created once the database exists (D34)."""

    def __init__(
        self,
        *,
        pending: PendingRegistrations,
        events: AuthEventLog,
        organizations: OrganizationRegistrar,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._pending = pending
        self._events = events
        self._organizations = organizations
        self._clock = clock or utcnow

    async def execute(self, token: str) -> bool:
        """True when the token was good."""
        if not token:
            return False
        now = self._clock()
        found = await self._pending.by_token_hash(hash_token(token))
        if found is None or not found.token_usable(now=now):
            return False
        await self._pending.mark_verified(found.id, now=now)
        await self._events.record(
            event_type=EMAIL_VERIFIED,
            user_id=None,
            subject_hash=hash_key(found.email),
            client_hash="",
            occurred_at=now,
        )
        await self._organizations.start_onboarding(found.tenant_id)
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
        tenant_id: UUID | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._users = users
        self._credentials = credentials
        self._tokens = tokens
        self._sessions = sessions
        self._events = events
        self._hasher = hasher
        self._outbox = outbox
        self._tenant_id = tenant_id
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
            tenant_id=self._tenant_id,
            event_type=PASSWORD_CHANGED.type,
            payload={"user_id": str(user.id)},
            occurred_at=now,
        )
        return True


def new_owner(pending: PendingRegistration, *, now: datetime) -> User:
    """The owner's account, made from the verified sign-up once the database exists."""
    return User(
        id=pending.id,
        email=pending.email,
        full_name=pending.full_name,
        phone=pending.phone,
        status="active",
        email_verified_at=pending.verified_at or now,
        created_at=pending.created_at,
        updated_at=now,
        terms_version=pending.terms_version,
        terms_accepted_at=pending.terms_accepted_at,
    )


async def _usable(
    tokens: TokenStore, token: str, purpose: TokenPurpose, now: datetime
) -> UserToken | None:
    if not token:
        return None
    found = await tokens.get_by_hash(hash_token(token))
    if found is None or found.purpose != purpose or not found.is_usable(now=now):
        return None
    return found
