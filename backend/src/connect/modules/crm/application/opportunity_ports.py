"""What the opportunity, task comment, check-in and map use cases need kept."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from connect.modules.crm.domain.accounts import DirectoryKind
from connect.modules.crm.domain.opportunities import (
    Approval,
    CheckIn,
    Opportunity,
    OpportunityChange,
    Place,
    Stage,
    TaskComment,
)


@dataclass(frozen=True, slots=True)
class OpportunityQuery:
    account_id: UUID | None = None
    stage: str = ""
    approval: Approval | None = None
    open_only: bool = False
    owners: tuple[UUID, ...] | None = None
    """Team scope: only opportunities these people own; None is everyone's."""
    q: str = ""
    limit: int = 50
    offset: int = 0


class OpportunityStore(Protocol):
    async def stages(self, tenant_id: UUID) -> tuple[Stage, ...]:
        """The organization's own list, or an empty tuple when it never set one."""
        ...

    async def save_stages(self, tenant_id: UUID, stages: Sequence[Stage]) -> None: ...

    async def opportunities(
        self, tenant_id: UUID, query: OpportunityQuery
    ) -> tuple[list[Opportunity], int]: ...

    async def get(self, tenant_id: UUID, opportunity_id: UUID) -> Opportunity | None: ...

    async def lock(self, tenant_id: UUID, opportunity_id: UUID) -> Opportunity | None: ...

    async def add(self, opportunity: Opportunity) -> None: ...

    async def save(self, opportunity: Opportunity) -> None: ...

    async def add_change(self, change: OpportunityChange) -> None: ...

    async def changes(self, tenant_id: UUID, opportunity_id: UUID) -> list[OpportunityChange]: ...

    async def add_comment(self, comment: TaskComment) -> None: ...

    async def comments(self, tenant_id: UUID, task_id: UUID) -> list[TaskComment]: ...

    async def add_check_in(self, check_in: CheckIn) -> None: ...

    async def check_ins(self, tenant_id: UUID, plan_id: UUID) -> list[CheckIn]: ...

    async def place(self, tenant_id: UUID, account_id: UUID) -> Place | None: ...

    async def save_place(self, place: Place) -> None: ...

    async def places(self, tenant_id: UUID, account_ids: Sequence[UUID]) -> list[Place]: ...


class Locator(Protocol):
    """Finds an account's directory record's address on the map (the maps provider, behind
    a port). None when it has no address or the address cannot be found."""

    async def locate(
        self, tenant_id: UUID, kind: DirectoryKind, directory_id: UUID
    ) -> tuple[float, float, str] | None: ...
