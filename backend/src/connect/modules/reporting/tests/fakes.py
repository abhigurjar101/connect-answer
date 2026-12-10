"""In-memory stand-ins for reporting's store and a catalog of invented reports."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from uuid import UUID

from connect.modules.reporting.application.ports import ViewQuery
from connect.modules.reporting.domain.reports import (
    Column,
    Counter,
    Dashboard,
    Param,
    Params,
    ReportDefinition,
    Row,
    SavedView,
)
from connect.platform.common.errors import ConflictError

SEE_ORDERS = "orders.see"
SEE_MEDICAL = "contacts.patient_profile.see"


class MemoryReportingStore:
    def __init__(self) -> None:
        self.saved: dict[UUID, SavedView] = {}
        self.boards: dict[UUID, Dashboard] = {}

    async def add_view(self, view: SavedView) -> None:
        for other in self.saved.values():
            if other.user_id == view.user_id and other.name.lower() == view.name.lower():
                raise ConflictError("you already have a view of that name")
        self.saved[view.id] = view

    async def get_view(self, tenant_id: UUID, view_id: UUID) -> SavedView | None:
        found = self.saved.get(view_id)
        return found if found and found.tenant_id == tenant_id else None

    async def save_view(self, view: SavedView) -> None:
        self.saved[view.id] = view

    async def remove_view(self, tenant_id: UUID, view_id: UUID) -> None:
        self.saved.pop(view_id, None)

    async def views(
        self, tenant_id: UUID, user_id: UUID, query: ViewQuery
    ) -> tuple[builtins.list[SavedView], int]:
        found = [
            v
            for v in self.saved.values()
            if v.tenant_id == tenant_id
            and v.user_id == user_id
            and (not query.q or query.q.lower() in v.name.lower())
            and (not query.report_id or v.report_id == query.report_id)
        ]
        found.sort(key=lambda v: v.name.lower(), reverse=query.sort.startswith("-"))
        return found[query.offset : query.offset + query.limit], len(found)

    async def add_dashboard(self, dashboard: Dashboard) -> None:
        self.boards[dashboard.id] = dashboard

    async def get_dashboard(self, tenant_id: UUID, dashboard_id: UUID) -> Dashboard | None:
        found = self.boards.get(dashboard_id)
        return found if found and found.tenant_id == tenant_id else None

    async def save_dashboard(self, dashboard: Dashboard) -> None:
        self.boards[dashboard.id] = dashboard

    async def remove_dashboard(self, tenant_id: UUID, dashboard_id: UUID) -> None:
        self.boards.pop(dashboard_id, None)

    async def dashboards(
        self, tenant_id: UUID, user_id: UUID, query: ViewQuery
    ) -> tuple[builtins.list[Dashboard], int]:
        found = [
            d
            for d in self.boards.values()
            if d.tenant_id == tenant_id and (d.owner_user_id == user_id or d.shared)
        ]
        return found[query.offset : query.offset + query.limit], len(found)


ROWS: list[Row] = [
    {"status": "open", "patient": "=HYPERLINK(1)", "orders": 3},
    {"status": "done", "patient": "Riley Fixture", "orders": 5},
    {"status": "open", "patient": None, "orders": 2},
]


class FixedCatalog:
    """Two invented reports: one with a patient column behind a medical permission."""

    def __init__(self, rows: Sequence[Row] = ROWS) -> None:
        self.rows = list(rows)
        self.asked: list[Params] = []

    async def _run(self, tenant_id: UUID, params: Params) -> Sequence[Row]:
        self.asked.append(params)
        return self.rows

    def reports(self) -> Sequence[ReportDefinition]:
        return (
            ReportDefinition(
                id="orders.fixture",
                title="Orders fixture",
                owner="orders",
                permission=SEE_ORDERS,
                run=self._run,
                params=(
                    Param("start", "From", "date"),
                    Param("end", "To", "date"),
                    Param("kind", "Kind", "choice", choices=("a", "b")),
                    Param("top", "Top", "integer", minimum=1, maximum=10),
                ),
                columns=(
                    Column("status", "Status", "text"),
                    Column("patient", "Patient", "text", permission=SEE_MEDICAL),
                    Column("orders", "Orders", "integer"),
                ),
                counter=Counter("status", "orders"),
                date_span=("start", "end"),
            ),
            ReportDefinition(
                id="billing.fixture",
                title="Billing fixture",
                owner="billing",
                permission="billing.see",
                run=self._run,
                columns=(Column("status", "Status", "text"),),
            ),
        )
