"""Accept an invitation to join a tenant.

Holding the emailed token proves control of the mailbox, the same as a verification
link. So a brand-new person gets a verified account, and a person who already has a
verified account just gains the membership.

An account that exists but was never verified is treated as new: the invited person
sets the password. Otherwise someone could register another person's address first,
wait for them to be invited, and sign in with the password they chose.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from connect.modules.identity.application.ports import (
    AuthEventLog,
    CredentialStore,
    PasswordHasher,
    SessionStore,
    UserRepository,
)
from connect.modules.identity.domain.registration import (
    require_terms,
    validate_full_name,
    validate_password,
)
from connect.modules.identity.domain.session import hash_key
from connect.modules.identity.domain.user import User
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.tenancy.directory import InvitationDesk, OrganizationRegistrar

INVITATION_ACCEPTED = "invitation_accepted"


@dataclass(frozen=True, slots=True)
class InvitationView:
    organization_name: str
    email: str
    role: str
    needs_account: bool


@dataclass(frozen=True, slots=True)
class AcceptCommand:
    token: str
    full_name: str = ""
    password: str = ""
    accept_terms: bool = False
    terms_version: str = ""


class Invitations:
    def __init__(
        self,
        *,
        users: UserRepository,
        credentials: CredentialStore,
        sessions: SessionStore,
        events: AuthEventLog,
        hasher: PasswordHasher,
        desk: InvitationDesk,
        organizations: OrganizationRegistrar,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._users = users
        self._credentials = credentials
        self._sessions = sessions
        self._events = events
        self._hasher = hasher
        self._desk = desk
        self._organizations = organizations
        self._clock = clock or utcnow

    async def preview(self, token: str) -> InvitationView | None:
        """What the invitation offers, and whether the person must create an account."""
        found = await self._desk.preview(token)
        if found is None:
            return None
        user = await self._users.get_by_email(found.email)
        if user is not None and not user.is_active:
            return None
        return InvitationView(
            organization_name=found.organization_name,
            email=found.email,
            role=found.role,
            needs_account=user is None or not user.is_verified,
        )

    async def accept(self, command: AcceptCommand) -> bool:
        """False for an invitation that is not open. A bad name or password raises
        `ValidationError` and leaves the invitation open."""
        found = await self._desk.preview(command.token)
        if found is None:
            return False
        now = self._clock()
        user = await self._users.get_by_email(found.email)
        if user is not None and not user.is_active:
            return False
        if user is None or not user.is_verified:
            user = await self._create_or_claim(user, found.email, command, now)
        if not await self._desk.accept(command.token, user.id, now=now):
            return False
        await self._events.record(
            event_type=INVITATION_ACCEPTED,
            user_id=user.id,
            subject_hash=hash_key(user.email),
            client_hash="",
            occurred_at=now,
        )
        return True

    async def _create_or_claim(
        self, existing: User | None, email: str, command: AcceptCommand, now: datetime
    ) -> User:
        full_name = validate_full_name(command.full_name)
        validate_password(command.password, email=email)
        terms_version = require_terms(command.accept_terms, command.terms_version)
        password_hash = await asyncio.to_thread(self._hasher.hash, command.password)
        if existing is None:
            user = User(
                id=new_id(),
                email=email,
                full_name=full_name,
                phone="",
                status="active",
                email_verified_at=now,
                created_at=now,
                updated_at=now,
                terms_version=terms_version,
                terms_accepted_at=now,
            )
            await self._users.add(user)
            await self._credentials.set_hash(user.id, password_hash, now=now)
            return user
        # Unverified account: the invited person takes it over with their own password.
        await self._credentials.set_hash(existing.id, password_hash, now=now)
        await self._sessions.revoke_all(existing.id, now=now)
        await self._users.rename(existing.id, full_name, now=now)
        await self._users.mark_verified(existing.id, now=now)
        # If they had registered an organization of their own, it can move on now.
        await self._organizations.start_onboarding(existing.id)
        return existing
