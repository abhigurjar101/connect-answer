"""Routes a tenant's own people use to set the organization up and manage who belongs.

Every route takes the tenant from the path and runs through `get_setup_handlers`, which
checks the caller belongs to it. Changes need a tenant administrator; the use cases
enforce that.
"""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.tenants.api.readiness_schemas import (
    BranchParentBody,
    BranchTreeNodeResponse,
    HealthcareSetupResponse,
    ReadinessResponse,
)
from connect.modules.tenants.api.setup_dependencies import SetupHandlers, get_setup_handlers
from connect.modules.tenants.api.setup_schemas import (
    BranchBody,
    BranchChoicesResponse,
    BranchResponse,
    InvitationResponse,
    InviteBody,
    MemberResponse,
    OnboardingResponse,
    PeopleResponse,
    PermissionLevelBody,
    PersonAccessResponse,
    ProfileBody,
    ProfileResponse,
    RoleBody,
    StaffProfileChoicesResponse,
    StaffProfileModel,
    TicketTemplateBody,
)
from connect.modules.tenants.application.people import MAX_BULK_INVITES
from connect.modules.tenants.application.permissions import PersonAccess
from connect.modules.tenants.domain.invitation import is_administrator
from connect.modules.tenants.domain.modules import CATALOG
from connect.modules.tenants.domain.onboarding import parse_feature
from connect.modules.tenants.domain.staff_profile import clean_staff_profile
from connect.platform.auth.permissions import needs
from connect.platform.common.time import utcnow
from connect.platform.security.catalog import ORGANIZATION_PEOPLE, ORGANIZATION_SETUP, Level

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["tenant setup"])

# What each route needs from the permission catalog (D35). The defaults give members read
# on setup and nothing on people, as the use cases already did.
SEE_SETUP = needs(ORGANIZATION_SETUP, Level.READ, staff=True)
CHANGE_SETUP = needs(ORGANIZATION_SETUP, Level.WRITE, staff=True)
SEE_PEOPLE = needs(ORGANIZATION_PEOPLE, Level.READ, staff=True)
CHANGE_PEOPLE = needs(ORGANIZATION_PEOPLE, Level.WRITE, staff=True)

Handlers = Annotated[SetupHandlers, Depends(get_setup_handlers)]


async def _onboarding(handlers: SetupHandlers) -> OnboardingResponse:
    tenant, checklist = await handlers.setup.checklist(handlers.actor, handlers.tenant_id)
    role = handlers.actor.role
    return OnboardingResponse.of(
        tenant,
        checklist,
        role=role or "staff",
        can_manage=handlers.actor.is_staff or (role is not None and is_administrator(role)),
    )


async def _people(handlers: SetupHandlers) -> PeopleResponse:
    now = utcnow()
    names = await handlers.people.role_names()
    return PeopleResponse(
        members=[
            MemberResponse.of(item, you=handlers.actor.user_id)
            for item in await handlers.people.members(handlers.actor, handlers.tenant_id)
        ],
        invitations=[
            InvitationResponse.of(item, now=now, names=names)
            for item in await handlers.people.invitations(handlers.actor, handlers.tenant_id)
            if item.accepted_at is None and item.revoked_at is None
        ],
    )


class TenantModuleResponse(BaseModel):
    key: str
    name: str
    description: str
    enabled: bool


@router.get("/modules", **SEE_SETUP)
async def modules(handlers: Handlers) -> list[TenantModuleResponse]:
    """Every module, and whether this organization has it. Staff decide that."""
    enabled = await handlers.modules.enabled(handlers.tenant_id)
    return [
        TenantModuleResponse(
            key=item.key, name=item.name, description=item.description, enabled=item.key in enabled
        )
        for item in CATALOG
    ]


@router.get("/onboarding", **SEE_SETUP)
async def onboarding(handlers: Handlers) -> OnboardingResponse:
    return await _onboarding(handlers)


@router.get("/onboarding/healthcare", **SEE_SETUP)
async def healthcare_readiness(handlers: Handlers) -> HealthcareSetupResponse:
    """Healthcare Core readiness, beside the checklist: order types, doctors, payers, fee
    schedules and code catalogs, what to set up next, and each feature's readiness. Empty
    for a business outside healthcare; never counted in the checklist or go-live."""
    return HealthcareSetupResponse.of(
        await handlers.setup.healthcare(handlers.actor, handlers.tenant_id)
    )


@router.get("/readiness/{feature}", **SEE_SETUP)
async def feature_readiness(feature: str, handlers: Handlers) -> ReadinessResponse:
    """Whether intake, orders, billing or eligibility has the setup it needs, and what is
    missing with where to set it up."""
    return ReadinessResponse.of(
        await handlers.setup.readiness(handlers.actor, handlers.tenant_id, parse_feature(feature))
    )


@router.get("/branch-tree", **SEE_SETUP)
async def branch_tree(handlers: Handlers, on: date | None = None) -> list[BranchTreeNodeResponse]:
    """Every branch in tree order, by the parent links that apply on the day (today)."""
    return [
        BranchTreeNodeResponse.of(node)
        for node in await handlers.setup.branch_tree(handlers.actor, handlers.tenant_id, on=on)
    ]


@router.put("/branches/{branch_id}/parent", **CHANGE_SETUP)
async def set_branch_parent(
    branch_id: UUID, body: BranchParentBody, handlers: Handlers
) -> BranchResponse:
    """Put the branch under a parent for roll-up reports, or make it a top branch. A link
    that would make a loop is refused."""
    return BranchResponse.of(
        await handlers.setup.set_branch_parent(
            handlers.actor,
            handlers.tenant_id,
            branch_id,
            parent_id=body.parent_branch_id,
            starts_on=body.starts_on,
            ends_on=body.ends_on,
        )
    )


@router.post("/onboarding/sections/{section}/skip", **CHANGE_SETUP)
async def skip_section(section: str, handlers: Handlers) -> OnboardingResponse:
    await handlers.setup.skip(handlers.actor, handlers.tenant_id, section)
    return await _onboarding(handlers)


@router.post("/go-live-request", **CHANGE_SETUP)
async def request_go_live(handlers: Handlers) -> OnboardingResponse:
    """Ask staff to approve the organization. It does not activate it."""
    await handlers.setup.request_go_live(handlers.actor, handlers.tenant_id)
    return await _onboarding(handlers)


@router.get("/profile", **SEE_SETUP)
async def get_profile(handlers: Handlers) -> ProfileResponse:
    return ProfileResponse.of(await handlers.setup.profile(handlers.actor, handlers.tenant_id))


@router.put("/profile", **CHANGE_SETUP)
async def save_profile(body: ProfileBody, handlers: Handlers) -> ProfileResponse:
    """Saves a draft. Empty fields are allowed; a filled field must be valid."""
    saved = await handlers.setup.save_profile(handlers.actor, handlers.tenant_id, body.to_input())
    return ProfileResponse.of(saved)


@router.get("/branch-choices", **SEE_SETUP)
async def branch_choices() -> BranchChoicesResponse:
    """The codes a branch's details take: tax id types, contact methods, facility contract
    types and payment providers."""
    return BranchChoicesResponse.build()


@router.post("/branches/{branch_id}/ticket-templates", **CHANGE_SETUP)
async def add_branch_ticket_template(
    branch_id: UUID, body: TicketTemplateBody, handlers: Handlers
) -> BranchResponse:
    """The branch prints its delivery tickets with the organization's form wording for this
    order type (empty: the wording for every type)."""
    return BranchResponse.of(
        await handlers.setup.add_ticket_template(
            handlers.actor, handlers.tenant_id, branch_id, order_type=body.order_type
        )
    )


@router.post("/branches/{branch_id}/ticket-templates/{template_id}/deactivate", **CHANGE_SETUP)
async def deactivate_branch_ticket_template(
    branch_id: UUID, template_id: UUID, handlers: Handlers
) -> BranchResponse:
    return BranchResponse.of(
        await handlers.setup.set_ticket_template_active(
            handlers.actor, handlers.tenant_id, branch_id, template_id, False
        )
    )


@router.post("/branches/{branch_id}/ticket-templates/{template_id}/reactivate", **CHANGE_SETUP)
async def reactivate_branch_ticket_template(
    branch_id: UUID, template_id: UUID, handlers: Handlers
) -> BranchResponse:
    return BranchResponse.of(
        await handlers.setup.set_ticket_template_active(
            handlers.actor, handlers.tenant_id, branch_id, template_id, True
        )
    )


@router.get("/branches", **SEE_SETUP)
async def list_branches(handlers: Handlers) -> list[BranchResponse]:
    return [
        BranchResponse.of(item)
        for item in await handlers.setup.branches(handlers.actor, handlers.tenant_id)
    ]


@router.post("/branches", status_code=201, **CHANGE_SETUP)
async def add_branch(body: BranchBody, handlers: Handlers) -> BranchResponse:
    return BranchResponse.of(
        await handlers.setup.add_branch(handlers.actor, handlers.tenant_id, body.to_input())
    )


@router.put("/branches/{branch_id}", **CHANGE_SETUP)
async def update_branch(branch_id: UUID, body: BranchBody, handlers: Handlers) -> BranchResponse:
    return BranchResponse.of(
        await handlers.setup.update_branch(
            handlers.actor, handlers.tenant_id, branch_id, body.to_input()
        )
    )


@router.post("/branches/{branch_id}/deactivate", **CHANGE_SETUP)
async def deactivate_branch(branch_id: UUID, handlers: Handlers) -> BranchResponse:
    """Keep the branch for the records that point at it, but stop offering it."""
    return BranchResponse.of(
        await handlers.setup.set_branch_active(handlers.actor, handlers.tenant_id, branch_id, False)
    )


@router.post("/branches/{branch_id}/reactivate", **CHANGE_SETUP)
async def reactivate_branch(branch_id: UUID, handlers: Handlers) -> BranchResponse:
    return BranchResponse.of(
        await handlers.setup.set_branch_active(handlers.actor, handlers.tenant_id, branch_id, True)
    )


@router.delete("/branches/{branch_id}", status_code=204, **CHANGE_SETUP)
async def delete_branch(branch_id: UUID, handlers: Handlers) -> None:
    await handlers.setup.delete_branch(handlers.actor, handlers.tenant_id, branch_id)


@router.get("/people", **SEE_PEOPLE)
async def people(handlers: Handlers) -> PeopleResponse:
    return await _people(handlers)


@router.post("/invitations", status_code=201, **CHANGE_PEOPLE)
async def invite(body: InviteBody, handlers: Handlers) -> PeopleResponse:
    # Checked before inviting, so a wrong value sends no invitation.
    profile = None if body.profile is None else clean_staff_profile(body.profile.to_domain())
    invitation = await handlers.people.invite(
        handlers.actor, handlers.tenant_id, email=body.email, role=body.role
    )
    if profile is not None:
        await handlers.staff_profiles.save_for_email(
            handlers.actor, handlers.tenant_id, invitation.email, profile
        )
    return await _people(handlers)


@router.get("/staff-profile-choices", **SEE_PEOPLE)
async def staff_profile_choices() -> StaffProfileChoicesResponse:
    """The codes a work profile takes: user, booking, team and technician types, skill sets
    and order group types."""
    return StaffProfileChoicesResponse.build()


@router.get("/members/{user_id}/profile", **SEE_PEOPLE)
async def get_member_profile(user_id: UUID, handlers: Handlers) -> StaffProfileModel:
    """The person's work profile; empty values when none was kept."""
    return StaffProfileModel.of(
        await handlers.staff_profiles.of_member(handlers.actor, handlers.tenant_id, user_id)
    )


@router.put("/members/{user_id}/profile", **CHANGE_PEOPLE)
async def save_member_profile(
    user_id: UUID, body: StaffProfileModel, handlers: Handlers
) -> StaffProfileModel:
    return StaffProfileModel.of(
        await handlers.staff_profiles.save_for_member(
            handlers.actor, handlers.tenant_id, user_id, body.to_domain()
        )
    )


class BulkInviteRow(BaseModel):
    email: str = Field(max_length=254)
    role: str = Field(default="member", max_length=32)


class BulkInviteBody(BaseModel):
    """The rows of a spreadsheet (CSV) the page read: an email and a role code each."""

    rows: list[BulkInviteRow] = Field(min_length=1, max_length=MAX_BULK_INVITES)


class BulkInviteResultModel(BaseModel):
    email: str
    role: str
    outcome: Literal["invited", "skipped", "failed"]
    message: str


class BulkInviteResponse(BaseModel):
    results: list[BulkInviteResultModel]
    people: PeopleResponse


@router.post("/invitations/bulk", **CHANGE_PEOPLE)
async def invite_many(body: BulkInviteBody, handlers: Handlers) -> BulkInviteResponse:
    """Invite everyone in a spreadsheet at once. Each row is invited as one invitation would
    be; a row that cannot be is reported and skipped. Each person chooses their own
    password from the emailed link."""
    results = await handlers.people.invite_many(
        handlers.actor, handlers.tenant_id, [(row.email, row.role) for row in body.rows]
    )
    return BulkInviteResponse(
        results=[
            BulkInviteResultModel(
                email=item.email, role=item.role, outcome=item.outcome, message=item.message
            )
            for item in results
        ],
        people=await _people(handlers),
    )


@router.post("/invitations/{invitation_id}/resend", **CHANGE_PEOPLE)
async def resend_invitation(invitation_id: UUID, handlers: Handlers) -> PeopleResponse:
    await handlers.people.resend(handlers.actor, handlers.tenant_id, invitation_id)
    return await _people(handlers)


@router.delete("/invitations/{invitation_id}", **CHANGE_PEOPLE)
async def revoke_invitation(invitation_id: UUID, handlers: Handlers) -> PeopleResponse:
    await handlers.people.revoke(handlers.actor, handlers.tenant_id, invitation_id)
    return await _people(handlers)


@router.put("/members/{user_id}", **CHANGE_PEOPLE)
async def change_member_role(user_id: UUID, body: RoleBody, handlers: Handlers) -> PeopleResponse:
    await handlers.people.change_role(handlers.actor, handlers.tenant_id, user_id, body.role)
    return await _people(handlers)


@router.delete("/members/{user_id}", **CHANGE_PEOPLE)
async def remove_member(user_id: UUID, handlers: Handlers) -> PeopleResponse:
    await handlers.people.remove(handlers.actor, handlers.tenant_id, user_id)
    return await _people(handlers)


async def _access(handlers: SetupHandlers, access: PersonAccess) -> PersonAccessResponse:
    members = await handlers.people.members(handlers.actor, handlers.tenant_id)
    person = next((item for item in members if item.user_id == access.user_id), None)
    return PersonAccessResponse.of(
        access,
        email=person.email if person else "",
        full_name=person.full_name if person else "",
        role_label=person.role_label if person else "",
    )


@router.get("/members/{user_id}/permissions", **SEE_PEOPLE)
async def member_permissions(user_id: UUID, handlers: Handlers) -> PersonAccessResponse:
    """What the person may do: from their role, set on them, and the result (deny wins)."""
    return await _access(
        handlers, await handlers.permissions.view(handlers.actor, handlers.tenant_id, user_id)
    )


@router.put("/members/{user_id}/permissions/{code}", **CHANGE_PEOPLE)
async def set_member_permission(
    user_id: UUID, code: str, body: PermissionLevelBody, handlers: Handlers
) -> PersonAccessResponse:
    """Set a level on the person that differs from their role."""
    level = Level[body.level.upper()]
    return await _access(
        handlers,
        await handlers.permissions.set(handlers.actor, handlers.tenant_id, user_id, code, level),
    )


@router.delete("/members/{user_id}/permissions/{code}", **CHANGE_PEOPLE)
async def clear_member_permission(
    user_id: UUID, code: str, handlers: Handlers
) -> PersonAccessResponse:
    """Follow the role again for this permission."""
    return await _access(
        handlers,
        await handlers.permissions.set(handlers.actor, handlers.tenant_id, user_id, code, None),
    )
