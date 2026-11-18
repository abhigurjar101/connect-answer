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
    ProfileBody,
    ProfileResponse,
    RoleBody,
)
from connect.modules.tenants.domain.invitation import is_administrator
from connect.modules.tenants.domain.modules import CATALOG
from connect.platform.common.time import utcnow

router = APIRouter(prefix="/tenants/{tenant_id}", tags=["tenant setup"])

Handlers = Annotated[SetupHandlers, Depends(get_setup_handlers)]


def _onboarding(handlers: SetupHandlers) -> OnboardingResponse:
    tenant, checklist = handlers.setup.checklist(handlers.actor, handlers.tenant_id)
    role = handlers.actor.role
    return OnboardingResponse.of(
        tenant,
        checklist,
        role=role or "staff",
        can_manage=handlers.actor.is_staff or (role is not None and is_administrator(role)),
    )


def _people(handlers: SetupHandlers) -> PeopleResponse:
    now = utcnow()
    return PeopleResponse(
        members=[
            MemberResponse.of(item, you=handlers.actor.user_id)
            for item in handlers.people.members(handlers.actor, handlers.tenant_id)
        ],
        invitations=[
            InvitationResponse.of(item, now=now)
            for item in handlers.people.invitations(handlers.actor, handlers.tenant_id)
            if item.accepted_at is None and item.revoked_at is None
        ],
    )


class TenantModuleResponse(BaseModel):
    key: str
    name: str
    description: str
    enabled: bool


@router.get("/modules")
def modules(handlers: Handlers) -> list[TenantModuleResponse]:
    """Every module, and whether this organization has it. Staff decide that."""
    enabled = handlers.modules.enabled(handlers.tenant_id)
    return [
        TenantModuleResponse(
            key=item.key, name=item.name, description=item.description, enabled=item.key in enabled
        )
        for item in CATALOG
    ]


@router.get("/onboarding")
def onboarding(handlers: Handlers) -> OnboardingResponse:
    return _onboarding(handlers)


@router.post("/onboarding/sections/{section}/skip")
def skip_section(section: str, handlers: Handlers) -> OnboardingResponse:
    handlers.setup.skip(handlers.actor, handlers.tenant_id, section)
    return _onboarding(handlers)


@router.post("/go-live-request")
def request_go_live(handlers: Handlers) -> OnboardingResponse:
    """Ask staff to approve the organization. It does not activate it."""
    handlers.setup.request_go_live(handlers.actor, handlers.tenant_id)
    return _onboarding(handlers)


@router.get("/profile")
def get_profile(handlers: Handlers) -> ProfileResponse:
    return ProfileResponse.of(handlers.setup.profile(handlers.actor, handlers.tenant_id))


@router.put("/profile")
def save_profile(body: ProfileBody, handlers: Handlers) -> ProfileResponse:
    """Saves a draft. Empty fields are allowed; a filled field must be valid."""
    saved = handlers.setup.save_profile(handlers.actor, handlers.tenant_id, body.to_input())
    return ProfileResponse.of(saved)


@router.get("/branches")
def list_branches(handlers: Handlers) -> list[BranchResponse]:
    return [
        BranchResponse.of(item)
        for item in handlers.setup.branches(handlers.actor, handlers.tenant_id)
    ]


@router.post("/branches", status_code=201)
def add_branch(body: BranchBody, handlers: Handlers) -> BranchResponse:
    return BranchResponse.of(
        handlers.setup.add_branch(handlers.actor, handlers.tenant_id, body.to_input())
    )


@router.put("/branches/{branch_id}")
def update_branch(branch_id: UUID, body: BranchBody, handlers: Handlers) -> BranchResponse:
    return BranchResponse.of(
        handlers.setup.update_branch(handlers.actor, handlers.tenant_id, branch_id, body.to_input())
    )


@router.delete("/branches/{branch_id}", status_code=204)
def delete_branch(branch_id: UUID, handlers: Handlers) -> None:
    handlers.setup.delete_branch(handlers.actor, handlers.tenant_id, branch_id)


@router.get("/people")
def people(handlers: Handlers) -> PeopleResponse:
    return _people(handlers)


@router.post("/invitations", status_code=201)
def invite(body: InviteBody, handlers: Handlers) -> PeopleResponse:
    handlers.people.invite(handlers.actor, handlers.tenant_id, email=body.email, role=body.role)
    return _people(handlers)


@router.post("/invitations/{invitation_id}/resend")
def resend_invitation(invitation_id: UUID, handlers: Handlers) -> PeopleResponse:
    handlers.people.resend(handlers.actor, handlers.tenant_id, invitation_id)
    return _people(handlers)


@router.delete("/invitations/{invitation_id}")
def revoke_invitation(invitation_id: UUID, handlers: Handlers) -> PeopleResponse:
    handlers.people.revoke(handlers.actor, handlers.tenant_id, invitation_id)
    return _people(handlers)


@router.put("/members/{user_id}")
def change_member_role(user_id: UUID, body: RoleBody, handlers: Handlers) -> PeopleResponse:
    handlers.people.change_role(handlers.actor, handlers.tenant_id, user_id, body.role)
    return _people(handlers)


@router.delete("/members/{user_id}")
def remove_member(user_id: UUID, handlers: Handlers) -> PeopleResponse:
    handlers.people.remove(handlers.actor, handlers.tenant_id, user_id)
    return _people(handlers)
