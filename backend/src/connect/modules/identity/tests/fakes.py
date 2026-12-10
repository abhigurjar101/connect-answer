"""In-memory ports for account use case tests."""

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

from connect.modules.identity.domain.registration import PendingRegistration
from connect.modules.identity.domain.session import UserSession
from connect.modules.identity.domain.token import TokenPurpose, UserToken
from connect.modules.identity.domain.user import User, UserStatus
from connect.platform.common.errors import ValidationError
from connect.platform.common.ids import new_id
from connect.platform.tenancy.directory import (
    InvitationPreview,
    OrganizationInvitationPreview,
    RegisteredOrganization,
)

CREATED = datetime(2026, 11, 1, tzinfo=UTC)


def make_user(
    email: str = "owner@example.test",
    *,
    verified: bool = True,
    status: UserStatus = "active",
) -> User:
    return User(
        id=new_id(),
        email=email,
        full_name="Sam Owner",
        phone="",
        status=status,
        email_verified_at=CREATED if verified else None,
        created_at=CREATED,
        updated_at=CREATED,
    )


class MemoryUsers:
    def __init__(self) -> None:
        self.rows: dict[UUID, User] = {}

    async def add(self, user: User) -> None:
        self.rows[user.id] = user

    async def get(self, user_id: UUID) -> User | None:
        return self.rows.get(user_id)

    async def get_by_email(self, email: str) -> User | None:
        return next((item for item in self.rows.values() if item.email == email), None)

    async def mark_verified(self, user_id: UUID, *, now: datetime) -> None:
        self.rows[user_id] = replace(self.rows[user_id], email_verified_at=now)

    async def rename(self, user_id: UUID, full_name: str, *, now: datetime) -> None:
        del now
        self.rows[user_id] = replace(self.rows[user_id], full_name=full_name)


class MemoryTokens:
    def __init__(self) -> None:
        self.rows: dict[UUID, UserToken] = {}
        self.hashes: dict[str, UUID] = {}

    async def add(self, token: UserToken, *, token_hash: str) -> None:
        self.rows[token.id] = token
        self.hashes[token_hash] = token.id

    async def get_by_hash(self, token_hash: str) -> UserToken | None:
        token_id = self.hashes.get(token_hash)
        return None if token_id is None else self.rows[token_id]

    async def mark_used(self, token_id: UUID, *, now: datetime) -> None:
        self.rows[token_id] = replace(self.rows[token_id], used_at=now)

    async def retire_open(self, user_id: UUID, purpose: TokenPurpose, *, now: datetime) -> None:
        for token in list(self.rows.values()):
            if token.user_id == user_id and token.purpose == purpose and token.used_at is None:
                await self.mark_used(token.id, now=now)


class MemoryOutbox:
    def __init__(self) -> None:
        self.events: list[tuple[UUID | None, str, dict[str, object]]] = []

    def append(
        self,
        *,
        tenant_id: UUID | None,
        event_type: str,
        payload: Mapping[str, object],
        occurred_at: datetime,
    ) -> UUID:
        del occurred_at
        self.events.append((tenant_id, event_type, dict(payload)))
        return new_id()


class MemoryRegistrar:
    """Stands in for the tenants module: organizations by id, with their state."""

    TYPES = frozenset({"clinic", "hospital", "business"})

    def __init__(self) -> None:
        self.opened: list[tuple[str, str, UUID]] = []
        self.status: dict[UUID, str] = {}
        self.provisioning: list[UUID] = []

    async def check(self, *, name: str, organization_type: str) -> None:
        if not name.strip():
            raise ValidationError("name must be 1-200 characters")
        if organization_type not in self.TYPES:
            raise ValidationError("choose an organization type from the list")

    async def open(
        self, *, name: str, organization_type: str, now: datetime
    ) -> RegisteredOrganization:
        del now
        await self.check(name=name, organization_type=organization_type)
        tenant_id = new_id()
        self.opened.append((name, organization_type, tenant_id))
        self.status[tenant_id] = "pending_verification"
        return RegisteredOrganization(tenant_id=tenant_id, code="CA-TEST2345", name=name)

    async def start_onboarding(self, tenant_id: UUID) -> bool:
        if self.status.get(tenant_id) != "pending_verification":
            return False
        self.status[tenant_id] = "onboarding"
        self.provisioning.append(tenant_id)
        return True


class MemoryPending:
    """Stands in for the control plane's pending registrations (D34)."""

    def __init__(self) -> None:
        self.rows: dict[UUID, PendingRegistration] = {}
        self.token_hashes: dict[UUID, str] = {}

    async def add(self, pending: PendingRegistration) -> None:
        self.rows[pending.id] = pending

    async def get(self, pending_id: UUID) -> PendingRegistration | None:
        return self.rows.get(pending_id)

    async def for_tenant(self, tenant_id: UUID) -> PendingRegistration | None:
        return next((p for p in self.rows.values() if p.tenant_id == tenant_id), None)

    async def unverified_for_email(self, email: str) -> list[PendingRegistration]:
        return [p for p in self.rows.values() if p.email == email and not p.is_verified]

    async def by_token_hash(self, token_hash: str) -> PendingRegistration | None:
        found = next((i for i, h in self.token_hashes.items() if h == token_hash), None)
        return None if found is None else self.rows.get(found)

    async def set_token(self, pending_id: UUID, token_hash: str, *, expires_at: datetime) -> None:
        self.token_hashes[pending_id] = token_hash
        self.rows[pending_id] = replace(self.rows[pending_id], verify_expires_at=expires_at)

    async def mark_verified(self, pending_id: UUID, *, now: datetime) -> None:
        self.token_hashes.pop(pending_id, None)
        self.rows[pending_id] = replace(
            self.rows[pending_id], verified_at=now, verify_expires_at=None
        )

    async def delete(self, pending_id: UUID) -> None:
        self.rows.pop(pending_id, None)
        self.token_hashes.pop(pending_id, None)

    async def expired_unverified(self, *, created_before: datetime) -> list[PendingRegistration]:
        return [
            p for p in self.rows.values() if not p.is_verified and p.created_at < created_before
        ]


class MemoryCredentials:
    def __init__(self) -> None:
        self.hashes: dict[UUID, str] = {}
        self.changed: dict[UUID, datetime] = {}

    async def get_hash(self, user_id: UUID) -> str | None:
        return self.hashes.get(user_id)

    async def set_hash(
        self, user_id: UUID, password_hash: str, *, now: datetime, changed: bool = True
    ) -> None:
        self.hashes[user_id] = password_hash
        if changed or user_id not in self.changed:
            self.changed[user_id] = now

    async def changed_at(self, user_id: UUID) -> datetime | None:
        return self.changed.get(user_id)


class MemorySessions:
    def __init__(self) -> None:
        self.rows: dict[UUID, UserSession] = {}
        self.token_hashes: dict[str, UUID] = {}

    async def add(
        self,
        session: UserSession,
        *,
        token_hash: str,
        user_agent: str,
        client_hash: str,
    ) -> None:
        del user_agent, client_hash
        self.rows[session.id] = session
        self.token_hashes[token_hash] = session.id

    async def get_by_token_hash(self, token_hash: str) -> UserSession | None:
        session_id = self.token_hashes.get(token_hash)
        return None if session_id is None else self.rows[session_id]

    async def touch(self, session_id: UUID, *, now: datetime) -> None:
        self.rows[session_id] = replace(self.rows[session_id], last_seen_at=now)

    async def revoke(self, session_id: UUID, *, now: datetime) -> None:
        self.rows[session_id] = replace(self.rows[session_id], revoked_at=now)

    async def revoke_all(self, user_id: UUID, *, now: datetime) -> int:
        open_ids = [
            item.id
            for item in self.rows.values()
            if item.user_id == user_id and item.revoked_at is None
        ]
        for session_id in open_ids:
            await self.revoke(session_id, now=now)
        return len(open_ids)

    async def purge_ended_before(self, cutoff: datetime) -> int:
        ended = [item.id for item in self.rows.values() if item.expires_at < cutoff]
        for session_id in ended:
            del self.rows[session_id]
        return len(ended)


class MemoryEvents:
    def __init__(self) -> None:
        self.rows: list[tuple[str, UUID | None, str, str, datetime]] = []

    async def record(
        self,
        *,
        event_type: str,
        user_id: UUID | None,
        subject_hash: str,
        client_hash: str,
        occurred_at: datetime,
    ) -> None:
        self.rows.append((event_type, user_id, subject_hash, client_hash, occurred_at))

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
            for kind, _user, subject, client, at in self.rows
            if kind == event_type
            and at >= since
            and (subject_hash is None or subject == subject_hash)
            and (client_hash is None or client == client_hash)
        )

    async def latest(self, *, event_type: str, subject_hash: str) -> datetime | None:
        times = [
            at
            for kind, _user, subject, _client, at in self.rows
            if kind == event_type and subject == subject_hash
        ]
        return max(times) if times else None

    def types(self) -> list[str]:
        return [row[0] for row in self.rows]


class PlainHasher:
    """Readable stand-in for argon2. `old$` marks a hash made with outdated settings."""

    def __init__(self) -> None:
        self.burned = 0
        self.verified = 0

    def hash(self, password: str) -> str:
        return f"plain${password}"

    def verify(self, password_hash: str, password: str) -> bool:
        self.verified += 1
        return password_hash in {f"plain${password}", f"old${password}"}

    def needs_rehash(self, password_hash: str) -> bool:
        return password_hash.startswith("old$")

    def burn(self, password: str) -> None:
        del password
        self.burned += 1


class MemoryDesk:
    """Stands in for the tenants module: invitations keyed by their token."""

    def __init__(self) -> None:
        self.open: dict[str, InvitationPreview] = {}
        self.accepted: list[tuple[UUID, UUID, str]] = []

    def offer(self, token: str, email: str, role: str = "member") -> UUID:
        tenant_id = new_id()
        self.open[token] = InvitationPreview(
            tenant_id=tenant_id, organization_name="Example Clinic", email=email, role=role
        )
        return tenant_id

    async def preview(self, token: str) -> InvitationPreview | None:
        return self.open.get(token)

    async def accept(self, token: str, user_id: UUID, *, now: datetime) -> bool:
        del now
        found = self.open.pop(token, None)
        if found is None:
            return False
        self.accepted.append((found.tenant_id, user_id, found.role))
        return True


class MemoryOrganizationDesk:
    """Stands in for the tenants module: invitations from staff, keyed by their token."""

    def __init__(self) -> None:
        self.open: dict[str, OrganizationInvitationPreview] = {}
        self.closed: list[str] = []

    def offer(self, token: str, email: str, name: str = "Example Clinic") -> None:
        self.open[token] = OrganizationInvitationPreview(
            email=email, organization_name=name, organization_type="clinic"
        )

    async def preview(self, token: str) -> OrganizationInvitationPreview | None:
        return self.open.get(token)

    async def close(self, token: str, *, now: datetime) -> bool:
        del now
        if self.open.pop(token, None) is None:
            return False
        self.closed.append(token)
        return True
