"""What the list checks, the payer prescription rules and the diagnosis mapping need from
outside `rules`, wired in `composition/checks/lists.py`."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from connect.modules.rules.domain.dx_mapping import ArticleCodes


@dataclass(frozen=True, slots=True)
class SwitchState:
    key: str
    on: bool
    updated_at: datetime | None = None
    updated_by: UUID | None = None


class FeatureSwitches(Protocol):
    async def get(self, tenant_id: UUID, key: str) -> SwitchState: ...

    async def save(self, tenant_id: UUID, key: str, on: bool, by: UUID, at: datetime) -> None: ...


@dataclass(frozen=True, slots=True)
class PublishedList:
    """A source's published release in the knowledge library."""

    source: str
    version: str
    effective_from: date | None = None


class PublishedLists(Protocol):
    """The knowledge library's published releases (the platform database)."""

    async def published(self, source: str) -> PublishedList | None: ...

    async def articles(self, hcpcs: Sequence[str]) -> builtins.list[ArticleCodes] | None:
        """The published policy articles that name any of these item codes. None when no
        article release is published."""
        ...


class OpenCases(Protocol):
    """Intake's open cases per payer, for the preview of the payer prescription rules."""

    async def open_by_payer(self, tenant_id: UUID) -> dict[str, int]: ...
