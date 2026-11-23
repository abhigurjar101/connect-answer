"""Results for a tenant's signed-in people, and the two public tracking links in the emails."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from urllib.parse import urlparse
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import BaseModel

from connect.modules.outreach.api.dependencies import (
    ClientSales,
    OutreachRuntime,
    get_outreach_runtime,
    get_paid_sales,
    tenant_session,
)
from connect.modules.outreach.api.permissions import CHANGE_REPORTS, SEE_REPORTS
from connect.modules.outreach.application.hot import HotLeads
from connect.modules.outreach.application.tracking import (
    TrackingDesk,
    checked_target,
    parse_click,
    parse_open,
)
from connect.modules.outreach.domain.report import ReportRow
from connect.modules.outreach.domain.weekly import WeeklyReport
from connect.modules.outreach.infrastructure.notifier import OutboxNotifier
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlEventStore,
    SqlHandoffStore,
    SqlLeadStore,
    SqlSendStore,
)
from connect.platform.auth.dependencies import get_request_settings
from connect.platform.common.errors import PermissionDeniedError
from connect.platform.config.settings import Settings

router = APIRouter(prefix="/tenants/{tenant_id}/sales-agent", tags=["sales-agent"])
public_router = APIRouter(prefix="/outreach/t", tags=["outreach-public"])

Client = Annotated[ClientSales, Depends(get_paid_sales)]


class TotalsResponse(BaseModel):
    sent: int
    opened: int
    clicked: int
    replies: int
    hot: int
    failed: int
    # Emails ready to go: leads that have not had a first email yet.
    waiting: int
    # False when this server is only reachable on this computer (localhost), so mail apps
    # cannot fetch the image that counts an open. Clicks from this computer still count.
    opens_counted: bool = True


def _reachable(api_public_url: str) -> bool:
    host = (urlparse(api_public_url).hostname or "").lower()
    return host not in {"", "localhost", "127.0.0.1", "::1"} and not host.endswith(".localhost")


class ContactResponse(BaseModel):
    lead_id: UUID
    email: str
    name: str
    company: str
    status: str
    emails_sent: int
    last_sent_at: datetime | None
    opens: int
    clicks: int
    reply: str
    converted: bool

    @classmethod
    def of(cls, row: ReportRow) -> ContactResponse:
        return cls(
            lead_id=row.lead_id,
            email=row.email,
            name=row.name,
            company=row.company,
            status=row.status,
            emails_sent=row.emails_sent,
            last_sent_at=row.last_sent_at,
            opens=row.opens,
            clicks=row.clicks,
            reply=row.reply,
            converted=row.converted,
        )


class ContactsResponse(BaseModel):
    items: list[ContactResponse]
    total: int


class SummaryResponse(BaseModel):
    sent: bool


@router.get("/report/today", **SEE_REPORTS)
async def report_today(
    client: Client,
    runtime: Annotated[OutreachRuntime, Depends(get_outreach_runtime)],
    include_scanners: bool = False,
    include_test: bool = False,
) -> TotalsResponse:
    today = await client.report.today(
        client.tenant_id, include_scanners=include_scanners, include_test=include_test
    )
    totals = today.totals
    return TotalsResponse(
        sent=totals.sent,
        opened=totals.opened,
        clicked=totals.clicked,
        replies=totals.replies,
        hot=totals.hot,
        failed=totals.failed,
        waiting=today.due_now,
        opens_counted=_reachable(runtime.api_public_url),
    )


@router.get("/report/contacts", **SEE_REPORTS)
async def report_contacts(
    client: Client,
    q: Annotated[str, Query(max_length=100)] = "",
    since: datetime | None = None,
    until: datetime | None = None,
    include_test: bool = False,
    include_scanners: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ContactsResponse:
    page = await client.report.contacts(
        client.tenant_id,
        query=q,
        since=since,
        until=until,
        include_test=include_test,
        include_scanners=include_scanners,
        limit=limit,
        offset=offset,
    )
    return ContactsResponse(items=[ContactResponse.of(row) for row in page.items], total=page.total)


@router.get("/report.csv", **SEE_REPORTS)
async def report_csv(
    client: Client,
    q: Annotated[str, Query(max_length=100)] = "",
    since: datetime | None = None,
    until: datetime | None = None,
    include_test: bool = False,
    include_scanners: bool = False,
) -> Response:
    """The same rows as a spreadsheet. Cells that would run as a formula are quoted."""
    text = await client.report.csv(
        client.tenant_id,
        query=q,
        since=since,
        until=until,
        include_test=include_test,
        include_scanners=include_scanners,
    )
    return Response(
        text,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="sam-results.csv"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.post("/report/summary", **CHANGE_REPORTS)
async def send_summary_now(client: Client) -> SummaryResponse:
    """Send the summary email to the connected mailbox now."""
    if not client.actor.administrator:
        raise PermissionDeniedError("only a tenant administrator can send the summary")
    return SummaryResponse(sent=await client.summary.send(client.tenant_id, only_if_due=False))


# Public: opens and clicks

_PIXEL = bytes.fromhex(
    "47494638396101000100800000000000ffffff21f90401000000002c00000000010001000002024401003b"
)
_QUIET = {"Cache-Control": "no-store, max-age=0", "Referrer-Policy": "no-referrer"}


def _agent(request: Request) -> str:
    return request.headers.get("user-agent", "")[:300]


def _pixel() -> Response:
    return Response(_PIXEL, media_type="image/gif", headers=_QUIET)


@public_router.get("/o/{token}")
async def open_pixel(
    token: str,
    request: Request,
    runtime: Annotated[OutreachRuntime, Depends(get_outreach_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> Response:
    """The tiny image in an email. It always answers with the image, so a made-up link
    learns nothing; it records an open only for a link we signed."""
    named = None if runtime.secrets is None else parse_open(runtime.secrets, token)
    if named is not None:
        tenant_id, send_id = named
        async with tenant_session(settings, tenant_id) as session:
            await TrackingDesk(sends=SqlSendStore(session), events=SqlEventStore(session)).record(
                tenant_id, send_id, kind="open", url="", user_agent=_agent(request)
            )
    return _pixel()


@public_router.get("/c/{token}")
async def click_link(
    token: str,
    request: Request,
    runtime: Annotated[OutreachRuntime, Depends(get_outreach_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    u: Annotated[str, Query(max_length=2000)] = "",
) -> Response:
    """Records a click, then sends the person on. The address is part of what we signed,
    so this cannot be used to send people to a site of someone else's choosing."""
    target = checked_target(u)
    named = (
        None
        if runtime.secrets is None or target is None
        else parse_click(runtime.secrets, token, target)
    )
    if named is None or target is None:
        return Response("This link is not recognized.", status_code=404, headers=_QUIET)
    tenant_id, send_id = named
    async with tenant_session(settings, tenant_id) as session:
        agents = SqlAgentStore(session)
        hot = HotLeads(
            agents=agents,
            leads=SqlLeadStore(session),
            handoffs=SqlHandoffStore(session),
            notifier=OutboxNotifier(session),
            app_url=runtime.web_base_url,
        )
        await TrackingDesk(
            sends=SqlSendStore(session), events=SqlEventStore(session), agents=agents, hot=hot
        ).record(tenant_id, send_id, kind="click", url=target, user_agent=_agent(request))
    return RedirectResponse(target, status_code=302, headers=_QUIET)


class WeekNumbersResponse(BaseModel):
    sent: int
    first_emails: int
    follow_ups: int
    opened: int
    clicked: int
    replies: int
    hot: int
    failed: int
    unsubscribed: int
    bounced: int
    new_leads: int
    team_replies: int
    waiting: int


class EmailStatsResponse(BaseModel):
    name: str
    sent: int
    opened: int
    replied: int


class HotLineResponse(BaseModel):
    name: str
    company: str
    reason: str
    status: str


class WeeklyResponse(BaseModel):
    # None for the week so far, which is not kept yet.
    id: UUID | None
    period_start: date
    period_end: date
    numbers: WeekNumbersResponse
    emails: list[EmailStatsResponse]
    replies_by_kind: dict[str, int]
    hot: list[HotLineResponse]
    summary: str
    suggestions: list[str]
    emailed_at: datetime | None

    @classmethod
    def of(cls, report: WeeklyReport, *, kept: bool = True) -> WeeklyResponse:
        n = report.numbers
        return cls(
            id=report.id if kept else None,
            period_start=report.period_start,
            period_end=report.period_end,
            numbers=WeekNumbersResponse(
                sent=n.sent,
                first_emails=n.first_emails,
                follow_ups=n.follow_ups,
                opened=n.opened,
                clicked=n.clicked,
                replies=n.replies,
                hot=n.hot,
                failed=n.failed,
                unsubscribed=n.unsubscribed,
                bounced=n.bounced,
                new_leads=n.new_leads,
                team_replies=n.team_replies,
                waiting=n.waiting,
            ),
            emails=[
                EmailStatsResponse(
                    name=item.name, sent=item.sent, opened=item.opened, replied=item.replied
                )
                for item in report.emails
            ],
            replies_by_kind=report.replies_by_kind,
            hot=[
                HotLineResponse(
                    name=item.name, company=item.company, reason=item.reason, status=item.status
                )
                for item in report.hot
            ],
            summary=report.summary,
            suggestions=list(report.suggestions),
            emailed_at=report.emailed_at,
        )


class WeeklyListItem(BaseModel):
    id: UUID
    period_start: date
    period_end: date
    sent: int
    replies: int
    hot: int
    emailed_at: datetime | None


class WeeklyListResponse(BaseModel):
    items: list[WeeklyListItem]


@router.get("/reports", **SEE_REPORTS)
async def list_weekly_reports(client: Client) -> WeeklyListResponse:
    """Every weekly report Sam has written, newest first."""
    return WeeklyListResponse(
        items=[
            WeeklyListItem(
                id=item.id,
                period_start=item.period_start,
                period_end=item.period_end,
                sent=item.numbers.sent,
                replies=item.numbers.replies,
                hot=item.numbers.hot,
                emailed_at=item.emailed_at,
            )
            for item in await client.weekly.recent(client.tenant_id)
        ]
    )


@router.get("/reports/this-week", **SEE_REPORTS)
async def this_week_report(client: Client) -> WeeklyResponse:
    """The week so far. It is written down and emailed on Monday."""
    return WeeklyResponse.of(await client.weekly.this_week(client.tenant_id), kept=False)


@router.get("/reports/{report_id}", **SEE_REPORTS)
async def get_weekly_report(report_id: UUID, client: Client) -> WeeklyResponse:
    return WeeklyResponse.of(await client.weekly.get(client.tenant_id, report_id))
