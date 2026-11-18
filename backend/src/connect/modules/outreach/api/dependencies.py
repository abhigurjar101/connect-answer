"""Composition root for the outreach routes.

The host builds one `OutreachRuntime` per process. It carries what outreach needs from
outside itself: a person's role in a tenant, whether the tenant has paid for Sam, Google,
and the key that encrypts stored secrets. So this module imports no other module.
"""

from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import Depends, Request
from sqlalchemy.orm import Session

from connect.integrations.ports import GoogleMail, MicrosoftMail, PageReader
from connect.modules.outreach.application.brain import BrainDesk
from connect.modules.outreach.application.crawler import CrawlDesk
from connect.modules.outreach.application.desk import Actor, SalesDesk
from connect.modules.outreach.application.hot import HotLeads
from connect.modules.outreach.application.mailbox import MailboxDesk
from connect.modules.outreach.application.ports import Secrets, Writer
from connect.modules.outreach.application.replies import ReplyDesk
from connect.modules.outreach.application.report import ReportDesk, SummaryDesk, WeeklyDesk
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.infrastructure.files import read_table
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
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.security.policies import require_tenant_access
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls


@dataclass(frozen=True, slots=True)
class OutreachRuntime:
    # A person's role in a tenant ("owner", "admin", "member"), or None.
    member_role: Callable[[Session, UUID, UUID], str | None]
    # Whether the tenant is paying for the AI employee with this key. Billing owns that.
    has_employee: Callable[[Session, UUID, str], bool]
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
    # Save what has been done so far. A background job that starts after the answer must
    # call this first, or it cannot see the work it was asked to do.
    commit: Callable[[], None]
    # Whether the organization is paying for Sam. Without it Sam can be looked at only.
    paid: bool


def get_client_sales(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[OutreachRuntime, Depends(get_outreach_runtime)],
) -> Iterator[ClientSales]:
    """For a tenant's own people. Organization type is not checked: a business outside
    healthcare hires Sam the same way a medical one does."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use Sam")
    require_tenant_access(principal, tenant_id)
    session = get_sessionmaker(settings)()

    def as_client() -> None:
        apply_session_context(
            session,
            principal_kind="client",
            tenant_id=tenant_id,
            tenant_ids=principal.tenant_ids,
        )

    def checkpoint() -> None:
        session.commit()
        # The row-level security settings last one transaction. Set them again.
        as_client()

    try:
        if not role_enforces_rls(session):
            raise ServiceUnavailableError("database role bypasses row-level security")
        as_client()
        role = runtime.member_role(session, tenant_id, principal.user_id)
        if role is None:
            raise PermissionDeniedError("tenant access denied")
        agents = SqlAgentStore(session)
        mailboxes = SqlMailboxStore(session)
        templates = SqlTemplateStore(session)
        follow_ups = SqlFollowUpStore(session)
        groups = SqlGroupStore(session)
        sends = SqlSendStore(session)
        leads = SqlLeadStore(session)
        reports = SqlReportStore(session)
        handoffs = SqlHandoffStore(session)
        yield ClientSales(
            tenant_id=tenant_id,
            actor=Actor(user_id=principal.user_id, administrator=role in ("owner", "admin")),
            desk=SalesDesk(
                agents=agents,
                leads=leads,
                templates=templates,
                mailboxes=mailboxes,
                follow_ups=follow_ups,
                groups=groups,
                files=read_table,
            ),
            mailbox=MailboxDesk(
                mailboxes=mailboxes,
                google=runtime.google,
                microsoft=runtime.microsoft,
                secrets=runtime.secrets,
                api_public_url=runtime.api_public_url,
            ),
            sender=SendDesk(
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
            ),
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
            ),
            commit=checkpoint,
            paid=runtime.has_employee(session, tenant_id, EMPLOYEE_KEY),
        )
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_paid_sales(client: Annotated[ClientSales, Depends(get_client_sales)]) -> ClientSales:
    """For every route that does something with Sam. Seeing Sam's state needs no
    payment; using Sam does."""
    if not client.paid:
        raise PermissionDeniedError(NOT_PAID)
    return client


@contextmanager
def tenant_session(settings: Settings, tenant_id: UUID) -> Generator[Session, None, None]:
    """A database session for one organization, for the two public routes (Google's
    return and the unsubscribe link). There is no signed-in person there. The organization
    comes from a token we signed, which the route has already checked."""
    session = get_sessionmaker(settings)()
    try:
        if not role_enforces_rls(session):
            raise ServiceUnavailableError("database role bypasses row-level security")
        apply_session_context(
            session,
            principal_kind="client",
            tenant_id=tenant_id,
            tenant_ids=frozenset({tenant_id}),
        )
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def crawl_desk(
    session: Session, runtime: OutreachRuntime, checkpoint: Callable[[], None]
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


def run_crawl(
    settings: Settings, runtime: OutreachRuntime, tenant_id: UUID, crawl_id: UUID
) -> None:
    """Read a website in the background, in a session of its own, after the request that
    asked for it has been answered. Any error is logged, never raised: the scheduler picks
    up a read that did not finish."""
    session = get_sessionmaker(settings)()

    def as_tenant() -> None:
        apply_session_context(
            session,
            principal_kind="client",
            tenant_id=tenant_id,
            tenant_ids=frozenset({tenant_id}),
        )

    def checkpoint() -> None:
        session.commit()
        as_tenant()

    try:
        if not role_enforces_rls(session):
            return
        as_tenant()
        crawl_desk(session, runtime, checkpoint).run(tenant_id, crawl_id)
        session.commit()
    except Exception:
        session.rollback()
        structlog.get_logger().exception("outreach.crawl_crashed", tenant_id=str(tenant_id))
    finally:
        session.close()
