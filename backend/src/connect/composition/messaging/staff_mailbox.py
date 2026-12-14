"""The organization's Microsoft 365 mailboxes in the app (`messaging`'s Mail).

The mailbox adapter is the platform's Entra app (the `graph_*` credentials, the same app
and token code as the fax mailbox) when its details are set: it needs Mail.ReadWrite and
Mail.Send. On a developer's machine without them, an in-memory fake stands in; anywhere
else there is none and Mail says it is not set up. Which mailbox an organization may use is
the platform's list `staff_mailbox_app_mailboxes`.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.email.fake_staff_mailbox import FakeStaffMailbox
from connect.integrations.email.graph_staff_mailbox import GraphAppStaffMailbox
from connect.integrations.ports import StaffMailbox
from connect.modules.messaging.api.mailbox_routes import MailboxRuntime
from connect.modules.messaging.application.mailboxes import MailboxService
from connect.modules.messaging.infrastructure.mailbox_repository import SqlMailboxStore
from connect.platform.config.settings import Settings


def build_staff_mailbox(settings: Settings) -> StaffMailbox | None:
    graph = GraphAppStaffMailbox(
        tenant_id=settings.graph_tenant_id,
        client_id=settings.graph_client_id,
        client_secret=settings.graph_client_secret,
    )
    if graph.configured:
        return graph
    return FakeStaffMailbox() if settings.env == "local" else None


def build_mailbox_runtime(settings: Settings, mail: StaffMailbox | None = None) -> MailboxRuntime:
    adapter = mail if mail is not None else build_staff_mailbox(settings)

    def allowed(tenant_id: UUID, address: str) -> bool:
        return settings.staff_mailbox_allowed(str(tenant_id), address)

    def service(session: AsyncSession) -> MailboxService:
        return MailboxService(SqlMailboxStore(session), adapter, allowed=allowed)

    return MailboxRuntime(service=service)
