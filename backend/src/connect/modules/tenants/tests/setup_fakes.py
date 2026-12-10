"""In-memory ports for onboarding and people use case tests."""

from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from uuid import UUID

from connect.modules.tenants.application.people import People
from connect.modules.tenants.application.setup import Actor, OrganizationSetup
from connect.modules.tenants.domain.invitation import InvitableRole, Invitation
from connect.modules.tenants.domain.membership import Membership, MembershipRole
from connect.modules.tenants.domain.organization import Branch, TenantProfile
from connect.modules.tenants.domain.tenant import (
    LifecycleStatus,
    OrganizationType,
    Tenant,
    TenantId,
    is_medical,
)
from connect.modules.tenants.tests.fakes import MemoryOutbox
from connect.platform.audit import AuditRecord
from connect.platform.common.ids import new_id
from connect.platform.tenancy.directory import PersonSummary

NOW = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)


class MemoryLifecycle:
    def __init__(self) -> None:
        self.rows: dict[UUID, Tenant] = {}

    async def get(self, tenant_id: UUID) -> Tenant | None:
        return self.rows.get(tenant_id)

    async def request_go_live(self, tenant_id: UUID) -> bool:
        tenant = self.rows.get(tenant_id)
        if tenant is None or tenant.lifecycle_status != "onboarding":
            return False
        self.rows[tenant_id] = replace(tenant, lifecycle_status="pending_approval")
        return True


class MemoryProfiles:
    def __init__(self) -> None:
        self.rows: dict[UUID, TenantProfile] = {}
        self.saved_by: dict[UUID, UUID] = {}

    async def get(self, tenant_id: UUID) -> TenantProfile | None:
        return self.rows.get(tenant_id)

    async def save(self, profile: TenantProfile, *, updated_by: UUID, now: datetime) -> None:
        del now
        self.rows[profile.tenant_id] = profile
        self.saved_by[profile.tenant_id] = updated_by


class MemoryBranches:
    def __init__(self) -> None:
        self.rows: dict[UUID, Branch] = {}

    async def list(self, tenant_id: UUID) -> list[Branch]:
        return [item for item in self.rows.values() if item.tenant_id == tenant_id]

    async def get(self, tenant_id: UUID, branch_id: UUID) -> Branch | None:
        branch = self.rows.get(branch_id)
        return branch if branch is not None and branch.tenant_id == tenant_id else None

    async def add(self, branch: Branch) -> None:
        self.rows[branch.id] = branch

    async def update(self, branch: Branch) -> None:
        self.rows[branch.id] = branch

    async def delete(self, tenant_id: UUID, branch_id: UUID) -> bool:
        if await self.get(tenant_id, branch_id) is None:
            return False
        del self.rows[branch_id]
        return True

    async def clear_default_billing(self, tenant_id: UUID, *, keep: UUID) -> None:
        for key, item in list(self.rows.items()):
            if item.tenant_id == tenant_id and item.id != keep and item.default_billing:
                self.rows[key] = replace(item, default_billing=False)

    async def default_billing(self, tenant_id: UUID) -> Branch | None:
        return next(
            (
                item
                for item in self.rows.values()
                if item.tenant_id == tenant_id and item.default_billing and item.active
            ),
            None,
        )


class MemorySkips:
    def __init__(self) -> None:
        self.rows: set[tuple[UUID, str]] = set()

    async def list(self, tenant_id: UUID) -> frozenset[str]:
        return frozenset(section for tenant, section in self.rows if tenant == tenant_id)

    async def add(self, tenant_id: UUID, section: str, *, now: datetime) -> None:
        del now
        self.rows.add((tenant_id, section))

    async def remove(self, tenant_id: UUID, section: str) -> None:
        self.rows.discard((tenant_id, section))


class MemoryMembers:
    def __init__(self) -> None:
        self.rows: list[Membership] = []

    async def list(self, tenant_id: UUID) -> list[Membership]:
        return [item for item in self.rows if item.tenant_id.value == tenant_id]

    async def get(self, tenant_id: UUID, user_id: UUID) -> Membership | None:
        return next(
            (item for item in await self.list(tenant_id) if item.user_id == user_id),
            None,
        )

    async def set_role(self, tenant_id: UUID, user_id: UUID, role: InvitableRole) -> None:
        self.rows = [
            replace(item, role=role)
            if item.tenant_id.value == tenant_id and item.user_id == user_id
            else item
            for item in self.rows
        ]

    async def remove(self, tenant_id: UUID, user_id: UUID) -> None:
        self.rows = [
            item
            for item in self.rows
            if not (item.tenant_id.value == tenant_id and item.user_id == user_id)
        ]


class MemoryInvitations:
    def __init__(self) -> None:
        self.rows: dict[UUID, Invitation] = {}

    async def list(self, tenant_id: UUID) -> list[Invitation]:
        return [item for item in self.rows.values() if item.tenant_id == tenant_id]

    async def get(self, tenant_id: UUID, invitation_id: UUID) -> Invitation | None:
        invitation = self.rows.get(invitation_id)
        if invitation is None or invitation.tenant_id != tenant_id:
            return None
        return invitation

    async def add(self, invitation: Invitation) -> None:
        self.rows[invitation.id] = invitation

    async def revoke(self, invitation_id: UUID, *, now: datetime) -> None:
        self.rows[invitation_id] = replace(self.rows[invitation_id], revoked_at=now)


class MemoryPeopleDirectory:
    def __init__(self) -> None:
        self.rows: dict[UUID, PersonSummary] = {}

    def add(self, email: str, full_name: str = "Test Person") -> UUID:
        user_id = new_id()
        self.rows[user_id] = PersonSummary(user_id=user_id, email=email, full_name=full_name)
        return user_id

    async def describe(self, user_ids: list[UUID]) -> dict[UUID, PersonSummary]:
        return {user_id: self.rows[user_id] for user_id in user_ids if user_id in self.rows}

    async def find_by_email(self, email: str) -> PersonSummary | None:
        return next((item for item in self.rows.values() if item.email == email), None)


class MemoryAudit:
    def __init__(self) -> None:
        self.entries: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)

    @property
    def actions(self) -> list[str]:
        return [entry.action for entry in self.entries]


@dataclass
class SetupWorld:
    """One tenant with an owner, wired to in-memory stores."""

    organization_type: OrganizationType = "clinic"
    lifecycle_status: LifecycleStatus = "onboarding"
    tenants: MemoryLifecycle = field(default_factory=MemoryLifecycle)
    profiles: MemoryProfiles = field(default_factory=MemoryProfiles)
    branches: MemoryBranches = field(default_factory=MemoryBranches)
    skips: MemorySkips = field(default_factory=MemorySkips)
    members: MemoryMembers = field(default_factory=MemoryMembers)
    invitations: MemoryInvitations = field(default_factory=MemoryInvitations)
    directory: MemoryPeopleDirectory = field(default_factory=MemoryPeopleDirectory)
    outbox: MemoryOutbox = field(default_factory=MemoryOutbox)
    audit: MemoryAudit = field(default_factory=MemoryAudit)
    tenant_id: UUID = field(default_factory=new_id)
    owner_id: UUID = field(init=False)

    def __post_init__(self) -> None:
        self.tenants.rows[self.tenant_id] = Tenant(
            id=TenantId(self.tenant_id),
            name="Example Clinic",
            slug="example-clinic",
            healthcare_enabled=is_medical(self.organization_type),
            created_at=NOW,
            updated_at=NOW,
            code="CA-7KQ2M9XA",
            organization_type=self.organization_type,
            lifecycle_status=self.lifecycle_status,
        )
        self.owner_id = self.join("owner@example.test", "owner")

    def join(self, email: str, role: MembershipRole, *, tenant_id: UUID | None = None) -> UUID:
        user_id = self.directory.add(email)
        self.members.rows.append(
            Membership(
                id=new_id(),
                tenant_id=TenantId(tenant_id or self.tenant_id),
                user_id=user_id,
                role=role,
                created_at=NOW,
            )
        )
        return user_id

    async def actor(self, user_id: UUID | None = None) -> Actor:
        who = user_id or self.owner_id
        membership = await self.members.get(self.tenant_id, who)
        return Actor(user_id=who, is_staff=False, role=membership.role if membership else None)

    @property
    def setup(self) -> OrganizationSetup:
        return OrganizationSetup(
            tenants=self.tenants,
            profiles=self.profiles,
            branches=self.branches,
            skips=self.skips,
            members=self.members,
            invitations=self.invitations,
            outbox=self.outbox,
            clock=lambda: NOW,
        )

    @property
    def people(self) -> People:
        return People(
            members=self.members,
            invitations=self.invitations,
            directory=self.directory,
            outbox=self.outbox,
            audit=self.audit,
            clock=lambda: NOW,
        )
