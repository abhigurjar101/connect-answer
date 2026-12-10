"""Results: what happened today, one row per lead, a download, and the summary email.

The summary goes to the connected mailbox itself, at the end of the working day, so no
new address is needed and nothing leaves the organization.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

import structlog

from connect.integrations.ports import GoogleMail, MailboxAuthError, MicrosoftMail
from connect.modules.outreach.application.mailbox import MailAccess
from connect.modules.outreach.application.ports import (
    AgentStore,
    ArchiveStore,
    CampaignStore,
    ConversationStore,
    HandoffStore,
    MailboxStore,
    Notifier,
    ReportStore,
    Secrets,
    SendStore,
    Writer,
    WriterError,
)
from connect.modules.outreach.domain.agent import SalesAgent
from connect.modules.outreach.domain.insights import Insights, insights, weekly_line
from connect.modules.outreach.domain.report import ReportRow, Totals, csv_text
from connect.modules.outreach.domain.sending import compose, local_day
from connect.modules.outreach.domain.weekly import (
    HotLine,
    WeeklyReport,
    bounds,
    email_text,
    last_full_week,
    plain_suggestions,
    plain_summary,
    week_of,
)
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

_log = structlog.get_logger()

PAGE_LIMIT = 100
CSV_LIMIT = 5000
# The summary goes out once the working day is over.
SUMMARY_HOUR = 17


@dataclass(frozen=True, slots=True)
class ContactPage:
    items: list[ReportRow]
    total: int


@dataclass(frozen=True, slots=True)
class Today:
    totals: Totals
    # Follow-up emails and first emails ready to go.
    due_now: int


class ReportDesk:
    def __init__(
        self,
        *,
        agents: AgentStore,
        reports: ReportStore,
        sends: SendStore,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._agents = agents
        self._reports = reports
        self._sends = sends
        self._clock = clock or utcnow

    async def _agent(self, tenant_id: UUID) -> SalesAgent:
        agent = await self._agents.get(tenant_id)
        if agent is None:
            raise ConflictError("hire Sam first")
        return agent

    async def today(
        self, tenant_id: UUID, *, include_scanners: bool, include_test: bool = False
    ) -> Today:
        agent = await self._agent(tenant_id)
        start, end = local_day(self._clock(), agent.settings.time_zone)
        return Today(
            totals=await self._reports.totals(
                tenant_id,
                start,
                end,
                include_scanners=include_scanners,
                include_test=include_test,
            ),
            due_now=await self._sends.count_unsent(tenant_id),
        )

    async def contacts(
        self,
        tenant_id: UUID,
        *,
        query: str,
        since: datetime | None,
        until: datetime | None,
        include_test: bool,
        include_scanners: bool,
        limit: int,
        offset: int,
    ) -> ContactPage:
        await self._agent(tenant_id)
        text = query.strip()
        return ContactPage(
            items=await self._reports.contacts(
                tenant_id,
                query=text,
                since=since,
                until=until,
                include_test=include_test,
                include_scanners=include_scanners,
                limit=min(max(limit, 1), PAGE_LIMIT),
                offset=max(offset, 0),
            ),
            total=await self._reports.count_contacts(
                tenant_id, query=text, since=since, until=until, include_test=include_test
            ),
        )

    async def csv(
        self,
        tenant_id: UUID,
        *,
        query: str,
        since: datetime | None,
        until: datetime | None,
        include_test: bool,
        include_scanners: bool,
    ) -> str:
        await self._agent(tenant_id)
        rows = await self._reports.contacts(
            tenant_id,
            query=query.strip(),
            since=since,
            until=until,
            include_test=include_test,
            include_scanners=include_scanners,
            limit=CSV_LIMIT,
            offset=0,
        )
        return csv_text(rows)


def _summary_text(agent: SalesAgent, totals: Totals, *, label: str) -> tuple[str, str]:
    name = agent.settings.agent_name
    subject = f"{name}'s summary for {label}"
    body = (
        f"Here is what {name} did {label}.\n\n"
        f"Emails sent: {totals.sent}\n"
        f"Opened: {totals.opened} (approximate: some mail apps block this)\n"
        f"Clicked a link: {totals.clicked}\n"
        f"Replies: {totals.replies}\n"
        f"New hot leads: {totals.hot}\n"
        f"Emails that failed: {totals.failed}\n\n"
        "Open the Results and Hot leads tabs in Connect Answer for the details. You can "
        "turn this email off in Sam's Settings."
    )
    return subject, body


class SummaryDesk:
    def __init__(
        self,
        *,
        agents: AgentStore,
        reports: ReportStore,
        mailboxes: MailboxStore,
        google: GoogleMail,
        secrets: Secrets | None,
        checkpoint: Callable[[], Awaitable[None]],
        clock: Callable[[], datetime] | None = None,
        microsoft: MicrosoftMail | None = None,
    ) -> None:
        self._agents = agents
        self._reports = reports
        self._mailboxes = mailboxes
        self._google = google
        self._secrets = secrets
        self._mail = (
            None
            if secrets is None
            else MailAccess(
                google=google, microsoft=microsoft, secrets=secrets, mailboxes=mailboxes
            )
        )
        self._checkpoint = checkpoint
        self._clock = clock or utcnow

    def _period(self, agent: SalesAgent, now: datetime) -> tuple[datetime, datetime, str]:
        start, end = local_day(now, agent.settings.time_zone)
        if agent.settings.summary == "weekly":
            return start - timedelta(days=6), end, "this week"
        return start, end, "today"

    def is_due(self, agent: SalesAgent, now: datetime) -> bool:
        """After the working day, once a day, and on Mondays for the weekly summary."""
        settings = agent.settings
        if settings.summary == "off":
            return False
        local = now.astimezone(ZoneInfo(settings.time_zone))
        if local.hour < SUMMARY_HOUR:
            return False
        if settings.summary == "weekly" and local.weekday() != 0:
            return False
        return settings.summary_sent_on != local.date()

    async def send(self, tenant_id: UUID, *, only_if_due: bool) -> bool:
        """Send the summary. False when it is not due, or cannot go (no mailbox, or the
        mailbox needs connecting again, which is marked on it). When the provider cannot
        be reached the `ServiceUnavailableError` goes to the caller: on the background
        pass the organization then counts as failed, and the summary, not marked sent,
        goes on the next pass."""
        agent = await self._agents.get(tenant_id)
        stored = await self._mailboxes.get(tenant_id)
        now = self._clock()
        if agent is None or self._mail is None:
            return False
        if only_if_due and not self.is_due(agent, now):
            return False
        if stored is None or stored.state != "connected":
            if not only_if_due:
                raise ConflictError("Connect your mailbox first.")
            return False
        start, end, label = self._period(agent, now)
        totals = await self._reports.totals(tenant_id, start, end, include_scanners=False)
        subject, body = _summary_text(agent, totals, label=label)
        raw = compose(
            from_address=stored.address,
            from_name=agent.settings.sender_name,
            to=stored.connected_user or stored.address,
            subject=subject,
            body=body,
        )
        try:
            await self._mail.send(stored, raw)
        except MailboxAuthError:
            await self._mailboxes.mark_needs_reconnect(tenant_id, now=now)
            await self._checkpoint()
            return False
        local_today: date = now.astimezone(ZoneInfo(agent.settings.time_zone)).date()
        await self._agents.mark_summary_sent(tenant_id, local_today, now=now)
        await self._checkpoint()
        _log.info("outreach.summary", tenant_id=str(tenant_id))
        return True


_SUMMARY_PROMPT = (
    "You are a sales assistant writing the weekly report for the business owner. From the "
    "numbers given, write a summary of two or three short, plain sentences, then up to "
    "three practical suggestions, one per line, each starting with '- '. Use only the "
    "numbers given; do not invent results. No greetings, no headings."
)


class WeeklyDesk:
    """Writes the weekly report, keeps it, and emails it from Connect Answer's address."""

    def __init__(
        self,
        *,
        agents: AgentStore,
        reports: ReportStore,
        archive: ArchiveStore,
        handoffs: HandoffStore,
        notifier: Notifier | None,
        writer: Writer | None,
        app_url: str,
        checkpoint: Callable[[], Awaitable[None]],
        clock: Callable[[], datetime] | None = None,
        results: CampaignResults | None = None,
    ) -> None:
        """`results` adds a line per campaign to the summary (only for organizations
        that use campaigns)."""
        self._results = results
        self._agents = agents
        self._reports = reports
        self._archive = archive
        self._handoffs = handoffs
        self._notifier = notifier
        self._writer = writer
        self._app_url = f"{app_url.rstrip('/')}/app/sam?tab=results"
        self._checkpoint = checkpoint
        self._clock = clock or utcnow

    async def _agent(self, tenant_id: UUID) -> SalesAgent:
        agent = await self._agents.get(tenant_id)
        if agent is None:
            raise ConflictError("hire Sam first")
        return agent

    async def build(self, tenant_id: UUID, start: date, end: date) -> WeeklyReport:
        """The report for one week, not yet kept."""
        agent = await self._agent(tenant_id)
        first, after = bounds(start, end, agent.settings.time_zone)
        numbers, emails, kinds = await self._reports.week(tenant_id, first, after)
        hot = tuple(
            HotLine(
                name=item.lead_name or item.lead_email,
                company=item.company,
                reason=item.reason,
                status=item.status,
            )
            for item in await self._handoffs.list(tenant_id, include_returned=True, limit=100)
            if first <= item.created_at < after
        )
        summary = plain_summary(numbers)
        tips = plain_suggestions(numbers, tuple(emails))
        campaigns = await self._results.lines(tenant_id) if self._results is not None else []
        if self._writer is not None and numbers.sent:
            facts = (
                f"Emails sent: {numbers.sent} ({numbers.first_emails} first, "
                f"{numbers.follow_ups} follow-ups). Opened: {numbers.opened}. Clicked: "
                f"{numbers.clicked}. Replies: {numbers.replies}. New hot leads: {numbers.hot}. "
                f"Hot leads waiting for a reply: {numbers.waiting}. Unsubscribed: "
                f"{numbers.unsubscribed}. Bad addresses: {numbers.bounced}. New leads: "
                f"{numbers.new_leads}. Replies by kind: {dict(kinds)}. By email: "
                + "; ".join(
                    f"{item.name}: {item.sent} sent, {item.opened} opened, {item.replied} replies"
                    for item in emails
                )
                + (" Campaigns: " + " ".join(campaigns) if campaigns else "")
            )
            try:
                written = await asyncio.to_thread(
                    self._writer.complete, system=_SUMMARY_PROMPT, user=facts
                )
                lines = [line.strip() for line in written.splitlines() if line.strip()]
                body = [line for line in lines if not line.startswith("- ")]
                advice = [line[2:].strip() for line in lines if line.startswith("- ")]
                if body:
                    summary = " ".join(body)[:800]
                if advice:
                    tips = tuple(item[:200] for item in advice[:3])
            except WriterError:
                pass
        if campaigns:
            # Said in plain numbers whatever the model wrote.
            summary = f"{summary} {' '.join(campaigns)}"
        return WeeklyReport(
            id=new_id(),
            tenant_id=tenant_id,
            period_start=start,
            period_end=end,
            numbers=numbers,
            emails=tuple(emails),
            replies_by_kind=kinds,
            hot=hot,
            summary=summary,
            suggestions=tips,
        )

    async def this_week(self, tenant_id: UUID) -> WeeklyReport:
        """The week so far, for a look before the report is written."""
        agent = await self._agent(tenant_id)
        today = self._clock().astimezone(ZoneInfo(agent.settings.time_zone)).date()
        start, end = week_of(today)
        return await self.build(tenant_id, start, end)

    async def recent(self, tenant_id: UUID) -> list[WeeklyReport]:
        await self._agent(tenant_id)
        return await self._archive.recent(tenant_id, limit=26)

    async def get(self, tenant_id: UUID, report_id: UUID) -> WeeklyReport:
        found = await self._archive.get(tenant_id, report_id)
        if found is None:
            raise NotFoundError("that report was not found")
        return found

    async def write_last_week(self, tenant_id: UUID) -> WeeklyReport | None:
        """Keep last week's report and email it, once. Run on Mondays by the scheduler."""
        agent = await self._agents.get(tenant_id)
        if agent is None:
            return None
        start, end = last_full_week(self._clock(), agent.settings.time_zone)
        zone = ZoneInfo(agent.settings.time_zone)
        # A week that ended before Sam was hired has nothing to report.
        if agent.hired_at.astimezone(zone).date() > end:
            return None
        report = await self._archive.for_week(tenant_id, start)
        if report is None:
            built = await self.build(tenant_id, start, end)
            await self._archive.add(built, now=self._clock())
            await self._checkpoint()
            report = await self._archive.for_week(tenant_id, start)
        if report is None or report.emailed_at is not None:
            return report
        settings = agent.settings
        n = report.numbers
        quiet = not (n.sent or n.replies or n.hot or n.new_leads or n.waiting)
        if (
            settings.weekly_report
            and settings.report_emails
            and self._notifier is not None
            and not quiet
        ):
            subject, body = email_text(
                report,
                agent=settings.agent_name,
                business=settings.business_name,
                app_url=self._app_url,
            )
            for address in settings.report_emails:
                self._notifier.email(tenant_id=tenant_id, to=address, subject=subject, body=body)
            await self._archive.mark_emailed(tenant_id, report.id, self._clock())
            await self._checkpoint()
        return await self._archive.for_week(tenant_id, start)


class CampaignResults:
    """Per-campaign and per-step results, and "What we noticed" (`domain/insights.py`):
    replies, positive replies and booking-link clicks, with opens as a signal only.
    Suggestions are recommendations; nothing here changes a campaign."""

    def __init__(
        self, *, agents: AgentStore, campaigns: CampaignStore, store: ConversationStore
    ) -> None:
        self._agents = agents
        self._campaigns = campaigns
        self._store = store

    async def report(self, tenant_id: UUID, campaign_id: UUID) -> Insights:
        agent = await self._agents.get(tenant_id)
        if agent is None:
            raise ConflictError("hire Sam first")
        if await self._campaigns.get(tenant_id, campaign_id) is None:
            raise NotFoundError("campaign not found")
        stats = await self._store.campaign_steps(
            tenant_id, campaign_id, booking_url=agent.settings.booking_url
        )
        return insights(stats)

    async def lines(self, tenant_id: UUID) -> list[str]:
        """One line per campaign that has started, for the weekly summary."""
        found: list[str] = []
        for campaign in await self._campaigns.list(tenant_id):
            if campaign.state in ("live", "paused", "completed"):
                result = await self.report(tenant_id, campaign.id)
                found.append(weekly_line(campaign.name, result))
        return found
