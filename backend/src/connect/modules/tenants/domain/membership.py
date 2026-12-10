"""Membership of a person in a tenant."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.tenants.domain.tenant import TenantId
from connect.platform.common.errors import ValidationError
from connect.platform.common.ids import new_id

SystemRole = Literal["owner", "admin", "member"]
# A system role, or one the organization made itself (`custom_` and ten hex digits).
MembershipRole = str

SYSTEM_ROLES: tuple[SystemRole, ...] = ("owner", "admin", "member")
CUSTOM_ROLE_PREFIX = "custom_"
_CUSTOM = re.compile(r"^custom_[0-9a-f]{10}$")


def is_custom_role(role: str) -> bool:
    return bool(_CUSTOM.fullmatch(role))


@dataclass(frozen=True, slots=True)
class Membership:
    id: UUID
    tenant_id: TenantId
    user_id: UUID
    role: MembershipRole
    created_at: datetime

    @classmethod
    def create(
        cls,
        *,
        tenant_id: TenantId,
        user_id: UUID,
        role: str,
        created_at: datetime,
    ) -> Membership:
        return cls(
            id=new_id(),
            tenant_id=tenant_id,
            user_id=user_id,
            role=parse_role(role),
            created_at=created_at,
        )


def parse_role(role: str) -> MembershipRole:
    """A well-formed role code. Whether a custom role exists is asked of the roles store."""
    if role in SYSTEM_ROLES or is_custom_role(role):
        return role
    raise ValidationError("role must be owner, admin, member, or one of your own roles")
