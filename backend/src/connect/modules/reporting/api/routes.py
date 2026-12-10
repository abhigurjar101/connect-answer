"""Reporting over HTTP: the reports a person may run, running and exporting one, saved
views and dashboards of counters.

Every route needs `reporting.see`, and each report also its owner module's permission
(a report without it is not found); a medical column needs its own permission too.
Exporting needs `reporting.export`; making and changing dashboards needs
`reporting.dashboards.change`. Every route names the organization in the path and the
signed-in person must belong to it. A browser names a report by its id and gives
parameter values as text: no SQL or expression is ever taken.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from connect.integrations.ports import OutsideSystemError, SmartenUser
from connect.modules.reporting.api.dependencies import ReportingClient, get_reporting
from connect.modules.reporting.api.permissions import DASHBOARDS, EXPORT, SEE
from connect.modules.reporting.application.ports import ViewSort
from connect.modules.reporting.application.service import TileValue
from connect.modules.reporting.domain.reports import (
    ColumnType,
    Dashboard,
    ParamType,
    ReportDefinition,
    SavedView,
    Tile,
    Value,
    visible_columns,
)
from connect.modules.reporting.infrastructure.files import pdf_bytes, xlsx_bytes
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/reporting", tags=["reporting"])

Client = Annotated[ReportingClient, Depends(get_reporting)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
Search = Annotated[str, Query(max_length=80)]
ParamValues = Annotated[dict[str, Annotated[str, Field(max_length=200)]], Field(max_length=20)]
Cell = str | int | None


class ReportParamModel(BaseModel):
    name: str
    label: str
    type: ParamType
    required: bool
    choices: list[str]


class ReportColumnModel(BaseModel):
    name: str
    label: str
    type: ColumnType


class ReportModel(BaseModel):
    id: str
    title: str
    owner: str
    description: str
    counter: bool
    """Whether it can be a dashboard tile: one number per bucket."""
    counter_bucket: str | None = None
    """The column a counter's buckets come from, for drilling down from a tile."""
    params: list[ReportParamModel]
    columns: list[ReportColumnModel]
    """Only the columns this person may see."""

    @classmethod
    def of(cls, report: ReportDefinition, grants: frozenset[str]) -> ReportModel:
        return cls(
            id=report.id,
            title=report.title,
            owner=report.owner,
            description=report.description,
            counter=report.counter is not None,
            counter_bucket=report.counter.bucket if report.counter else None,
            params=[
                ReportParamModel(
                    name=p.name,
                    label=p.label,
                    type=p.type,
                    required=p.required,
                    choices=list(p.choices),
                )
                for p in report.params
            ],
            columns=[
                ReportColumnModel(name=c.name, label=c.label, type=c.type)
                for c in visible_columns(report, grants)
            ],
        )


class ReportRunBody(BaseModel):
    params: ParamValues = Field(default_factory=dict)
    columns: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=40)
    """Among the report's own; all of them when left out."""
    sort: str | None = Field(default=None, max_length=40)
    """One of the chosen columns."""
    descending: bool = False
    match: dict[Annotated[str, Field(max_length=40)], Annotated[str, Field(max_length=200)]] = (
        Field(default_factory=dict, max_length=3)
    )
    """Drill-down: only rows whose column shows exactly this text (a dashboard bucket)."""


class ReportRunResponse(BaseModel):
    report_id: str
    columns: list[ReportColumnModel]
    rows: list[dict[str, Cell]]
    """Money is in the currency's minor unit; dates are ISO text."""
    total: int


def _cell(value: Value) -> Cell:
    if value is None or isinstance(value, int | str):
        return value
    if isinstance(value, datetime | date):
        return value.isoformat()
    return str(value)


class SavedViewModel(BaseModel):
    id: UUID
    report_id: str
    name: str
    params: dict[str, str]
    columns: list[str]
    sort: str
    descending: bool
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, view: SavedView) -> SavedViewModel:
        return cls(
            id=view.id,
            report_id=view.report_id,
            name=view.name,
            params=dict(view.params),
            columns=list(view.columns),
            sort=view.sort,
            descending=view.descending,
            created_at=view.created_at,
            updated_at=view.updated_at,
        )


class SavedViewsResponse(BaseModel):
    views: list[SavedViewModel]
    total: int


class SavedViewBody(BaseModel):
    report_id: str = Field(min_length=3, max_length=80)
    name: str = Field(min_length=1, max_length=80)
    params: ParamValues = Field(default_factory=dict)
    columns: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=40)
    sort: str = Field(default="", max_length=40)
    descending: bool = False


class SavedViewChangeBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    params: ParamValues = Field(default_factory=dict)
    columns: list[Annotated[str, Field(max_length=40)]] = Field(default_factory=list, max_length=40)
    sort: str = Field(default="", max_length=40)
    descending: bool = False


class TileModel(BaseModel):
    report_id: str = Field(min_length=3, max_length=80)
    title: str = Field(default="", max_length=80)
    params: ParamValues = Field(default_factory=dict)


class DashboardModel(BaseModel):
    id: UUID
    name: str
    owner_user_id: UUID
    shared: bool
    tiles: list[TileModel]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, dashboard: Dashboard) -> DashboardModel:
        return cls(
            id=dashboard.id,
            name=dashboard.name,
            owner_user_id=dashboard.owner_user_id,
            shared=dashboard.shared,
            tiles=[
                TileModel(report_id=t.report_id, title=t.title, params=dict(t.params))
                for t in dashboard.tiles
            ],
            created_at=dashboard.created_at,
            updated_at=dashboard.updated_at,
        )


class DashboardsResponse(BaseModel):
    dashboards: list[DashboardModel]
    total: int


class DashboardBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    shared: bool = False
    tiles: list[TileModel] = Field(default_factory=list, max_length=24)

    def tile_list(self) -> list[Tile]:
        return [Tile(t.report_id, t.title, dict(t.params)) for t in self.tiles]


class BucketModel(BaseModel):
    bucket: str
    value: int


class TileValueModel(BaseModel):
    report_id: str
    title: str
    shown: bool
    """False when you may not run the tile's report: no number is given."""
    buckets: list[BucketModel]
    error: str

    @classmethod
    def of(cls, found: TileValue) -> TileValueModel:
        return cls(
            report_id=found.tile.report_id,
            title=found.tile.title,
            shown=found.shown,
            buckets=[BucketModel(bucket=b, value=v) for b, v in found.counts],
            error=found.error,
        )


class DashboardValuesModel(BaseModel):
    dashboard: DashboardModel
    tiles: list[TileValueModel]


# ---- reports ----------------------------------------------------------------------------


@router.get("/reports", **SEE)
async def list_reports(client: Client) -> list[ReportModel]:
    """The reports whose owner-module permission you hold."""
    return [
        ReportModel.of(r, client.viewer.grants) for r in client.reporting.reports(client.viewer)
    ]


@router.get("/reports/{report_id}", **SEE)
async def get_report(report_id: str, client: Client) -> ReportModel:
    return ReportModel.of(
        client.reporting.report(client.viewer, report_id[:80]), client.viewer.grants
    )


@router.post("/reports/{report_id}/run", **SEE)
async def run_report(
    report_id: str,
    body: ReportRunBody,
    client: Client,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Offset = 0,
) -> ReportRunResponse:
    """Runs the owner module's own query; nothing is changed."""
    found = await client.reporting.run(
        client.tenant_id,
        client.viewer,
        report_id[:80],
        params=body.params,
        columns=body.columns,
        sort=body.sort,
        descending=body.descending,
        limit=limit,
        offset=offset,
        match=body.match,
    )
    return ReportRunResponse(
        report_id=found.report.id,
        columns=[ReportColumnModel(name=c.name, label=c.label, type=c.type) for c in found.columns],
        rows=[{k: _cell(v) for k, v in row.items()} for row in found.rows],
        total=found.total,
    )


ExportFormat = Literal["csv", "xlsx", "pdf"]
_FILE_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}


@router.post(
    "/reports/{report_id}/export",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}, **{t: {} for t in _FILE_TYPES.values()}}}},
    **EXPORT,
)
async def export_report(
    report_id: str,
    body: ReportRunBody,
    client: Client,
    format: ExportFormat = "csv",
) -> Response:
    """The whole report as CSV (streamed), an Excel workbook or a printable PDF. Cells
    cannot start a formula."""
    if format != "csv":
        report, columns, rows = await client.reporting.table(
            client.tenant_id,
            client.viewer,
            report_id[:80],
            params=body.params,
            columns=body.columns,
            sort=body.sort,
            descending=body.descending,
            match=body.match,
        )
        made = (xlsx_bytes if format == "xlsx" else pdf_bytes)(report.title, columns, rows)
        name = f"{report.id.replace('.', '-')}-{date.today().isoformat()}.{format}"
        return Response(
            made,
            media_type=_FILE_TYPES[format],
            headers={
                "Content-Disposition": f'attachment; filename="{name}"',
                "Cache-Control": "no-store",
            },
        )
    report, lines = await client.reporting.export(
        client.tenant_id,
        client.viewer,
        report_id[:80],
        params=body.params,
        columns=body.columns,
        sort=body.sort,
        descending=body.descending,
        match=body.match,
    )
    name = f"{report.id.replace('.', '-')}-{date.today().isoformat()}.csv"
    return StreamingResponse(
        lines,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


# ---- saved views ------------------------------------------------------------------------


@router.get("/views", **SEE)
async def list_report_views(
    client: Client,
    q: Search = "",
    report_id: Annotated[str | None, Query(max_length=80)] = None,
    updated_from: date | None = None,
    updated_to: date | None = None,
    sort: ViewSort = "name",
    limit: Limit = 50,
    offset: Offset = 0,
) -> SavedViewsResponse:
    """Your own saved views. `q` matches the name; `report_id` is the kind filter."""
    found, total = await client.reporting.views(
        client.tenant_id,
        client.viewer,
        q=q,
        report_id=report_id,
        updated_from=updated_from,
        updated_to=updated_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return SavedViewsResponse(views=[SavedViewModel.of(v) for v in found], total=total)


@router.post("/views", **SEE)
async def add_report_view(body: SavedViewBody, client: Client) -> SavedViewModel:
    return SavedViewModel.of(
        await client.reporting.add_view(
            client.tenant_id,
            client.viewer,
            report_id=body.report_id,
            name=body.name,
            params=body.params,
            columns=body.columns,
            sort=body.sort,
            descending=body.descending,
        )
    )


@router.get("/views/{view_id}", **SEE)
async def get_report_view(view_id: UUID, client: Client) -> SavedViewModel:
    return SavedViewModel.of(await client.reporting.view(client.tenant_id, client.viewer, view_id))


@router.put("/views/{view_id}", **SEE)
async def change_report_view(
    view_id: UUID, body: SavedViewChangeBody, client: Client
) -> SavedViewModel:
    return SavedViewModel.of(
        await client.reporting.change_view(
            client.tenant_id,
            client.viewer,
            view_id,
            name=body.name,
            params=body.params,
            columns=body.columns,
            sort=body.sort,
            descending=body.descending,
        )
    )


@router.delete("/views/{view_id}", status_code=204, **SEE)
async def remove_report_view(view_id: UUID, client: Client) -> None:
    """A saved view is a person's own setting, not a record: it may be removed."""
    await client.reporting.remove_view(client.tenant_id, client.viewer, view_id)


# ---- dashboards -------------------------------------------------------------------------


@router.get("/dashboards", **SEE)
async def list_dashboards(
    client: Client,
    q: Search = "",
    updated_from: date | None = None,
    updated_to: date | None = None,
    sort: ViewSort = "name",
    limit: Limit = 50,
    offset: Offset = 0,
) -> DashboardsResponse:
    """Your own dashboards and the shared ones. `q` matches the name."""
    found, total = await client.reporting.dashboards(
        client.tenant_id,
        client.viewer,
        q=q,
        updated_from=updated_from,
        updated_to=updated_to,
        sort=sort,
        limit=limit,
        offset=offset,
    )
    return DashboardsResponse(dashboards=[DashboardModel.of(d) for d in found], total=total)


@router.post("/dashboards", **DASHBOARDS)
async def add_dashboard(body: DashboardBody, client: Client) -> DashboardModel:
    return DashboardModel.of(
        await client.reporting.add_dashboard(
            client.tenant_id,
            client.viewer,
            name=body.name,
            tiles=body.tile_list(),
            shared=body.shared,
        )
    )


@router.get("/dashboards/{dashboard_id}", **SEE)
async def get_dashboard(dashboard_id: UUID, client: Client) -> DashboardModel:
    return DashboardModel.of(
        await client.reporting.dashboard(client.tenant_id, client.viewer, dashboard_id)
    )


@router.put("/dashboards/{dashboard_id}", **DASHBOARDS)
async def change_dashboard(
    dashboard_id: UUID, body: DashboardBody, client: Client
) -> DashboardModel:
    """Only the person who made it."""
    return DashboardModel.of(
        await client.reporting.change_dashboard(
            client.tenant_id,
            client.viewer,
            dashboard_id,
            name=body.name,
            tiles=body.tile_list(),
            shared=body.shared,
        )
    )


@router.delete("/dashboards/{dashboard_id}", status_code=204, **DASHBOARDS)
async def remove_dashboard(dashboard_id: UUID, client: Client) -> None:
    """A dashboard is a setting, not a record: its maker may remove it."""
    await client.reporting.remove_dashboard(client.tenant_id, client.viewer, dashboard_id)


@router.get("/dashboards/{dashboard_id}/values", **SEE)
async def get_dashboard_values(dashboard_id: UUID, client: Client) -> DashboardValuesModel:
    """Each tile's numbers, run now with your own permissions."""
    dashboard, found = await client.reporting.values(client.tenant_id, client.viewer, dashboard_id)
    return DashboardValuesModel(
        dashboard=DashboardModel.of(dashboard), tiles=[TileValueModel.of(t) for t in found]
    )


# ---- trends -----------------------------------------------------------------------------


class ReportingTrendModel(BaseModel):
    report_id: str
    title: str
    days: list[date]
    buckets: list[str]
    values: dict[str, list[int]]


@router.get("/reports/{report_id}/trend", **SEE)
async def get_report_trend(
    report_id: str,
    client: Client,
    days: Annotated[int, Query(ge=1, le=366)] = 30,
) -> ReportingTrendModel:
    """A counter report's buckets, one number a day, as kept by the daily job."""
    if client.trends is None:
        raise ServiceUnavailableError("trends are not set up")
    found = await client.trends.series(client.tenant_id, client.viewer, report_id[:80], days)
    return ReportingTrendModel(
        report_id=found.report_id,
        title=found.title,
        days=found.days,
        buckets=found.buckets,
        values=found.values,
    )


# ---- Power BI ---------------------------------------------------------------------------


class ReportingBiReportModel(BaseModel):
    report_id: str
    name: str


class ReportingBiReportsModel(BaseModel):
    set_up: bool
    reports: list[ReportingBiReportModel]


class ReportingBiEmbedModel(BaseModel):
    report_id: str
    embed_url: str
    token: str
    """View-only and short-lived; never kept."""
    expires_at: datetime


@router.get("/bi/reports", **SEE)
async def list_bi_reports(client: Client) -> ReportingBiReportsModel:
    """The Power BI workspace's reports. `set_up` false: no Power BI account is set up."""
    if client.bi is None:
        return ReportingBiReportsModel(set_up=False, reports=[])
    try:
        found = client.bi.reports()
    except OutsideSystemError as error:
        raise ServiceUnavailableError(str(error)) from error
    return ReportingBiReportsModel(
        set_up=True,
        reports=[ReportingBiReportModel(report_id=r.report_id, name=r.name) for r in found],
    )


@router.post("/bi/reports/{report_id}/embed", **SEE)
async def embed_bi_report(report_id: str, client: Client) -> ReportingBiEmbedModel:
    """A view-only embed token for one report, named for the signed-in person."""
    if client.bi is None:
        raise ServiceUnavailableError("Power BI is not set up")
    try:
        made = client.bi.embed(report_id[:64], viewer=str(client.viewer.user_id))
    except OutsideSystemError as error:
        raise ServiceUnavailableError(str(error)) from error
    return ReportingBiEmbedModel(
        report_id=made.report_id,
        embed_url=made.embed_url,
        token=made.token,
        expires_at=made.expires_at,
    )


# ---- Smarten (the old UI's Business Intelligence setup) ---------------------------------

SMARTEN_OWNER_ACCOUNT = (
    "Smarten is not set up. It needs the owner's Smarten account; the setup below is kept "
    "and sent to Smarten once it is connected."
)


class ReportingSmartenStatusModel(BaseModel):
    set_up: bool
    needs_owner_account: str
    """Empty once Smarten is set up."""


class ReportingSmartenUserModel(BaseModel):
    user_id: str = Field(min_length=1, max_length=64)
    username: str = Field(min_length=1, max_length=200)
    name: str = Field(default="", max_length=200)


class ReportingSmartenSyncBody(BaseModel):
    users: list[ReportingSmartenUserModel] = Field(max_length=2000)


class ReportingSmartenSyncModel(BaseModel):
    synced: int


@router.get("/smarten/status", **SEE)
async def smarten_status(client: Client) -> ReportingSmartenStatusModel:
    """Whether the owner's Smarten server is connected."""
    if client.smarten is None:
        return ReportingSmartenStatusModel(set_up=False, needs_owner_account=SMARTEN_OWNER_ACCOUNT)
    return ReportingSmartenStatusModel(set_up=True, needs_owner_account="")


@router.post("/smarten/sync", **SEE)
async def smarten_sync(body: ReportingSmartenSyncBody, client: Client) -> ReportingSmartenSyncModel:
    """Send these people to Smarten (the old User Sync tab)."""
    if client.smarten is None:
        raise ServiceUnavailableError(SMARTEN_OWNER_ACCOUNT)
    users = [SmartenUser(u.user_id, u.username, u.name) for u in body.users]
    try:
        synced = client.smarten.sync_users(users)
    except OutsideSystemError as error:
        raise ServiceUnavailableError(str(error)) from error
    return ReportingSmartenSyncModel(synced=synced)
