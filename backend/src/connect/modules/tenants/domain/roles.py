"""What each tenant role may do, written out for staff to read.

The use cases enforce these rules with `Actor.require_member` and
`Actor.require_administrator`. This table describes them; it does not grant anything.
Change both together.
"""

from dataclasses import dataclass

from connect.modules.tenants.domain.invitation import ROLE_LABELS, is_administrator
from connect.modules.tenants.domain.membership import MembershipRole


@dataclass(frozen=True, slots=True)
class Capability:
    key: str
    label: str
    # True when only an owner or admin has it.
    administrators_only: bool
    # True when only the owner has it.
    owner_only: bool = False


CAPABILITIES: tuple[Capability, ...] = (
    Capability("setup.read", "See the setup checklist, profile, and branches", False),
    Capability("modules.read", "See which modules the organization has", False),
    Capability("profile.manage", "Edit the organization profile", True),
    Capability("branches.manage", "Add, edit, and remove branches", True),
    Capability("onboarding.manage", "Skip optional setup steps and request go-live", True),
    Capability("people.manage", "See, invite, change the role of, and remove people", True),
    Capability(
        "role.fixed", "Keeps the role: nobody can change it or remove them", True, owner_only=True
    ),
)

ROLE_DESCRIPTIONS: dict[MembershipRole, str] = {
    "owner": "The person who registered the organization. One per organization.",
    "admin": "Runs the organization alongside the owner. Invited by an administrator.",
    "member": "Works in the organization. Cannot change its setup or its people.",
}

TENANT_ROLES: tuple[MembershipRole, ...] = ("owner", "admin", "member")


def capabilities_of(role: MembershipRole) -> frozenset[str]:
    return frozenset(
        item.key
        for item in CAPABILITIES
        if (not item.administrators_only or is_administrator(role))
        and (not item.owner_only or role == "owner")
    )


def role_label(role: str) -> str:
    return ROLE_LABELS.get(role, role)
