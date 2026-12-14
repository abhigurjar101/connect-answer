"""The background pass that lets Sam send by itself.

Every few minutes the scheduler first settles, for every organization with Sam, sends left
stuck in `sending` (`SendDesk.sweep`: after 15 minutes they are `unknown` until the Sent
folder shows whether they went; nothing is resent). It then gives each organization that
switched Sam on a pass. A pass does nothing unless it is one of the sending days, inside
the sending hours, under the daily limit and nothing is blocking. Last, each organization
with a live campaign gets a campaign pass (`SendDesk.run_campaigns`) on the same send
path, under the same daily limit, after the default sequence. Two schedulers running
at once cannot send the same email twice: the database allows one real email per lead for
each step.

Before the campaign pass, the deliverability guard (t_0066) pauses the campaigns of any
mailbox whose last 7 days had too many bounces or complaints. Each mailbox keeps its own
daily limit, and replies are read from every connected mailbox.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import text

from connect.composition.ai.wiring import build_writer
from connect.composition.billing.payments import has_employee
from connect.composition.messaging.mail import build_microsoft_mail
from connect.integrations.email.google import GoogleMailClient
from connect.modules.outreach.api.dependencies import EMPLOYEE_KEY
from connect.modules.outreach.application.campaigns import CampaignDesk
from connect.modules.outreach.application.conversations import (
    ConversationDesk,
    WriterClassifier,
)
from connect.modules.outreach.application.deliverability import DeliverabilityDesk
from connect.modules.outreach.application.hot import HotLeads
from connect.modules.outreach.application.orgs import MailDomains, OrgDesk
from connect.modules.outreach.application.replies import ReplyDesk
from connect.modules.outreach.application.report import SummaryDesk
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.infrastructure.campaign_repository import SqlCampaignStore
from connect.modules.outreach.infrastructure.conversation_repository import (
    SqlConversationStore,
)
from connect.modules.outreach.infrastructure.dns import DnsDomainCheck, DnsTxtLookup
from connect.modules.outreach.infrastructure.import_repository import (
    SqlDomainCheckStore,
    SqlOrgStore,
)
from connect.modules.outreach.infrastructure.mailboxes import SqlMailboxDirectory
from connect.modules.outreach.infrastructure.notifier import OutboxNotifier
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlBrainStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlHandoffStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlReplyStore,
    SqlReportStore,
    SqlSendStore,
    SqlTemplateStore,
    SqlUsageStore,
)
from connect.modules.outreach.infrastructure.scale_repository import SqlScaleStore
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.jobs import TenantPass, each_tenant
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import Databases, get_databases
from connect.platform.security.secrets import build_secret_box
from connect.platform.tenancy.context import apply_session_context, require_rls


async def _sam_tenants(databases: Databases) -> list[UUID]:
    """Active organizations paying for Sam. Billing, in the control plane, owns the
    answer; each job then looks in the organization's own database (ADR-002). When the
    list cannot be read the error goes to the scheduler, which records the run as failed:
    an empty list would pass for "nobody to do"."""
    session = databases.control_plane()
    try:
        await require_rls(session)
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        active = (
            (await session.execute(text("SELECT id FROM tenants WHERE status = 'active'")))
            .scalars()
            .all()
        )
        paying = [
            tenant_id
            for tenant_id in active
            if await has_employee(session, tenant_id, EMPLOYEE_KEY)
        ]
        return paying
    finally:
        await session.rollback()
        await session.close()


async def send_outreach(settings: Settings) -> TenantPass | int:
    """Give every running Sam one pass. Counts how many emails went out."""
    # Whether a domain accepts mail, asked before a first campaign email (cached daily).
    dns = DnsDomainCheck()
    txt = DnsTxtLookup()
    secrets = build_secret_box(settings.secret_key if settings.api_public_url_usable else "")
    if secrets is None:
        return 0
    google = GoogleMailClient()
    microsoft = build_microsoft_mail(settings)
    databases = get_databases(settings)
    tenants = await _sam_tenants(databases)

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            checkpoint = session.commit
            directory = SqlMailboxDirectory(session)
            scale = SqlScaleStore(session)

            desk = SendDesk(
                agents=SqlAgentStore(session),
                sends=SqlSendStore(session),
                templates=SqlTemplateStore(session),
                mailboxes=SqlMailboxStore(session),
                follow_ups=SqlFollowUpStore(session),
                groups=SqlGroupStore(session),
                google=google,
                microsoft=microsoft,
                secrets=secrets,
                api_public_url=settings.api_public_url,
                checkpoint=checkpoint,
                campaigns=SqlCampaignStore(session),
                leads=SqlLeadStore(session),
                orgs=OrgDesk(orgs=SqlOrgStore(session)),
                domains=MailDomains(check=dns, cache=SqlDomainCheckStore(session)),
                directory=directory,
                scale=scale,
            )
            # Settle sends left in `sending`, whether a run by hand or a pass left them,
            # before anything new goes out. It only reads the Sent folder; it never sends.
            await desk.sweep(tenant_id)
            await session.commit()
            sent = 0
            if tenant_id in await SqlAgentStore(session).running_tenants():
                result = await desk.run_automatic(tenant_id)
                await session.commit()
                sent += result.sent if result is not None else 0
            if tenant_id in await SqlCampaignStore(session).live_tenants():
                # Bounces or complaints over the limit pause that mailbox's campaigns first.
                audit = SqlAuditLog(session)
                campaign_desk = CampaignDesk(
                    agents=SqlAgentStore(session),
                    campaigns=SqlCampaignStore(session),
                    leads=SqlLeadStore(session),
                    templates=SqlTemplateStore(session),
                    follow_ups=SqlFollowUpStore(session),
                    mailboxes=SqlMailboxStore(session),
                    audit=audit,
                    directory=directory,
                    scale=scale,
                )
                await DeliverabilityDesk(
                    agents=SqlAgentStore(session),
                    mailboxes=SqlMailboxStore(session),
                    directory=directory,
                    scale=scale,
                    campaigns=SqlCampaignStore(session),
                    desk=campaign_desk,
                    sends=SqlSendStore(session),
                    follow_ups=SqlFollowUpStore(session),
                    txt=txt,
                    audit=audit,
                ).guard(tenant_id)
                await session.commit()
                campaigns = await desk.run_campaigns(tenant_id)
                await session.commit()
                sent += campaigns.sent if campaigns is not None else 0
            return sent

    # One organization's trouble must not stop the others.
    return await each_tenant(tenants, one, event="outreach.pass_failed")


async def read_replies(settings: Settings) -> TenantPass | int:
    """Look at every connected mailbox for replies to Sam's emails. A reply stops that
    lead's follow-ups and, if it sounds interested, lands in Hot leads. Counts how many
    new replies were found."""
    secrets = build_secret_box(settings.secret_key if settings.api_public_url_usable else "")
    if secrets is None:
        return 0
    google = GoogleMailClient()
    microsoft = build_microsoft_mail(settings)
    writer = build_writer(settings)
    databases = get_databases(settings)
    tenants = await _sam_tenants(databases)

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            directory = SqlMailboxDirectory(session)
            if (
                tenant_id not in await SqlMailboxStore(session).readable_tenants()
                and tenant_id not in await directory.any_readable()
            ):
                return 0

            checkpoint = session.commit

            sends = SqlSendStore(session)
            agents = SqlAgentStore(session)
            leads = SqlLeadStore(session)
            handoffs = SqlHandoffStore(session)
            campaigns = SqlCampaignStore(session)
            usage = SqlUsageStore(session)
            audit = SqlAuditLog(session)
            # Sam's own reading of replies, for organizations that use campaigns. Shadow
            # by default: people work as before. Automatic answers go on the send path.
            conversations = ConversationDesk(
                agents=agents,
                leads=leads,
                sends=sends,
                campaigns=campaigns,
                store=SqlConversationStore(session),
                handoffs=handoffs,
                classifier=WriterClassifier(writer=writer, usage=usage),
                sender=SendDesk(
                    agents=agents,
                    sends=sends,
                    templates=SqlTemplateStore(session),
                    mailboxes=SqlMailboxStore(session),
                    follow_ups=SqlFollowUpStore(session),
                    groups=SqlGroupStore(session),
                    google=google,
                    microsoft=microsoft,
                    secrets=secrets,
                    api_public_url=settings.api_public_url,
                    checkpoint=checkpoint,
                    audit=audit,
                    campaigns=campaigns,
                    leads=leads,
                    directory=directory,
                ),
                brain=SqlBrainStore(session),
                usage=usage,
                writer=writer,
                audit=audit,
            )
            desk = ReplyDesk(
                agents=agents,
                leads=leads,
                sends=sends,
                mailboxes=SqlMailboxStore(session),
                replies=SqlReplyStore(session),
                handoffs=handoffs,
                google=google,
                microsoft=microsoft,
                secrets=secrets,
                checkpoint=checkpoint,
                audit=audit,
                conversations=conversations,
                directory=directory,
                hot=HotLeads(
                    agents=agents,
                    leads=leads,
                    handoffs=handoffs,
                    notifier=OutboxNotifier(session),
                    app_url=settings.web_base_url,
                ),
            )
            found = (await desk.check(tenant_id)).found
            await session.commit()
            return found

    # One organization's trouble must not stop the others.
    return await each_tenant(tenants, one, event="outreach.replies_failed")


async def send_summaries(settings: Settings) -> TenantPass | int:
    """Send the summary email to each organization that asked for one, once it is due.
    Counts how many went out."""
    secrets = build_secret_box(settings.secret_key if settings.api_public_url_usable else "")
    if secrets is None:
        return 0
    google = GoogleMailClient()
    microsoft = build_microsoft_mail(settings)
    databases = get_databases(settings)
    tenants = await _sam_tenants(databases)

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            if tenant_id not in await SqlAgentStore(session).summary_tenants():
                return 0

            checkpoint = session.commit

            desk = SummaryDesk(
                agents=SqlAgentStore(session),
                reports=SqlReportStore(session),
                mailboxes=SqlMailboxStore(session),
                google=google,
                microsoft=microsoft,
                secrets=secrets,
                checkpoint=checkpoint,
            )
            sent = 1 if await desk.send(tenant_id, only_if_due=True) else 0
            await session.commit()
            return sent

    return await each_tenant(tenants, one, event="outreach.summary_failed")


async def run_crawls(settings: Settings) -> TenantPass:
    """Start website reads that never started, and queue a fresh read of each site once a
    month so the Brain keeps up. Counts how many reads ran."""
    from datetime import timedelta

    from connect.integrations.web.pages import SafePageReader
    from connect.modules.outreach.application.crawler import CrawlDesk
    from connect.modules.outreach.domain.crawl import RECRAWL_DAYS
    from connect.modules.outreach.infrastructure.repository import (
        SqlBrainStore,
        SqlCrawlStore,
        SqlPageStore,
        SqlProfileStore,
        SqlUsageStore,
    )

    databases = get_databases(settings)
    now = utcnow()
    tenants = await _sam_tenants(databases)

    writer = build_writer(settings)
    pages = SafePageReader()

    async def one(tenant_id: UUID) -> int:
        ran = 0
        async with databases.tenant(tenant_id, role="worker") as session:
            store = SqlCrawlStore(session)
            jobs: list[tuple[UUID | None, str]] = [
                (crawl, "")
                for _tenant, crawl in await store.waiting(queued_before=now - timedelta(minutes=2))
            ]
            jobs += [
                (None, url)
                for _tenant, url in await store.due_again(
                    done_before=now - timedelta(days=RECRAWL_DAYS)
                )
            ]
            checkpoint = session.commit

            desk = CrawlDesk(
                agents=SqlAgentStore(session),
                brain=SqlBrainStore(session),
                crawls=SqlCrawlStore(session),
                seen=SqlPageStore(session),
                profiles=SqlProfileStore(session),
                usage=SqlUsageStore(session),
                writer=writer,
                pages=pages,
                checkpoint=checkpoint,
            )
            for crawl_id, url in jobs:
                started = (
                    crawl_id if crawl_id is not None else (await desk.queue(tenant_id, url)).id
                )
                await checkpoint()
                await desk.run(tenant_id, started)
                await session.commit()
                ran += 1
        return ran

    return await each_tenant(tenants, one, event="outreach.crawl_failed")


async def write_weekly_reports(settings: Settings) -> TenantPass:
    """On Monday from 8 in the morning, local time, keep last week's report for every
    organization and email it to those who asked. Counts how many were emailed."""
    from zoneinfo import ZoneInfo

    from connect.modules.outreach.application.report import CampaignResults, WeeklyDesk
    from connect.modules.outreach.infrastructure.repository import (
        SqlArchiveStore,
        SqlReportStore,
    )

    databases = get_databases(settings)
    tenants = await _sam_tenants(databases)

    now = utcnow()

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            if tenant_id not in await SqlAgentStore(session).report_tenants():
                return 0
            agent = await SqlAgentStore(session).get(tenant_id)
            if agent is None:
                return 0
            local = now.astimezone(ZoneInfo(agent.settings.time_zone))
            if local.weekday() == 0 and local.hour < 8:
                return 0

            checkpoint = session.commit

            report = await WeeklyDesk(
                agents=SqlAgentStore(session),
                reports=SqlReportStore(session),
                archive=SqlArchiveStore(session),
                handoffs=SqlHandoffStore(session),
                notifier=OutboxNotifier(session),
                writer=build_writer(settings),
                app_url=settings.web_base_url,
                checkpoint=checkpoint,
                results=CampaignResults(
                    agents=SqlAgentStore(session),
                    campaigns=SqlCampaignStore(session),
                    store=SqlConversationStore(session),
                ),
            ).write_last_week(tenant_id)
            await session.commit()
            return 1 if report is not None and report.emailed_at is not None else 0

    return await each_tenant(tenants, one, event="outreach.weekly_failed")
