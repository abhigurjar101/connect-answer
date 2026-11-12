"""Membership of a person in a tenant."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.tenants.domain.tenant import TenantId
from connect.platform.common.errors import ValidationError
from connect.platform.common.ids import new_id

MembershipRole = Literal["owner", "admin", "member"]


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
    if role == "owner":
        return "owner"
    if role == "admin":
        return "admin"
    if role == "member":
        return "member"
    raise ValidationError("role must be owner, admin, or member")
