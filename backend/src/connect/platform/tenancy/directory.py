"""What sign-in and sign-up need from the tenant registry. The tenants module implements these."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class TenantAccess:
    tenant_id: UUID
    name: str
    slug: str
    role: str
    code: str = ""
    lifecycle_status: str = "active"


# A person can work in a tenant only while it is in one of these states. A suspended or
# archived tenant stays in their list, so the web app can say why it is closed, but it is
# left out of the principal, so every tenant route refuses it.
ACCESSIBLE_STATUSES: frozenset[str] = frozenset({"onboarding", "pending_approval", "active"})


@dataclass(frozen=True, slots=True)
class TenantLabel:
    tenant_id: UUID
    name: str
    code: str
    lifecycle_status: str


class TenantCatalog(Protocol):
    """Names and states of tenants, for modules that list work by tenant."""

    async def describe(self, tenant_ids: list[UUID]) -> dict[UUID, TenantLabel]: ...

    async def page(self, *, query: str, limit: int, offset: int) -> tuple[list[TenantLabel], int]:
        """Tenants whose name or code contains `query`, by name, and how many match."""
        ...


class ModuleAccess(Protocol):
    """Which product modules a tenant has. Staff set this in the admin portal."""

    async def enabled(self, tenant_id: UUID) -> frozenset[str]: ...


class MembershipDirectory(Protocol):
    async def tenants_for(self, user_id: UUID) -> list[TenantAccess]: ...


@dataclass(frozen=True, slots=True)
class RegisteredOrganization:
    tenant_id: UUID
    code: str
    name: str


class OrganizationRegistrar(Protocol):
    async def check(self, *, name: str, organization_type: str) -> None:
        """Raise `ValidationError` when the name or the type would be refused."""
        ...

    async def open(
        self,
        *,
        name: str,
        organization_type: str,
        owner_user_id: UUID,
        now: datetime,
    ) -> RegisteredOrganization:
        """Create a tenant that is pending verification, owned by this person."""
        ...

    async def start_onboarding(self, owner_user_id: UUID) -> int:
        """Move the person's pending tenants on to onboarding. Returns how many moved."""
        ...


@dataclass(frozen=True, slots=True)
class InvitationPreview:
    tenant_id: UUID
    organization_name: str
    email: str
    role: str


class InvitationDesk(Protocol):
    """Used while the invited person is not signed in. The tenants module implements it."""

    async def preview(self, token: str) -> InvitationPreview | None:
        """The open invitation this token belongs to, or None."""
        ...

    async def accept(self, token: str, user_id: UUID, *, now: datetime) -> bool:
        """Add the membership the invitation names and close it. False if it is not open."""
        ...


@dataclass(frozen=True, slots=True)
class PersonSummary:
    user_id: UUID
    email: str
    full_name: str


class PeopleDirectory(Protocol):
    """Names and addresses of account holders. The identity module implements it."""

    async def describe(self, user_ids: list[UUID]) -> dict[UUID, PersonSummary]: ...

    async def find_by_email(self, email: str) -> PersonSummary | None: ...


@dataclass(frozen=True, slots=True)
class OrganizationInvitationPreview:
    email: str
    organization_name: str
    organization_type: str


class OrganizationInvitationDesk(Protocol):
    """An invitation from staff to register an organization. The tenants module implements it."""

    async def preview(self, token: str) -> OrganizationInvitationPreview | None:
        """The open invitation this token belongs to, or None."""
        ...

    async def close(self, token: str, *, now: datetime) -> bool:
        """Mark the invitation accepted. False if it is not open."""
        ...
