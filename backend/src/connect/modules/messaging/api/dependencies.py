"""Composition root for the messaging routes.

The host builds one `MessagingRuntime` per process. It says how to build the messaging
service on a tenant's session, with the contacts consent, the default branch's time zone,
the provider and every module's templates wired, so this module imports no other module.
"""

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import ProviderWebhooks
from connect.modules.messaging.application.recipients import RecipientGate
from connect.modules.messaging.application.service import MessagingService
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access


@dataclass(frozen=True, slots=True)
class MessagingRuntime:
    # Messaging on a tenant's session, with what it reads from other modules.
    service: Callable[[AsyncSession], MessagingService]
    # The same, with the modules that take a reply to their question wired (resupply's),
    # for the provider's inbound webhook. None: replies are kept and passed to nobody.
    with_replies: Callable[[AsyncSession], MessagingService] | None = None
    # The provider's webhooks and their signature. None: every webhook is refused.
    webhooks: ProviderWebhooks | None = None
    # The API's public address, which the provider signs.
    public_url: str = ""
    # The key a document's secure link is signed with. Empty: no link opens.
    link_key: bytes = b""
    # The recipient check before patient data leaves, on a tenant's session, with every
    # channel's sends for its preview. None: its routes answer "not set up".
    recipients: Callable[[AsyncSession], RecipientGate] | None = None

    def webhook_url(self, tenant_id: UUID, kind: str) -> str:
        """The organization's own address for the provider's inbound texts (`inbound`) or
        delivery reports (`status`), as the provider signs it."""
        return f"{self.public_url.rstrip('/')}/api/v1/messaging/provider/{tenant_id}/{kind}"


@dataclass(frozen=True, slots=True)
class MessagingClient:
    """Messaging for one signed-in person of one organization."""

    tenant_id: UUID
    user_id: UUID
    messaging: MessagingService
    runtime: MessagingRuntime | None = None


def get_messaging_runtime(request: Request) -> MessagingRuntime:
    runtime = getattr(request.app.state, "messaging", None)
    if not isinstance(runtime, MessagingRuntime):
        raise ServiceUnavailableError("messaging is not configured")
    return runtime


async def get_messaging(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[MessagingRuntime, Depends(get_messaging_runtime)],
) -> AsyncIterator[MessagingClient]:
    """For an organization's own people. The tenant in the path must be one the signed-in
    person belongs to; the browser's word for it is never enough."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use messaging")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield MessagingClient(
                tenant_id=tenant_id,
                user_id=principal.user_id,
                messaging=runtime.service(session),
                runtime=runtime,
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise
