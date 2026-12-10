"""Composition root for the outreach routes.

The host builds one `OutreachRuntime` per process. It carries what outreach needs from
outside itself: a person's role in a tenant, whether the tenant has paid for Sam, Google,
and the key that encrypts stored secrets. So this module imports no other module.
"""

from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import GoogleMail, MicrosoftMail, PageReader
from connect.modules.outreach.application.agency import AgencyDesk
from connect.modules.outreach.application.batches import BatchRecorder
from connect.modules.outreach.application.booking import MeetingDesk
from connect.modules.outreach.application.brain import BrainDesk
from connect.modules.outreach.application.campaign_intake import IntakeDesk
from connect.modules.outreach.application.campaigns import CampaignDesk
from connect.modules.outreach.application.conversations import (
    ConversationDesk,
    WriterClassifier,
)
from connect.modules.outreach.application.crawler import CrawlDesk
from connect.modules.outreach.application.deliverability import DeliverabilityDesk
from connect.modules.outreach.application.desk import Actor, SalesDesk
from connect.modules.outreach.application.hot import HotLeads
from connect.modules.outreach.application.imports import ImportDesk
from connect.modules.outreach.application.mailbox import MailboxDesk
from connect.modules.outreach.application.mailboxes import MailboxesDesk
from connect.modules.outreach.application.orgs import OrgDesk
from connect.modules.outreach.application.ports import (
    BookingSecrets,
    FactRecall,
    Secrets,
    TxtLookup,
    Writer,
)
from connect.modules.outreach.application.replies import ReplyDesk
from connect.modules.outreach.application.report import (
    CampaignResults,
    ReportDesk,
    SummaryDesk,
    WeeklyDesk,
)
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.infrastructure.campaign_repository import SqlCampaignStore
from connect.modules.outreach.infrastructure.conversation_repository import (
    SqlConversationStore,
)
from connect.modules.outreach.infrastructure.files import read_table, read_text
from connect.modules.outreach.infrastructure.import_repository import (
    SqlImportStore,
    SqlOrgStore,
)
from connect.modules.outreach.infrastructure.mailboxes import SqlMailboxDirectory
from connect.modules.outreach.infrastructure.notifier import OutboxNotifier
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlArchiveStore,
    SqlBrainStore,
    SqlCrawlStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlHandoffStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlPageStore,
    SqlProfileStore,
    SqlReplyStore,
    SqlReportStore,
    SqlSendStore,
    SqlStyleStore,
    SqlTemplateStore,
    SqlUsageStore,
)
from connect.modules.outreach.infrastructure.scale_repository import SqlScaleStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls


@dataclass(frozen=True, slots=True)
class OutreachRuntime:
    # A person's role in a tenant ("owner", "admin", "member"), or None.
    member_role: Callable[[AsyncSession, UUID, UUID], Awaitable[str | None]]
    # Whether the tenant is paying for the AI employee with this key. Billing owns that.
    has_employee: Callable[[AsyncSession, UUID, str], Awaitable[bool]]
    google: GoogleMail
    # None when the server has no secret key. Mailboxes cannot be connected then.
    secrets: Secrets | None
    # Where this API is reached from the internet, and where the web app lives.
    api_public_url: str
    web_base_url: str
    # None when the server has no AI key. Brain facts can still be typed in.
    writer: Writer | None = None
    # Reads a public web page for the Brain.
    pages: PageReader | None = None
    # Microsoft 365 / Outlook mailboxes. None, or not configured, switches them off.
    microsoft: MicrosoftMail | None = None
    # DNS TXT lookups for SPF, DKIM and DMARC (t_0066). None shows them as unknown.
    txt: TxtLookup | None = None
    # Where booking-webhook secrets are kept (the platform secret store). None switches
    # booking webhooks off.
    booking_secrets: BookingSecrets | None = None
    # Vector search over the Brain's facts (final parity). None keeps word overlap.
    recall: FactRecall | None = None


# Sam's key in the AI employee list.
EMPLOYEE_KEY = "outbound_sales"
NOT_PAID = "hire Sam on the AI employees page first"


def get_outreach_runtime(request: Request) -> OutreachRuntime:
    runtime = getattr(request.app.state, "outreach", None)
    if not isinstance(runtime, OutreachRuntime):
        raise ServiceUnavailableError("the sales agent is not configured")
    return runtime


@dataclass(frozen=True, slots=True)
class ClientSales:
    tenant_id: UUID
    actor: Actor
    desk: SalesDesk
    mailbox: MailboxDesk
    sender: SendDesk
    replies: ReplyDesk
    report: ReportDesk
    summary: SummaryDesk
    brain: BrainDesk
    crawler: CrawlDesk
    weekly: WeeklyDesk
    campaigns: CampaignDesk
    intake: IntakeDesk
    imports: ImportDesk
    orgs: OrgDesk
    conversations: ConversationDesk
    results: CampaignResults
    # Phase 6 (t_0066)
    mailboxes: MailboxesDesk
    deliverability: DeliverabilityDesk
    meetings: MeetingDesk
    agency: AgencyDesk
    # Save what has been done so far. A background job that starts after the answer must
    # call this first, or it cannot see the work it was asked to do.
    commit: Callable[[], Awaitable[None]]
    # Whether the organization is paying for Sam. Without it Sam can be looked at only.
    paid: bool


async def get_client_sales(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[OutreachRuntime, Depends(get_outreach_runtime)],
) -> AsyncIterator[ClientSales]:
    """For a tenant's own people. Organization type is not checked: a business outside
    healthcare hires Sam the same way a medical one does."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use Sam")
    require_tenant_access(principal, tenant_id)
    databases = get_databases(settings)
    # Who the person is in this organization, and whether it pays for Sam, are in the
    # control plane; Sam's own data is in the organization's database (ADR-002).
    control = databases.control_plane()
    try:
        if not await role_enforces_rls(control):
            raise ServiceUnavailableError("database role bypasses row-level security")
        await apply_session_context(
            control, principal_kind="client", tenant_id=tenant_id, tenant_ids=principal.tenant_ids
        )
        role = await runtime.member_role(control, tenant_id, principal.user_id)
        paid = await runtime.has_employee(control, tenant_id, EMPLOYEE_KEY)
        await control.rollback()
    finally:
        await control.close()
    if role is None:
        raise PermissionDeniedError("tenant access denied")
    async with databases.tenant(tenant_id) as session:
        async for sales in _client_sales(
            session, runtime, tenant_id, principal.user_id, role, paid
        ):
            yield sales


async def _client_sales(
    session: AsyncSession,
    runtime: OutreachRuntime,
    tenant_id: UUID,
    user_id: UUID,
    role: str,
    paid: bool,
) -> AsyncIterator[ClientSales]:
    async def checkpoint() -> None:
        await session.commit()

    try:
        agents = SqlAgentStore(session)
        mailboxes = SqlMailboxStore(session)
        templates = SqlTemplateStore(session)
        follow_ups = SqlFollowUpStore(session)
        groups = SqlGroupStore(session)
        sends = SqlSendStore(session)
        leads = SqlLeadStore(session)
        reports = SqlReportStore(session)
        handoffs = SqlHandoffStore(session)
        audit = SqlAuditLog(session)
        campaign_store = SqlCampaignStore(session)
        directory = SqlMailboxDirectory(session)
        scale = SqlScaleStore(session)
        orgs = OrgDesk(orgs=SqlOrgStore(session), audit=audit)
        import_store = SqlImportStore(session)
        recorder = BatchRecorder(imports=import_store, orgs=orgs)
        campaigns = CampaignDesk(
            agents=agents,
            campaigns=campaign_store,
            leads=leads,
            templates=templates,
            follow_ups=follow_ups,
            mailboxes=mailboxes,
            audit=audit,
            orgs=orgs,
            directory=directory,
            scale=scale,
        )
        deliverability = DeliverabilityDesk(
            agents=agents,
            mailboxes=mailboxes,
            directory=directory,
            scale=scale,
            campaigns=campaign_store,
            desk=campaigns,
            sends=sends,
            follow_ups=follow_ups,
            txt=runtime.txt,
            audit=audit,
        )
        campaigns.use_domain_gate(deliverability.gate)
        mailbox_desk = MailboxDesk(
            mailboxes=mailboxes,
            google=runtime.google,
            microsoft=runtime.microsoft,
            secrets=runtime.secrets,
            api_public_url=runtime.api_public_url,
            directory=directory,
        )
        sender = SendDesk(
            agents=agents,
            sends=sends,
            templates=templates,
            mailboxes=mailboxes,
            follow_ups=follow_ups,
            groups=groups,
            google=runtime.google,
            microsoft=runtime.microsoft,
            secrets=runtime.secrets,
            api_public_url=runtime.api_public_url,
            checkpoint=checkpoint,
            audit=audit,
            campaigns=campaign_store,
            leads=leads,
            orgs=orgs,
            directory=directory,
            scale=scale,
        )
        conversation_store = SqlConversationStore(session)
        conversations = conversation_desk(
            session, runtime, sender=sender, store=conversation_store, audit=audit
        )
        results = CampaignResults(agents=agents, campaigns=campaign_store, store=conversation_store)
        yield ClientSales(
            tenant_id=tenant_id,
            actor=Actor(user_id=user_id, administrator=role in ("owner", "admin")),
            desk=SalesDesk(
                agents=agents,
                leads=leads,
                templates=templates,
                mailboxes=mailboxes,
                follow_ups=follow_ups,
                groups=groups,
                files=read_table,
                audit=audit,
                recorder=recorder,
            ),
            mailbox=mailbox_desk,
            sender=sender,
            replies=ReplyDesk(
                agents=agents,
                leads=leads,
                sends=sends,
                mailboxes=mailboxes,
                replies=SqlReplyStore(session),
                handoffs=handoffs,
                google=runtime.google,
                microsoft=runtime.microsoft,
                secrets=runtime.secrets,
                checkpoint=checkpoint,
                audit=audit,
                conversations=conversations,
                directory=directory,
                hot=HotLeads(
                    agents=agents,
                    leads=leads,
                    handoffs=handoffs,
                    notifier=OutboxNotifier(session),
                    app_url=runtime.web_base_url,
                ),
            ),
            report=ReportDesk(agents=agents, reports=reports, sends=sends),
            summary=SummaryDesk(
                agents=agents,
                reports=reports,
                mailboxes=mailboxes,
                google=runtime.google,
                microsoft=runtime.microsoft,
                secrets=runtime.secrets,
                checkpoint=checkpoint,
            ),
            brain=BrainDesk(
                agents=agents,
                brain=SqlBrainStore(session),
                style=SqlStyleStore(session),
                usage=SqlUsageStore(session),
                writer=runtime.writer,
                pages=runtime.pages,
                seen=SqlPageStore(session),
                recall=runtime.recall,
            ),
            crawler=crawl_desk(session, runtime, checkpoint),
            weekly=WeeklyDesk(
                agents=agents,
                reports=reports,
                archive=SqlArchiveStore(session),
                handoffs=handoffs,
                notifier=OutboxNotifier(session),
                writer=runtime.writer,
                app_url=runtime.web_base_url,
                checkpoint=checkpoint,
                results=results,
            ),
            campaigns=campaigns,
            intake=IntakeDesk(
                agents=agents,
                campaigns=campaign_store,
                leads=leads,
                desk=campaigns,
                tables=read_table,
                texts=read_text,
                brain=SqlBrainStore(session),
                usage=SqlUsageStore(session),
                writer=runtime.writer,
                audit=audit,
                recorder=recorder,
            ),
            imports=ImportDesk(
                agents=agents,
                leads=leads,
                campaigns=campaign_store,
                imports=import_store,
                orgs=orgs,
                desk=campaigns,
                tables=read_table,
                audit=audit,
            ),
            orgs=orgs,
            conversations=conversations,
            results=results,
            mailboxes=MailboxesDesk(
                agents=agents,
                directory=directory,
                campaigns=campaign_store,
                desk=mailbox_desk,
                audit=audit,
            ),
            deliverability=deliverability,
            meetings=MeetingDesk(
                leads=leads,
                campaigns=campaign_store,
                handoffs=handoffs,
                scale=scale,
                secrets=runtime.booking_secrets,
                api_public_url=runtime.api_public_url,
                audit=audit,
            ),
            agency=AgencyDesk(agents=agents, campaigns=campaign_store, sends=sends, scale=scale),
            commit=checkpoint,
            paid=paid,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise


def get_paid_sales(client: Annotated[ClientSales, Depends(get_client_sales)]) -> ClientSales:
    """For every route that does something with Sam. Seeing Sam's state needs no
    payment; using Sam does."""
    if not client.paid:
        raise PermissionDeniedError(NOT_PAID)
    return client


@asynccontextmanager
async def tenant_session(settings: Settings, tenant_id: UUID) -> AsyncGenerator[AsyncSession]:
    """A database session for one organization, for the two public routes (Google's
    return and the unsubscribe link). There is no signed-in person there. The organization
    comes from a token we signed, which the route has already checked."""
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def conversation_desk(
    session: AsyncSession,
    runtime: OutreachRuntime,
    *,
    sender: SendDesk,
    store: SqlConversationStore,
    audit: SqlAuditLog | None = None,
) -> ConversationDesk:
    """Sam's reading of replies (Level 3). Also built by the scheduler's reply pass."""
    usage = SqlUsageStore(session)
    return ConversationDesk(
        agents=SqlAgentStore(session),
        leads=SqlLeadStore(session),
        sends=SqlSendStore(session),
        campaigns=SqlCampaignStore(session),
        store=store,
        handoffs=SqlHandoffStore(session),
        classifier=WriterClassifier(writer=runtime.writer, usage=usage),
        sender=sender,
        brain=SqlBrainStore(session),
        usage=usage,
        writer=runtime.writer,
        audit=audit,
    )


def crawl_desk(
    session: AsyncSession, runtime: OutreachRuntime, checkpoint: Callable[[], Awaitable[None]]
) -> CrawlDesk:
    return CrawlDesk(
        agents=SqlAgentStore(session),
        brain=SqlBrainStore(session),
        crawls=SqlCrawlStore(session),
        seen=SqlPageStore(session),
        profiles=SqlProfileStore(session),
        usage=SqlUsageStore(session),
        writer=runtime.writer,
        pages=runtime.pages,
        checkpoint=checkpoint,
    )


async def run_crawl(
    settings: Settings, runtime: OutreachRuntime, tenant_id: UUID, crawl_id: UUID
) -> None:
    """Read a website in the background, in a session of its own, after the request that
    asked for it has been answered. Any error is logged, never raised: the scheduler picks
    up a read that did not finish."""
    try:
        async with get_databases(settings).tenant(tenant_id) as session:
            try:
                await crawl_desk(session, runtime, session.commit).run(tenant_id, crawl_id)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
    except Exception:
        structlog.get_logger().exception("outreach.crawl_crashed", tenant_id=str(tenant_id))
