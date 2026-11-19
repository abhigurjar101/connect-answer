"""Routes a tenant's own people use to set the organization up and manage who belongs.

Every route takes the tenant from the path and runs through `get_setup_handlers`, which
checks the caller belongs to it. Changes need a tenant administrator; the use cases
enforce that.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from connect.modules.tenants.api.setup_dependencies import SetupHandlers, get_setup_handlers
from connect.modules.tenants.api.setup_schemas import (
    BranchBody,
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
)
from connect.modules.tenants.application.permissions import PersonAccess
from connect.modules.tenants.domain.invitation import is_administrator
from connect.modules.tenants.domain.modules import CATALOG
from connect.platform.auth.permissions import needs
from connect.platform.common.time import utcnow
from connect.platform.security.catalog import ORGANIZATION_PEOPLE, ORGANIZATION_SETUP, Level

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["tenant setup"])

# What each route needs from the permission catalog (D35). The defaults give members read
# on setup and nothing on people, as the use cases already did.
SEE_SETUP = needs(ORGANIZATION_SETUP, Level.READ)
CHANGE_SETUP = needs(ORGANIZATION_SETUP, Level.WRITE)
SEE_PEOPLE = needs(ORGANIZATION_PEOPLE, Level.READ)
CHANGE_PEOPLE = needs(ORGANIZATION_PEOPLE, Level.WRITE)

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
    return PeopleResponse(
        members=[
            MemberResponse.of(item, you=handlers.actor.user_id)
            for item in await handlers.people.members(handlers.actor, handlers.tenant_id)
        ],
        invitations=[
            InvitationResponse.of(item, now=now)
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


@router.delete("/branches/{branch_id}", status_code=204, **CHANGE_SETUP)
async def delete_branch(branch_id: UUID, handlers: Handlers) -> None:
    await handlers.setup.delete_branch(handlers.actor, handlers.tenant_id, branch_id)


@router.get("/people", **SEE_PEOPLE)
async def people(handlers: Handlers) -> PeopleResponse:
    return await _people(handlers)


@router.post("/invitations", status_code=201, **CHANGE_PEOPLE)
async def invite(body: InviteBody, handlers: Handlers) -> PeopleResponse:
    await handlers.people.invite(
        handlers.actor, handlers.tenant_id, email=body.email, role=body.role
    )
    return await _people(handlers)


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
