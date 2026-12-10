"""Onboarding use cases: the checklist, the organization profile, branches, and go-live."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID

from connect.modules.tenants.application.setup_ports import (
    BranchLinkStore,
    BranchStore,
    HealthcareSetupSource,
    InvitationStore,
    MemberStore,
    ProfileStore,
    SkipStore,
    TenantLifecycle,
)
from connect.modules.tenants.domain.branch_details import (
    MAX_TICKET_TEMPLATES,
    BranchDetails,
    TicketTemplate,
    clean_bank_account,
    clean_branch_details,
    clean_ticket_order_type,
)
from connect.modules.tenants.domain.branch_tree import BranchLink, TreeNode, check_link, tree
from connect.modules.tenants.domain.invitation import is_administrator
from connect.modules.tenants.domain.membership import MembershipRole
from connect.modules.tenants.domain.onboarding import (
    Checklist,
    Feature,
    HealthcareFacts,
    HealthcareSetup,
    OnboardingFacts,
    Readiness,
    SetupCounts,
    build_checklist,
    build_healthcare,
    feature_readiness,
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
    clean_contact_email,
    clean_contact_phone,
    clean_legal_name,
    clean_npi,
    clean_ptan,
    clean_tax_id,
    clean_taxonomy_code,
    clean_time_zone,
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
    phone: str = ""
    fax: str = ""
    email: str = ""


@dataclass(frozen=True, slots=True)
class BranchInput:
    name: str
    address: Address
    phone: str
    npi: str
    # None keeps the tax id the branch has: the browser never holds it in full. Empty
    # removes it.
    tax_id: str | None = None
    ptan: str = ""
    taxonomy_code: str = ""
    time_zone: str = ""
    default_billing: bool = False
    # None keeps what the branch has. The delivery ticket templates are kept either way:
    # they change through their own use cases.
    details: BranchDetails | None = None
    # Like the tax id: None keeps it, empty removes it.
    bank_account: str | None = None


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
        links: BranchLinkStore | None = None,
        healthcare: HealthcareSetupSource | None = None,
    ) -> None:
        self._tenants = tenants
        self._links = links
        self._healthcare = healthcare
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
            branch_count=sum(1 for item in await self._branches.list(tenant_id) if item.active),
            member_count=len(await self._members.list(tenant_id)),
            invitation_count=len(await self._invitations.list(tenant_id)),
            skipped=await self._skips.list(tenant_id),
        )
        return tenant, build_checklist(facts)

    # ---- Healthcare Core readiness (beside the checklist; medical organizations only) ----

    async def healthcare_facts(self, tenant_id: UUID, *, medical: bool) -> HealthcareFacts:
        """What readiness is computed from. Outside healthcare nothing is read from the
        other modules."""
        if not medical:
            return HealthcareFacts(
                medical=False,
                counts=SetupCounts(),
                users_done=True,
                branch_count=0,
                branch_with_npi=False,
                billing_branch_ready=False,
            )
        branches = [item for item in await self._branches.list(tenant_id) if item.active]
        billing = next((item for item in branches if item.default_billing), None)
        skipped = await self._skips.list(tenant_id)
        users_done = (
            "users" in skipped
            or len(await self._members.list(tenant_id)) > 1
            or len(await self._invitations.list(tenant_id)) > 0
        )
        counts = await self._healthcare.counts(tenant_id) if self._healthcare else SetupCounts()
        return HealthcareFacts(
            medical=True,
            counts=counts,
            users_done=users_done,
            branch_count=len(branches),
            branch_with_npi=any(item.npi for item in branches),
            billing_branch_ready=billing is not None and bool(billing.npi and billing.tax_id),
        )

    async def healthcare(self, actor: Actor, tenant_id: UUID) -> HealthcareSetup:
        """The Healthcare Core sections, what to set up next and each feature's readiness.
        Empty for a business outside healthcare."""
        actor.require_member()
        tenant = await self._tenant(tenant_id)
        medical = is_medical(tenant.organization_type)
        return build_healthcare(await self.healthcare_facts(tenant_id, medical=medical))

    async def readiness(self, actor: Actor, tenant_id: UUID, feature: Feature) -> Readiness:
        actor.require_member()
        tenant = await self._tenant(tenant_id)
        return await self.readiness_of(
            tenant_id, feature, medical=is_medical(tenant.organization_type)
        )

    async def readiness_of(self, tenant_id: UUID, feature: Feature, *, medical: bool) -> Readiness:
        """For code, not a person: whether a feature has its setup, so a check can say
        "setup missing" before a real transaction. Nothing is ever missing outside
        healthcare."""
        return feature_readiness(await self.healthcare_facts(tenant_id, medical=medical), feature)

    # ---- parent and child branches ---------------------------------------------------------

    async def branch_tree(
        self, actor: Actor, tenant_id: UUID, *, on: date | None = None
    ) -> list[TreeNode]:
        """Every branch in tree order on a day (today when none is given)."""
        actor.require_member()
        day = on or self._clock().date()
        branches = await self._branches.list(tenant_id)
        links = await self._links.links(tenant_id) if self._links else []
        return tree(((b.id, b.name, b.active) for b in branches), links, day)

    async def set_branch_parent(
        self,
        actor: Actor,
        tenant_id: UUID,
        branch_id: UUID,
        *,
        parent_id: UUID | None,
        starts_on: date | None = None,
        ends_on: date | None = None,
    ) -> Branch:
        """Put a branch under a parent for roll-up reports, or make it a top branch (no
        parent). A link that would make a loop is refused. It shares nothing else: each
        branch keeps its own billing identity and contracts."""
        actor.require_administrator()
        if self._links is None:
            raise ConflictError("branch parents are not set up")
        existing = await self._existing_branch(tenant_id, branch_id)
        branches = await self._branches.list(tenant_id)
        link = BranchLink(branch_id, parent_id, starts_on, ends_on)
        if parent_id is not None:
            parent = next((item for item in branches if item.id == parent_id), None)
            if parent is not None and not parent.active and parent_id != existing.parent_branch_id:
                raise ConflictError("reactivate the parent branch before putting branches under it")
        check_link(link, await self._links.links(tenant_id), (item.id for item in branches))
        now = self._clock()
        if not await self._links.set_link(tenant_id, link, now=now):
            raise NotFoundError("branch not found")
        return replace(
            existing,
            parent_branch_id=parent_id,
            parent_from=starts_on if parent_id else None,
            parent_until=ends_on if parent_id else None,
            updated_at=now,
        )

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
            phone=clean_contact_phone(data.phone, "the company phone"),
            fax=clean_contact_phone(data.fax, "the company fax"),
            email=clean_contact_email(data.email),
            medical=medical,
        )
        await self._profiles.save(profile, updated_by=actor.user_id, now=now)
        return profile

    async def branches(self, actor: Actor, tenant_id: UUID) -> list[Branch]:
        actor.require_member()
        return await self._branches.list(tenant_id)

    async def add_branch(
        self, actor: Actor, tenant_id: UUID, data: BranchInput, *, legacy_id: str | None = None
    ) -> Branch:
        actor.require_administrator()
        await self._tenant(tenant_id)
        now = self._clock()
        branch = _branch(
            data,
            id=new_id(),
            tenant_id=tenant_id,
            tax_id=data.tax_id or "",
            bank_account=data.bank_account or "",
            details=data.details or BranchDetails(),
            created_at=now,
            updated_at=now,
            legacy_id=legacy_id or None,
            source="legacy" if legacy_id else None,
        )
        await self._make_default(branch)
        await self._branches.add(branch)
        await self._skips.remove(tenant_id, "branches")
        return branch

    async def update_branch(
        self, actor: Actor, tenant_id: UUID, branch_id: UUID, data: BranchInput
    ) -> Branch:
        actor.require_administrator()
        existing = await self._existing_branch(tenant_id, branch_id)
        branch = _branch(
            data,
            id=existing.id,
            tenant_id=tenant_id,
            tax_id=existing.tax_id if data.tax_id is None else data.tax_id,
            bank_account=existing.bank_account if data.bank_account is None else data.bank_account,
            details=replace(
                data.details or existing.details or BranchDetails(),
                ticket_templates=(existing.details or BranchDetails()).ticket_templates,
            ),
            created_at=existing.created_at,
            updated_at=self._clock(),
            active=existing.active,
            legacy_id=existing.legacy_id,
            source=existing.source,
        )
        # The parent link changes only through `set_branch_parent`.
        branch = replace(
            branch,
            parent_branch_id=existing.parent_branch_id,
            parent_from=existing.parent_from,
            parent_until=existing.parent_until,
        )
        if branch.default_billing and not branch.active:
            raise ConflictError("reactivate the branch before making it the default for billing")
        await self._make_default(branch)
        await self._branches.update(branch)
        return branch

    async def set_branch_active(
        self, actor: Actor, tenant_id: UUID, branch_id: UUID, active: bool
    ) -> Branch:
        """A branch records may point at is deactivated instead of deleted. The default
        branch for billing stays active until another branch is the default."""
        actor.require_administrator()
        existing = await self._existing_branch(tenant_id, branch_id)
        if not active and existing.default_billing:
            raise ConflictError(
                "this branch is the default for billing; make another branch the default first"
            )
        branch = replace(existing, active=active, updated_at=self._clock())
        await self._branches.update(branch)
        return branch

    async def delete_branch(self, actor: Actor, tenant_id: UUID, branch_id: UUID) -> None:
        """No record points at a branch yet, so a branch may still be deleted."""
        actor.require_administrator()
        if not await self._branches.delete(tenant_id, branch_id):
            raise NotFoundError("branch not found")

    async def _existing_branch(self, tenant_id: UUID, branch_id: UUID) -> Branch:
        existing = await self._branches.get(tenant_id, branch_id)
        if existing is None:
            raise NotFoundError("branch not found")
        return existing

    async def _make_default(self, branch: Branch) -> None:
        """At most one branch is the default for billing: choosing one clears the other.
        The database refuses two as well."""
        if branch.default_billing:
            await self._branches.clear_default_billing(branch.tenant_id, keep=branch.id)
        # The same for the default branch and the default NPI, kept in the details.
        details = branch.details or BranchDetails()
        if not (details.default_branch or details.default_npi):
            return
        for other in await self._branches.list(branch.tenant_id):
            if other.id == branch.id or other.details is None:
                continue
            cleared = replace(
                other.details,
                default_branch=other.details.default_branch and not details.default_branch,
                default_npi=other.details.default_npi and not details.default_npi,
            )
            if cleared != other.details:
                await self._branches.update(replace(other, details=cleared))

    async def add_ticket_template(
        self, actor: Actor, tenant_id: UUID, branch_id: UUID, *, order_type: str
    ) -> Branch:
        """The branch prints its delivery tickets with the organization's form wording for
        this order type (empty: the wording for every type)."""
        actor.require_administrator()
        existing = await self._existing_branch(tenant_id, branch_id)
        details = existing.details or BranchDetails()
        code = clean_ticket_order_type(order_type)
        if any(item.active and item.order_type == code for item in details.ticket_templates):
            raise ConflictError("the branch already has this delivery ticket template")
        if len(details.ticket_templates) >= MAX_TICKET_TEMPLATES:
            raise ConflictError(
                f"a branch has at most {MAX_TICKET_TEMPLATES} delivery ticket templates"
            )
        now = self._clock()
        entry = TicketTemplate(
            id=new_id(), order_type=code, created_at=now, created_by=actor.user_id
        )
        branch = replace(
            existing,
            details=replace(details, ticket_templates=(*details.ticket_templates, entry)),
            updated_at=now,
        )
        await self._branches.update(branch)
        return branch

    async def set_ticket_template_active(
        self, actor: Actor, tenant_id: UUID, branch_id: UUID, template_id: UUID, active: bool
    ) -> Branch:
        actor.require_administrator()
        existing = await self._existing_branch(tenant_id, branch_id)
        details = existing.details or BranchDetails()
        if not any(item.id == template_id for item in details.ticket_templates):
            raise NotFoundError("delivery ticket template not found")
        templates = tuple(
            replace(item, active=active) if item.id == template_id else item
            for item in details.ticket_templates
        )
        branch = replace(
            existing,
            details=replace(details, ticket_templates=templates),
            updated_at=self._clock(),
        )
        await self._branches.update(branch)
        return branch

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


def _branch(
    data: BranchInput,
    *,
    id: UUID,
    tenant_id: UUID,
    tax_id: str,
    created_at: datetime,
    updated_at: datetime,
    bank_account: str = "",
    details: BranchDetails | None = None,
    active: bool = True,
    legacy_id: str | None = None,
    source: str | None = None,
) -> Branch:
    """A branch as an administrator saved it, every field checked. The billing identity
    is optional: a client that does not bill insurance leaves it empty."""
    return Branch(
        id=id,
        tenant_id=tenant_id,
        name=clean_branch_name(data.name),
        address=clean_address(data.address),
        phone=clean_branch_phone(data.phone),
        npi=clean_npi(data.npi),
        created_at=created_at,
        updated_at=updated_at,
        tax_id=clean_tax_id(tax_id),
        ptan=clean_ptan(data.ptan),
        taxonomy_code=clean_taxonomy_code(data.taxonomy_code),
        time_zone=clean_time_zone(data.time_zone),
        default_billing=data.default_billing,
        active=active,
        legacy_id=legacy_id,
        source=source,
        bank_account=clean_bank_account(bank_account),
        details=clean_branch_details(details or BranchDetails()),
    )
