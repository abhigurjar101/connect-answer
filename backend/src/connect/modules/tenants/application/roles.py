"""Staff look up who holds which role in which tenant. Read only."""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.tenants.application.staff import MAX_PAGE_SIZE, StaffActor
from connect.modules.tenants.domain.membership import MembershipRole, parse_role
from connect.platform.tenancy.directory import PeopleDirectory


@dataclass(frozen=True, slots=True)
class MemberRecord:
    tenant_id: UUID
    tenant_name: str
    tenant_code: str
    user_id: UUID
    role: MembershipRole
    joined_at: datetime


@dataclass(frozen=True, slots=True)
class MemberRow:
    record: MemberRecord
    email: str
    full_name: str


@dataclass(frozen=True, slots=True)
class MemberPage:
    items: list[MemberRow]
    total: int


class MembershipRegister(Protocol):
    async def list(
        self, *, role: MembershipRole | None, limit: int, offset: int
    ) -> list[MemberRecord]: ...

    async def count(self, *, role: MembershipRole | None) -> int: ...


class RoleDirectory:
    def __init__(self, *, memberships: MembershipRegister, people: PeopleDirectory) -> None:
        self._memberships = memberships
        self._people = people

    async def members(
        self, actor: StaffActor, *, role: str | None, limit: int, offset: int
    ) -> MemberPage:
        """One page of everyone who belongs to a tenant, with the role they hold."""
        actor.require("tenants.read")
        wanted = parse_role(role) if role else None
        records = await self._memberships.list(
            role=wanted, limit=min(max(limit, 1), MAX_PAGE_SIZE), offset=max(offset, 0)
        )
        people = await self._people.describe([item.user_id for item in records])
        rows: list[MemberRow] = []
        for item in records:
            person = people.get(item.user_id)
            rows.append(
                MemberRow(
                    record=item,
                    email=person.email if person else "",
                    full_name=person.full_name if person else "",
                )
            )
        return MemberPage(items=rows, total=await self._memberships.count(role=wanted))
