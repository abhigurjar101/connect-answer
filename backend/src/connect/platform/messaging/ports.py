"""Messaging ports that do not import SQLAlchemy."""

from collections.abc import Mapping
from datetime import datetime
from typing import Protocol
from uuid import UUID


class OutboxWriter(Protocol):
    """`tenant_id` is None for a platform event that belongs to no tenant."""

    def append(
        self,
        *,
        tenant_id: UUID | None,
        event_type: str,
        payload: Mapping[str, object],
        occurred_at: datetime,
    ) -> UUID: ...
