"""Mailboxes and the integration log, built once for the API and the scheduler.

Mailboxes: checked by the platform's own Microsoft 365 app (the `graph_*` settings, in the
secret store), on a developer's machine by the local fake. Staff allow each mailbox for an
organization with `intake_fax_app_mailboxes` (`<tenant id>=<mailbox>` pairs), the same
list Intake's fax reading obeys; on a developer's machine an empty list allows any. The
real Graph access needs the owner's account: the app registered in their Microsoft 365
tenant with `Mail.Read` and an application access policy for the mailboxes.

The integration log: every host that calls outside services runs `running_call_log`, which
sets the process's recorder for the adapters (`connect.integrations.calls`) and writes it
to the platform database every few seconds. The scheduler prunes it daily.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.calls import use_recorder
from connect.integrations.email.graph_mailbox import GraphAppFaxMailbox
from connect.integrations.email.mailbox_probe import FakeMailboxProbe, GraphMailboxProbe
from connect.integrations.ports import FaxMail, MailboxProbe
from connect.modules.integrations.api.mailbox_routes import MailboxRuntime
from connect.modules.integrations.application.call_log import CallLogService
from connect.modules.integrations.application.lead_mail import (
    LeadMailReader,
    LeadNeedsYou,
    MailOpener,
)
from connect.modules.integrations.application.mailboxes import MailboxService
from connect.modules.integrations.domain.mailboxes import Mailbox
from connect.modules.integrations.infrastructure.call_log import CallLogWriter, SqlCallLog
from connect.modules.integrations.infrastructure.mailbox_store import SqlMailboxStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases

log = structlog.get_logger()
_writers: dict[str, CallLogWriter] = {}


def build_probe(settings: Settings) -> MailboxProbe | None:
    graph = GraphMailboxProbe(
        tenant_id=settings.graph_tenant_id,
        client_id=settings.graph_client_id,
        client_secret=settings.graph_client_secret,
    )
    if graph.configured:
        return graph
    return FakeMailboxProbe() if settings.env == "local" else None


def mailbox_service(
    session: AsyncSession, settings: Settings, probe: MailboxProbe | None = None
) -> MailboxService:
    return MailboxService(
        SqlMailboxStore(session),
        probe if probe is not None else build_probe(settings),
        lambda tenant_id, address: settings.fax_app_may_read(str(tenant_id), address),
    )


def build_mailbox_runtime(settings: Settings) -> MailboxRuntime:
    probe = build_probe(settings)
    return MailboxRuntime(service=lambda session: mailbox_service(session, settings, probe))


def call_log_writer(settings: Settings) -> CallLogWriter:
    url = settings.platform_database_url
    writer = _writers.get(url)
    if writer is None:
        writer = _writers[url] = CallLogWriter(lambda: get_databases(settings).platform())
    return writer


@asynccontextmanager
async def running_call_log(settings: Settings) -> AsyncGenerator[CallLogWriter]:
    """Record the adapters' calls while the host runs; on the way out the queue is written
    once more."""
    writer = call_log_writer(settings)
    use_recorder(writer)
    stop = asyncio.Event()
    task = asyncio.create_task(writer.run(stop=stop), name="integration-call-log")
    try:
        yield writer
    finally:
        stop.set()
        await task
        use_recorder(None)


async def check_mailboxes(session: AsyncSession, settings: Settings, tenant_id: UUID) -> int:
    """Check each mailbox switched on, for the scheduled job."""
    return await mailbox_service(session, settings).check_all(tenant_id)


LEAD_MAIL = "lead_email"
"""The kind of the "Needs you" item a lead email raises."""
MAILBOX_RECORD = "integrations_mailbox"


class GraphMailOpener:
    """Opens a mailbox with the platform's Entra app through the Graph mail port, only
    when staff allowed it for the organization (`intake_fax_app_mailboxes`)."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def open(self, tenant_id: UUID, mailbox: Mailbox) -> GraphAppFaxMailbox | None:
        settings = self._settings
        if not settings.fax_app_may_read(str(tenant_id), mailbox.address):
            return None
        inbox = GraphAppFaxMailbox(
            tenant_id=settings.graph_tenant_id,
            client_id=settings.graph_client_id,
            client_secret=settings.graph_client_secret,
            mailbox=mailbox.address,
            folder=mailbox.folder,
            lookback_days=settings.intake_fax_lookback_days,
        )
        return inbox if inbox.configured else None


class LeadWorkItems:
    """A lead email becomes a "Needs you" item for a person. The summary names only the
    mailbox; who wrote and what they wrote go in the item's details, sealed where kept."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def lead_mail(self, tenant_id: UUID, mailbox: Mailbox, mail: FaxMail) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=tenant_id,
                kind=LEAD_MAIL,
                record_type=MAILBOX_RECORD,
                record_id=mailbox.id,
                summary=f"A new lead email arrived in {mailbox.address}. Read it and decide."[:500],
                raised_by="lead_mail",
                raised_by_module="integrations",
                opened_at=utcnow(),
                details={
                    "mailbox_id": str(mailbox.id),
                    "message_id": mail.message_id,
                    "from": mail.from_address,
                    "subject": mail.subject,
                    "preview": mail.body[:2000],
                    "received_at": mail.received_at.isoformat(),
                },
                source="integrations",
            )
        )


def lead_mail_reader(
    session: AsyncSession,
    settings: Settings,
    *,
    opener: MailOpener | None = None,
    needs_you: LeadNeedsYou | None = None,
) -> LeadMailReader:
    return LeadMailReader(
        mailbox_service(session, settings),
        opener if opener is not None else GraphMailOpener(settings),
        needs_you if needs_you is not None else LeadWorkItems(session),
    )


async def read_lead_mail(session: AsyncSession, settings: Settings, tenant_id: UUID) -> int:
    """Read the organization's switched-on lead mailbox, for the scheduled job."""
    return (await lead_mail_reader(session, settings).read(tenant_id)).raised


async def prune_call_log(settings: Settings) -> int:
    session = get_databases(settings).platform()
    try:
        removed = await CallLogService(SqlCallLog(session)).prune()
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()
    log.info("integration_log.pruned", removed=removed)
    return removed
