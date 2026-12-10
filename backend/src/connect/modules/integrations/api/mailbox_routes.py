"""The organization's mailboxes over HTTP: list, add, choose the folder, test the
connection, switch on or off.

Looking needs `integrations.see`; everything else `integrations.settings.change`
(administrators by default). No route takes a password or a secret: the platform's mail
app is set up by our staff. Nothing is deleted; a mailbox not wanted is switched off.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.integrations.api.permissions import SEE, SETTINGS
from connect.modules.integrations.application.mailboxes import MailboxService
from connect.modules.integrations.domain.mailboxes import (
    NOT_SET_UP_ALLOWED,
    NOT_SET_UP_APP,
    PURPOSES,
    Mailbox,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/integrations/mailboxes", tags=["integrations"])


@dataclass(frozen=True, slots=True)
class MailboxRuntime:
    service: Callable[[AsyncSession], MailboxService]


@dataclass(frozen=True, slots=True)
class MailboxClient:
    tenant_id: UUID
    user_id: UUID
    mailboxes: MailboxService


def get_mailbox_runtime(request: Request) -> MailboxRuntime:
    runtime = getattr(request.app.state, "integration_mailboxes", None)
    if not isinstance(runtime, MailboxRuntime):
        raise ServiceUnavailableError("mailboxes are not configured")
    return runtime


async def get_mailboxes(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[MailboxRuntime, Depends(get_mailbox_runtime)],
) -> AsyncIterator[MailboxClient]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to set up mailboxes")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield MailboxClient(tenant_id, principal.user_id, runtime.service(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Client = Annotated[MailboxClient, Depends(get_mailboxes)]


class IntegrationsMailboxModel(BaseModel):
    id: UUID
    purpose: str
    purpose_label: str
    address: str
    folder: str
    """Empty: the Inbox."""
    enabled: bool
    checked_at: datetime | None
    check_state: str
    """never, ok, failed or not_set_up."""
    check_problem: str
    """Why the last check failed, in plain words."""
    folders: list[str]
    setup: str
    """Empty when the platform may read it; else why it is not set up."""
    updated_at: datetime

    @classmethod
    def of(cls, mailbox: Mailbox, service: MailboxService) -> IntegrationsMailboxModel:
        setup = ""
        if not service.app_set_up:
            setup = NOT_SET_UP_APP
        elif not service.allowed(mailbox.tenant_id, mailbox.address):
            setup = NOT_SET_UP_ALLOWED
        return cls(
            id=mailbox.id,
            purpose=mailbox.purpose,
            purpose_label=PURPOSES[mailbox.purpose],
            address=mailbox.address,
            folder=mailbox.folder,
            enabled=mailbox.enabled,
            checked_at=mailbox.checked_at,
            check_state=mailbox.check_state,
            check_problem=mailbox.check_problem,
            folders=list(mailbox.folders),
            setup=setup,
            updated_at=mailbox.updated_at,
        )


class IntegrationsMailboxesResponse(BaseModel):
    mailboxes: list[IntegrationsMailboxModel]
    purposes: dict[str, str]
    app_set_up: bool
    """Whether the platform's Microsoft 365 app is connected (staff do this)."""
    needs_owner_account: str
    """What reading real mailboxes still needs, in plain words; empty when nothing."""


class IntegrationsMailboxAddBody(BaseModel):
    purpose: Literal["fax", "intake", "leads"]
    address: str = Field(min_length=3, max_length=254)
    folder: str = Field(default="", max_length=200)


class IntegrationsMailboxChangeBody(BaseModel):
    folder: str = Field(default="", max_length=200)


class IntegrationsMailboxSwitchBody(BaseModel):
    enabled: bool


@router.get("", **SEE)
async def list_integrations_mailboxes(client: Client) -> IntegrationsMailboxesResponse:
    service = client.mailboxes
    found = await service.list(client.tenant_id)
    return IntegrationsMailboxesResponse(
        mailboxes=[IntegrationsMailboxModel.of(m, service) for m in found],
        purposes={str(k): v for k, v in PURPOSES.items()},
        app_set_up=service.app_set_up,
        needs_owner_account="" if service.app_set_up else NOT_SET_UP_APP,
    )


@router.post("", **SETTINGS)
async def add_integrations_mailbox(
    body: IntegrationsMailboxAddBody, client: Client
) -> IntegrationsMailboxModel:
    added = await client.mailboxes.add(
        client.tenant_id,
        purpose=body.purpose,
        address=body.address,
        folder=body.folder,
        by=client.user_id,
    )
    return IntegrationsMailboxModel.of(added, client.mailboxes)


@router.put("/{mailbox_id}", **SETTINGS)
async def change_integrations_mailbox(
    mailbox_id: UUID, body: IntegrationsMailboxChangeBody, client: Client
) -> IntegrationsMailboxModel:
    saved = await client.mailboxes.change(
        client.tenant_id, mailbox_id, folder=body.folder, by=client.user_id
    )
    return IntegrationsMailboxModel.of(saved, client.mailboxes)


@router.post("/{mailbox_id}/test", **SETTINGS)
async def test_integrations_mailbox(mailbox_id: UUID, client: Client) -> IntegrationsMailboxModel:
    """Test the connection now: the mailbox's folders are read; nothing in it changes."""
    checked = await client.mailboxes.check(client.tenant_id, mailbox_id)
    return IntegrationsMailboxModel.of(checked, client.mailboxes)


@router.post("/{mailbox_id}/switch", **SETTINGS)
async def switch_integrations_mailbox(
    mailbox_id: UUID, body: IntegrationsMailboxSwitchBody, client: Client
) -> IntegrationsMailboxModel:
    saved = await client.mailboxes.switch(
        client.tenant_id, mailbox_id, enabled=body.enabled, by=client.user_id
    )
    return IntegrationsMailboxModel.of(saved, client.mailboxes)
