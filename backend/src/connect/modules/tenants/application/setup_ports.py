"""What the onboarding and people use cases need from storage."""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.tenants.domain.branch_tree import BranchLink
from connect.modules.tenants.domain.invitation import InvitableRole, Invitation
from connect.modules.tenants.domain.membership import Membership
from connect.modules.tenants.domain.onboarding import SetupCounts
from connect.modules.tenants.domain.organization import Branch, TenantProfile
from connect.modules.tenants.domain.tenant import Tenant


class TenantLifecycle(Protocol):
    async def get(self, tenant_id: UUID) -> Tenant | None: ...

    async def request_go_live(self, tenant_id: UUID) -> bool:
        """Move the tenant from onboarding to pending approval. False if it was not there."""
        ...


class ProfileStore(Protocol):
    async def get(self, tenant_id: UUID) -> TenantProfile | None: ...

    async def save(self, profile: TenantProfile, *, updated_by: UUID, now: datetime) -> None: ...


class BranchStore(Protocol):
    async def list(self, tenant_id: UUID) -> list[Branch]: ...

    async def get(self, tenant_id: UUID, branch_id: UUID) -> Branch | None: ...

    async def add(self, branch: Branch) -> None: ...

    async def update(self, branch: Branch) -> None: ...

    async def delete(self, tenant_id: UUID, branch_id: UUID) -> bool: ...

    async def clear_default_billing(self, tenant_id: UUID, *, keep: UUID) -> None:
        """No branch but `keep` is the default for billing any more."""
        ...

    async def default_billing(self, tenant_id: UUID) -> Branch | None:
        """The active branch that is the default for billing, if one is."""
        ...


class BranchLinkStore(Protocol):
    """Each branch's parent branch, for roll-up reports (t_0091)."""

    async def links(self, tenant_id: UUID) -> list[BranchLink]: ...

    async def set_link(self, tenant_id: UUID, link: BranchLink, *, now: datetime) -> bool:
        """Change only the branch's parent and its dates. False if there is no such branch."""
        ...


class HealthcareSetupSource(Protocol):
    """What the other modules hold of a medical organization's setup: order types, doctors,
    payers, fee schedules and code catalogs. The hosts read it through each module's own
    application API, so `tenants` imports none of them."""

    async def counts(self, tenant_id: UUID) -> SetupCounts: ...


class SkipStore(Protocol):
    async def list(self, tenant_id: UUID) -> frozenset[str]: ...

    async def add(self, tenant_id: UUID, section: str, *, now: datetime) -> None: ...

    async def remove(self, tenant_id: UUID, section: str) -> None: ...


class MemberStore(Protocol):
    async def list(self, tenant_id: UUID) -> list[Membership]: ...

    async def get(self, tenant_id: UUID, user_id: UUID) -> Membership | None: ...

    async def set_role(self, tenant_id: UUID, user_id: UUID, role: InvitableRole) -> None: ...

    async def remove(self, tenant_id: UUID, user_id: UUID) -> None: ...


class InvitationStore(Protocol):
    async def list(self, tenant_id: UUID) -> list[Invitation]: ...

    async def get(self, tenant_id: UUID, invitation_id: UUID) -> Invitation | None: ...

    async def add(self, invitation: Invitation) -> None: ...

    async def revoke(self, invitation_id: UUID, *, now: datetime) -> None: ...
