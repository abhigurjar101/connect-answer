"""Onboarding use cases: the checklist, the organization profile, branches, and go-live."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID

from connect.modules.tenants.application.setup_ports import (
    BranchStore,
    InvitationStore,
    MemberStore,
    ProfileStore,
    SkipStore,
    TenantLifecycle,
)
from connect.modules.tenants.domain.invitation import is_administrator
from connect.modules.tenants.domain.membership import MembershipRole
from connect.modules.tenants.domain.onboarding import (
    Checklist,
    OnboardingFacts,
    build_checklist,
    parse_skippable,
)
from connect.modules.tenants.domain.organization import (
    Address,
    Branch,
    TenantProfile,
    check_go_live_date,
    clean_address,
    clean_branch_name,
    clean_branch_phone,
    clean_legal_name,
    clean_npi,
    clean_tax_id,
)
from connect.modules.tenants.domain.tenant import Tenant, is_medical
from connect.platform.common.errors import ConflictError, NotFoundError, PermissionDeniedError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.contracts import GO_LIVE_REQUESTED
from connect.platform.messaging.ports import OutboxWriter


@dataclass(frozen=True, slots=True)
class Actor:
    """Who is asking. `role` is their role in this tenant, or None for staff."""

    user_id: UUID
    is_staff: bool
    role: MembershipRole | None

    def require_member(self) -> None:
        if not self.is_staff and self.role is None:
            raise PermissionDeniedError("tenant access denied")

    def require_administrator(self) -> None:
        if self.is_staff:
            return
        if self.role is None or not is_administrator(self.role):
            raise PermissionDeniedError("only a tenant administrator can do this")


@dataclass(frozen=True, slots=True)
class ProfileInput:
    legal_name: str
    tax_id: str
    npi: str
    address: Address
    go_live_date: date | None


@dataclass(frozen=True, slots=True)
class BranchInput:
    name: str
    address: Address
    phone: str
    npi: str


class OrganizationSetup:
    def __init__(
        self,
        *,
        tenants: TenantLifecycle,
        profiles: ProfileStore,
        branches: BranchStore,
        skips: SkipStore,
        members: MemberStore,
        invitations: InvitationStore,
        outbox: OutboxWriter,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._tenants = tenants
        self._profiles = profiles
        self._branches = branches
        self._skips = skips
        self._members = members
        self._invitations = invitations
        self._outbox = outbox
        self._clock = clock or utcnow

    async def _tenant(self, tenant_id: UUID) -> Tenant:
        tenant = await self._tenants.get(tenant_id)
        if tenant is None:
            raise NotFoundError("tenant not found")
        return tenant

    async def checklist(self, actor: Actor, tenant_id: UUID) -> tuple[Tenant, Checklist]:
        actor.require_member()
        tenant = await self._tenant(tenant_id)
        profile = self._kind(await self._profiles.get(tenant_id), tenant)
        facts = OnboardingFacts(
            organization_type=tenant.organization_type,
            lifecycle_status=tenant.lifecycle_status,
            profile_complete=profile is not None and profile.is_complete,
            branch_count=len(await self._branches.list(tenant_id)),
            member_count=len(await self._members.list(tenant_id)),
            invitation_count=len(await self._invitations.list(tenant_id)),
            skipped=await self._skips.list(tenant_id),
        )
        return tenant, build_checklist(facts)

    async def profile(self, actor: Actor, tenant_id: UUID) -> TenantProfile:
        actor.require_member()
        tenant = await self._tenant(tenant_id)
        found = await self._profiles.get(tenant_id) or TenantProfile(tenant_id=tenant_id)
        return replace(found, medical=is_medical(tenant.organization_type))

    @staticmethod
    def _kind(profile: TenantProfile | None, tenant: Tenant) -> TenantProfile | None:
        if profile is None:
            return None
        return replace(profile, medical=is_medical(tenant.organization_type))

    async def save_profile(
        self, actor: Actor, tenant_id: UUID, data: ProfileInput
    ) -> TenantProfile:
        """Saves a draft: any field may be empty, but a filled field must be valid."""
        actor.require_administrator()
        tenant = await self._tenant(tenant_id)
        medical = is_medical(tenant.organization_type)
        now = self._clock()
        profile = TenantProfile(
            tenant_id=tenant_id,
            legal_name=clean_legal_name(data.legal_name),
            # A business outside healthcare is not asked for these, so none is kept.
            tax_id=clean_tax_id(data.tax_id) if medical else "",
            npi=clean_npi(data.npi) if medical else "",
            address=clean_address(data.address),
            go_live_date=check_go_live_date(data.go_live_date, today=now.date()),
            updated_at=now,
            medical=medical,
        )
        await self._profiles.save(profile, updated_by=actor.user_id, now=now)
        return profile

    async def branches(self, actor: Actor, tenant_id: UUID) -> list[Branch]:
        actor.require_member()
        return await self._branches.list(tenant_id)

    async def add_branch(self, actor: Actor, tenant_id: UUID, data: BranchInput) -> Branch:
        actor.require_administrator()
        await self._tenant(tenant_id)
        now = self._clock()
        branch = Branch(
            id=new_id(),
            tenant_id=tenant_id,
            name=clean_branch_name(data.name),
            address=clean_address(data.address),
            phone=clean_branch_phone(data.phone),
            npi=clean_npi(data.npi),
            created_at=now,
            updated_at=now,
        )
        await self._branches.add(branch)
        await self._skips.remove(tenant_id, "branches")
        return branch

    async def update_branch(
        self, actor: Actor, tenant_id: UUID, branch_id: UUID, data: BranchInput
    ) -> Branch:
        actor.require_administrator()
        existing = await self._branches.get(tenant_id, branch_id)
        if existing is None:
            raise NotFoundError("branch not found")
        branch = Branch(
            id=existing.id,
            tenant_id=tenant_id,
            name=clean_branch_name(data.name),
            address=clean_address(data.address),
            phone=clean_branch_phone(data.phone),
            npi=clean_npi(data.npi),
            created_at=existing.created_at,
            updated_at=self._clock(),
        )
        await self._branches.update(branch)
        return branch

    async def delete_branch(self, actor: Actor, tenant_id: UUID, branch_id: UUID) -> None:
        actor.require_administrator()
        if not await self._branches.delete(tenant_id, branch_id):
            raise NotFoundError("branch not found")

    async def skip(self, actor: Actor, tenant_id: UUID, section: str) -> None:
        actor.require_administrator()
        key = parse_skippable(section)
        _tenant, checklist = await self.checklist(actor, tenant_id)
        target = next(item for item in checklist.sections if item.key == key)
        if not target.skippable:
            raise ConflictError("this section is required for your organization type")
        await self._skips.add(tenant_id, key, now=self._clock())

    async def request_go_live(self, actor: Actor, tenant_id: UUID) -> None:
        """Send the tenant to staff for approval. It does not activate anything."""
        actor.require_administrator()
        tenant, checklist = await self.checklist(actor, tenant_id)
        if tenant.lifecycle_status != "onboarding":
            raise ConflictError("this organization is not in setup")
        if not checklist.can_request_go_live:
            raise ConflictError("finish the required setup sections first")
        if not await self._tenants.request_go_live(tenant_id):
            raise ConflictError("this organization is not in setup")
        self._outbox.append(
            tenant_id=tenant_id,
            event_type=GO_LIVE_REQUESTED.type,
            payload={"tenant_id": str(tenant_id), "requested_by": str(actor.user_id)},
            occurred_at=self._clock(),
        )
