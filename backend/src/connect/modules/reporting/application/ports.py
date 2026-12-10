"""What the reporting use cases need: the reports the modules define, and storage for
saved views and dashboards.

The host gathers each module's report definitions into a `ReportCatalog` bound to the
tenant's session; the query functions are the owner modules' own. Reporting imports no
other module.
"""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol
from uuid import UUID

from connect.modules.reporting.domain.reports import Dashboard, ReportDefinition, SavedView

ViewSort = Literal["name", "-name", "updated_at", "-updated_at"]


class ReportCatalog(Protocol):
    def reports(self) -> Sequence[ReportDefinition]: ...


@dataclass(frozen=True, slots=True)
class ViewQuery:
    q: str = ""
    """Matches the name."""
    report_id: str | None = None
    updated_from: date | None = None
    updated_to: date | None = None
    sort: ViewSort = "name"
    limit: int = 50
    offset: int = 0


class ReportingStore(Protocol):
    async def add_view(self, view: SavedView) -> None:
        """A second view of one name for one person is refused (`ConflictError`)."""
        ...

    async def get_view(self, tenant_id: UUID, view_id: UUID) -> SavedView | None: ...

    async def save_view(self, view: SavedView) -> None: ...

    async def remove_view(self, tenant_id: UUID, view_id: UUID) -> None: ...

    async def views(
        self, tenant_id: UUID, user_id: UUID, query: ViewQuery
    ) -> tuple[builtins.list[SavedView], int]: ...

    async def add_dashboard(self, dashboard: Dashboard) -> None: ...

    async def get_dashboard(self, tenant_id: UUID, dashboard_id: UUID) -> Dashboard | None: ...

    async def save_dashboard(self, dashboard: Dashboard) -> None: ...

    async def remove_dashboard(self, tenant_id: UUID, dashboard_id: UUID) -> None: ...

    async def dashboards(
        self, tenant_id: UUID, user_id: UUID, query: ViewQuery
    ) -> tuple[builtins.list[Dashboard], int]:
        """The person's own and the shared ones."""
        ...


@dataclass(frozen=True, slots=True)
class TrendPoint:
    """One counter bucket's number on one day (final parity: trends)."""

    report_id: str
    day: date
    bucket: str
    value: int


class TrendStore(Protocol):
    async def keep(self, tenant_id: UUID, points: Sequence[TrendPoint]) -> None:
        """Keeps the day's points; a second run the same day replaces them."""
        ...

    async def series(
        self, tenant_id: UUID, report_id: str, since: date
    ) -> builtins.list[TrendPoint]: ...
