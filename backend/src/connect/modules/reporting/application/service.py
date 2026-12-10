"""The reporting use cases: the reports a person may see, running one, exporting it as
CSV, saved views and dashboards of counters.

The route checks `reporting.see`, `reporting.export` or `reporting.dashboards.change`;
here each report's own permission, and each medical column's, is checked against what
the person holds. A report the person may not run is answered as not found. Saved views
are a person's own; a dashboard is its owner's, shared ones are seen by everyone, and
each of its tiles still needs the viewer's own permission.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from uuid import UUID, uuid4

from connect.modules.reporting.application.ports import (
    ReportCatalog,
    ReportingStore,
    ViewQuery,
    ViewSort,
)
from connect.modules.reporting.domain.reports import (
    MAX_ROWS,
    MAX_TILES,
    Column,
    Dashboard,
    ReportDefinition,
    Row,
    SavedView,
    Tile,
    Value,
    check_definition,
    choose_columns,
    clean_name,
    counts,
    csv_cell,
    parse_params,
    sort_rows,
)
from connect.platform.common.errors import NotFoundError, PermissionDeniedError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 500


@dataclass(frozen=True, slots=True)
class Viewer:
    user_id: UUID
    grants: frozenset[str]
    """The permission codes the person holds at read or above."""


@dataclass(frozen=True, slots=True)
class ReportResult:
    report: ReportDefinition
    columns: tuple[Column, ...]
    rows: list[dict[str, Value]]
    total: int
    params: Mapping[str, Value]


@dataclass(frozen=True, slots=True)
class TileValue:
    tile: Tile
    shown: bool
    """False when the viewer may not run the tile's report: no number is given."""
    counts: tuple[tuple[str, int], ...] = ()
    error: str = ""


def _clean_params(params: Mapping[str, str]) -> dict[str, str]:
    if len(params) > 20:
        raise ValidationError("at most 20 parameters")
    return {str(k)[:40]: str(v)[:200] for k, v in params.items()}


class ReportingService:
    def __init__(
        self,
        store: ReportingStore,
        catalog: ReportCatalog,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._reports = {r.id: check_definition(r) for r in catalog.reports()}
        self._now = now
        self._new_id = new_id

    # ---- reports ----------------------------------------------------------------------

    def reports(self, viewer: Viewer) -> list[ReportDefinition]:
        """The reports whose owner-module permission the person holds."""
        found = [r for r in self._reports.values() if r.permission in viewer.grants]
        return sorted(found, key=lambda r: (r.owner, r.title))

    def report(self, viewer: Viewer, report_id: str) -> ReportDefinition:
        found = self._reports.get(report_id)
        if found is None or found.permission not in viewer.grants:
            raise NotFoundError("that report is not one you can run")
        return found

    async def _rows(
        self,
        tenant_id: UUID,
        viewer: Viewer,
        report_id: str,
        params: Mapping[str, str],
        columns: Sequence[str],
        sort: str | None,
        descending: bool,
        match: Mapping[str, str] | None = None,
    ) -> tuple[ReportDefinition, tuple[Column, ...], list[dict[str, Value]], dict[str, Value]]:
        report = self.report(viewer, report_id)
        parsed = parse_params(report, _clean_params(params))
        chosen = choose_columns(report, viewer.grants, columns)
        found = await _run(report, tenant_id, viewer, parsed)
        if match:
            # Drill-down: only the rows whose column shows this value (a dashboard bucket).
            allowed = {c.name: c for c in choose_columns(report, viewer.grants, ())}
            for name, wanted in match.items():
                column = allowed.get(name)
                if column is None:
                    raise ValidationError("drill down by one of the report's own columns")
                found = [r for r in found if csv_cell(r.get(name), column.type) == wanted]
        if len(found) > MAX_ROWS:
            raise ValidationError(
                f"the report has more than {MAX_ROWS:,} rows: narrow it with its parameters"
            )
        ordered = sort_rows(found, chosen, sort, descending)
        names = [c.name for c in chosen]
        return report, chosen, [{n: r.get(n) for n in names} for r in ordered], parsed

    async def run(
        self,
        tenant_id: UUID,
        viewer: Viewer,
        report_id: str,
        *,
        params: Mapping[str, str] | None = None,
        columns: Sequence[str] = (),
        sort: str | None = None,
        descending: bool = False,
        limit: int = 100,
        offset: int = 0,
        match: Mapping[str, str] | None = None,
    ) -> ReportResult:
        report, chosen, rows, parsed = await self._rows(
            tenant_id, viewer, report_id, params or {}, columns, sort, descending, match
        )
        size, start = max(1, min(limit, MAX_PAGE)), max(0, offset)
        return ReportResult(report, chosen, rows[start : start + size], len(rows), parsed)

    async def export(
        self,
        tenant_id: UUID,
        viewer: Viewer,
        report_id: str,
        *,
        params: Mapping[str, str] | None = None,
        columns: Sequence[str] = (),
        sort: str | None = None,
        descending: bool = False,
        match: Mapping[str, str] | None = None,
    ) -> tuple[ReportDefinition, Iterator[str]]:
        """The rows as CSV lines, the header first, with the same permission checks as a
        run. Built before the first line is sent, so a refusal is an ordinary error."""
        report, chosen, rows, _parsed = await self._rows(
            tenant_id, viewer, report_id, params or {}, columns, sort, descending, match
        )
        return report, _csv(chosen, rows)

    async def table(
        self,
        tenant_id: UUID,
        viewer: Viewer,
        report_id: str,
        *,
        params: Mapping[str, str] | None = None,
        columns: Sequence[str] = (),
        sort: str | None = None,
        descending: bool = False,
        match: Mapping[str, str] | None = None,
    ) -> tuple[ReportDefinition, tuple[Column, ...], list[dict[str, Value]]]:
        """Every row, for a workbook or a printable file, checked as a run is."""
        report, chosen, rows, _parsed = await self._rows(
            tenant_id, viewer, report_id, params or {}, columns, sort, descending, match
        )
        return report, chosen, rows

    def counters(self) -> list[ReportDefinition]:
        """The counter reports, for the daily trend points."""
        return [r for r in self._reports.values() if r.counter is not None]

    async def counts_now(self, tenant_id: UUID, report_id: str) -> list[tuple[str, int]]:
        """A counter's buckets now with its default parameters (the trends job; never
        shown to anyone who cannot run the report)."""
        report = self._reports[report_id]
        rows = await report.run(tenant_id, parse_params(report, {}))
        return counts(report, rows)

    # ---- saved views ------------------------------------------------------------------

    async def views(
        self,
        tenant_id: UUID,
        viewer: Viewer,
        *,
        q: str = "",
        report_id: str | None = None,
        updated_from: date | None = None,
        updated_to: date | None = None,
        sort: ViewSort = "name",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[SavedView], int]:
        if updated_from and updated_to and updated_to < updated_from:
            raise ValidationError("the end of the dates is before their start")
        return await self._store.views(
            tenant_id,
            viewer.user_id,
            ViewQuery(
                " ".join(q.split())[:80],
                report_id,
                updated_from,
                updated_to,
                sort,
                max(1, min(limit, 200)),
                max(0, offset),
            ),
        )

    async def view(self, tenant_id: UUID, viewer: Viewer, view_id: UUID) -> SavedView:
        found = await self._store.get_view(tenant_id, view_id)
        if found is None or found.tenant_id != tenant_id or found.user_id != viewer.user_id:
            raise NotFoundError("that view is not one of yours")
        return found

    def _checked_view(
        self,
        viewer: Viewer,
        report_id: str,
        params: Mapping[str, str],
        columns: Sequence[str],
        sort: str,
    ) -> tuple[dict[str, str], tuple[str, ...]]:
        report = self.report(viewer, report_id)
        cleaned = _clean_params(params)
        parse_params(report, cleaned)
        chosen = choose_columns(report, viewer.grants, columns)
        if sort and sort not in {c.name for c in chosen}:
            raise ValidationError(f"{sort[:40]} is not a column of the view")
        return cleaned, tuple(columns)

    async def add_view(
        self,
        tenant_id: UUID,
        viewer: Viewer,
        *,
        report_id: str,
        name: str,
        params: Mapping[str, str],
        columns: Sequence[str] = (),
        sort: str = "",
        descending: bool = False,
    ) -> SavedView:
        cleaned, chosen = self._checked_view(viewer, report_id, params, columns, sort)
        now = self._now()
        view = SavedView(
            id=self._new_id(),
            tenant_id=tenant_id,
            user_id=viewer.user_id,
            report_id=report_id,
            name=clean_name(name),
            created_at=now,
            updated_at=now,
            params=cleaned,
            columns=chosen,
            sort=sort,
            descending=descending,
        )
        await self._store.add_view(view)
        return view

    async def change_view(
        self,
        tenant_id: UUID,
        viewer: Viewer,
        view_id: UUID,
        *,
        name: str,
        params: Mapping[str, str],
        columns: Sequence[str] = (),
        sort: str = "",
        descending: bool = False,
    ) -> SavedView:
        found = await self.view(tenant_id, viewer, view_id)
        cleaned, chosen = self._checked_view(viewer, found.report_id, params, columns, sort)
        changed = replace(
            found,
            name=clean_name(name),
            params=cleaned,
            columns=chosen,
            sort=sort,
            descending=descending,
            updated_at=self._now(),
        )
        await self._store.save_view(changed)
        return changed

    async def remove_view(self, tenant_id: UUID, viewer: Viewer, view_id: UUID) -> None:
        await self.view(tenant_id, viewer, view_id)
        await self._store.remove_view(tenant_id, view_id)

    # ---- dashboards -------------------------------------------------------------------

    async def dashboards(
        self,
        tenant_id: UUID,
        viewer: Viewer,
        *,
        q: str = "",
        updated_from: date | None = None,
        updated_to: date | None = None,
        sort: ViewSort = "name",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Dashboard], int]:
        if updated_from and updated_to and updated_to < updated_from:
            raise ValidationError("the end of the dates is before their start")
        return await self._store.dashboards(
            tenant_id,
            viewer.user_id,
            ViewQuery(
                " ".join(q.split())[:80],
                None,
                updated_from,
                updated_to,
                sort,
                max(1, min(limit, 200)),
                max(0, offset),
            ),
        )

    async def dashboard(self, tenant_id: UUID, viewer: Viewer, dashboard_id: UUID) -> Dashboard:
        found = await self._store.get_dashboard(tenant_id, dashboard_id)
        if (
            found is None
            or found.tenant_id != tenant_id
            or (found.owner_user_id != viewer.user_id and not found.shared)
        ):
            raise NotFoundError("that dashboard is not one you can see")
        return found

    async def _owned(self, tenant_id: UUID, viewer: Viewer, dashboard_id: UUID) -> Dashboard:
        found = await self.dashboard(tenant_id, viewer, dashboard_id)
        if found.owner_user_id != viewer.user_id:
            raise PermissionDeniedError("only the person who made a dashboard changes it")
        return found

    def _checked_tiles(self, viewer: Viewer, tiles: Sequence[Tile]) -> tuple[Tile, ...]:
        if len(tiles) > MAX_TILES:
            raise ValidationError(f"a dashboard has at most {MAX_TILES} tiles")
        kept: list[Tile] = []
        for tile in tiles:
            report = self.report(viewer, tile.report_id)
            if report.counter is None:
                raise ValidationError(f"{report.title} is not a counter")
            cleaned = _clean_params(tile.params)
            parse_params(report, cleaned)
            kept.append(Tile(report.id, clean_name(tile.title or report.title), cleaned))
        return tuple(kept)

    async def add_dashboard(
        self,
        tenant_id: UUID,
        viewer: Viewer,
        *,
        name: str,
        tiles: Sequence[Tile],
        shared: bool = False,
    ) -> Dashboard:
        now = self._now()
        dashboard = Dashboard(
            id=self._new_id(),
            tenant_id=tenant_id,
            owner_user_id=viewer.user_id,
            name=clean_name(name),
            created_at=now,
            updated_at=now,
            tiles=self._checked_tiles(viewer, tiles),
            shared=shared,
        )
        await self._store.add_dashboard(dashboard)
        return dashboard

    async def change_dashboard(
        self,
        tenant_id: UUID,
        viewer: Viewer,
        dashboard_id: UUID,
        *,
        name: str,
        tiles: Sequence[Tile],
        shared: bool,
    ) -> Dashboard:
        found = await self._owned(tenant_id, viewer, dashboard_id)
        changed = replace(
            found,
            name=clean_name(name),
            tiles=self._checked_tiles(viewer, tiles),
            shared=shared,
            updated_at=self._now(),
        )
        await self._store.save_dashboard(changed)
        return changed

    async def remove_dashboard(self, tenant_id: UUID, viewer: Viewer, dashboard_id: UUID) -> None:
        await self._owned(tenant_id, viewer, dashboard_id)
        await self._store.remove_dashboard(tenant_id, dashboard_id)

    async def values(
        self, tenant_id: UUID, viewer: Viewer, dashboard_id: UUID
    ) -> tuple[Dashboard, list[TileValue]]:
        """Each tile's numbers, run now with the viewer's own permissions."""
        dashboard = await self.dashboard(tenant_id, viewer, dashboard_id)
        found: list[TileValue] = []
        for tile in dashboard.tiles:
            report = self._reports.get(tile.report_id)
            if report is None or report.permission not in viewer.grants:
                found.append(TileValue(tile, shown=False))
                continue
            try:
                rows = await _run(report, tenant_id, viewer, parse_params(report, tile.params))
                found.append(TileValue(tile, shown=True, counts=tuple(counts(report, rows))))
            except ValidationError as error:
                found.append(TileValue(tile, shown=True, error=str(error)))
        return dashboard, found


async def _run(
    report: ReportDefinition, tenant_id: UUID, viewer: Viewer, params: Mapping[str, Value]
) -> Sequence[Row]:
    """A report's rows; one whose rows depend on the person runs with their user id."""
    if report.run_for is not None:
        return await report.run_for(tenant_id, viewer.user_id, params)
    return await report.run(tenant_id, params)


def _csv(columns: Sequence[Column], rows: Sequence[Row]) -> Iterator[str]:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")

    def line(cells: Sequence[str]) -> str:
        buffer.seek(0)
        buffer.truncate(0)
        writer.writerow(cells)
        return buffer.getvalue()

    yield line([csv_cell(c.label, "text") for c in columns])
    for row in rows:
        yield line([csv_cell(row.get(c.name), c.type) for c in columns])
