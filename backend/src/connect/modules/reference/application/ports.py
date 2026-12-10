"""What the reference use cases need from storage."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol
from uuid import UUID

from connect.modules.reference.domain.lists import Option


class ListStore(Protocol):
    """A client's own values. A list with no saved values uses its starting values."""

    async def saved(
        self, tenant_id: UUID, owner: str | None = None
    ) -> dict[tuple[str, str], tuple[Option, ...]]:
        """Every list this client changed, by (owner, key); only one owner's when given."""
        ...

    async def save(
        self, tenant_id: UUID, owner: str, key: str, options: Sequence[Option]
    ) -> None: ...

    async def reset(self, tenant_id: UUID, owner: str, key: str) -> None:
        """Go back to the values the list starts with."""
        ...
