"""The recipient check before patient data leaves, over HTTP (C0249).

- `GET /tenants/{id}/messaging/recipient-check`: the organization's switch (off for every
  organization until an administrator switches it on). `messaging.see`.
- `POST .../recipient-check/preview`: the sends of the last 30 days (and those still waiting
  to go), by email, fax, text and portal share, whose recipient is not verified: what would
  now wait for a person. Changes nothing. `messaging.see`.
- `PUT .../recipient-check`: switch it. Switching on needs the preview's count; the change
  is written to the audit log. `messaging.settings.change`.
- `POST .../recipient-check/confirm`: a person confirms a recipient (a number, an email, or
  a place for the portal), so the next send to it goes. `messaging.send`. Audited; only the
  address's keyed fingerprint is kept.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.messaging.api.dependencies import MessagingRuntime, get_messaging_runtime
from connect.modules.messaging.api.permissions import CHANGE_SETTINGS, SEE, SEND
from connect.modules.messaging.application.recipients import RecipientGate
from connect.modules.messaging.domain.recipients import (
    CHANNEL_LABEL,
    PREVIEW_DAYS,
    RECIPIENT_CHANNELS,
    RecipientPreview,
    RecipientSwitch,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

router = APIRouter(
    prefix="/tenants/{tenant_id}/messaging/recipient-check", tags=["messaging-recipients"]
)


@dataclass(frozen=True, slots=True)
class RecipientClient:
    tenant_id: UUID
    user_id: UUID
    gate: RecipientGate


async def get_recipient_client(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[MessagingRuntime, Depends(get_messaging_runtime)],
) -> AsyncIterator[RecipientClient]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use messaging")
    require_tenant_access(principal, tenant_id)
    if runtime.recipients is None:
        raise ServiceUnavailableError("the recipient check is not set up here")
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield RecipientClient(tenant_id, principal.user_id, runtime.recipients(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Client = Annotated[RecipientClient, Depends(get_recipient_client)]
ChannelKey = Literal["email", "fax", "text", "portal"]


class RecipientSwitchModel(BaseModel):
    on: bool
    """Off (every organization starts off): every send goes as before. On: a send carrying
    patient data to a recipient not in the directory, not on file and not confirmed by a
    person waits for a person."""
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, switch: RecipientSwitch) -> RecipientSwitchModel:
        return cls(on=switch.on, updated_at=switch.updated_at, updated_by=switch.updated_by)


class RecipientSwitchBody(BaseModel):
    on: bool
    previewed: int | None = Field(default=None, ge=0)
    """How many sends the preview said would now wait. Needed to switch it on."""


class RecipientPreviewBody(BaseModel):
    days: int = Field(default=PREVIEW_DAYS, ge=1, le=90)


class PreviewChannelModel(BaseModel):
    key: ChannelKey
    label: str
    count: int


class PreviewSendModel(BaseModel):
    ref: str
    channel: ChannelKey
    module: str
    at: datetime
    status: str
    recipient: str
    """Masked: the last four digits of a number, the first letter and domain of an email."""
    record_type: str
    record_id: UUID | None


class RecipientPreviewModel(BaseModel):
    since: datetime
    looked_at: int
    would_wait: int
    channels: list[PreviewChannelModel]
    sends: list[PreviewSendModel]
    """Up to 50, newest first."""
    words: str

    @classmethod
    def of(cls, found: RecipientPreview) -> RecipientPreviewModel:
        return cls(
            since=found.since,
            looked_at=found.looked_at,
            would_wait=found.would_wait,
            channels=[
                PreviewChannelModel(key=c, label=CHANNEL_LABEL[c], count=found.by_channel.get(c, 0))
                for c in RECIPIENT_CHANNELS
            ],
            sends=[
                PreviewSendModel(
                    ref=s.ref,
                    channel=s.channel,
                    module=s.module,
                    at=s.at,
                    status=s.status,
                    recipient=s.recipient,
                    record_type=s.record_type,
                    record_id=s.record_id,
                )
                for s in found.sends
            ],
            words=found.words,
        )


class RecipientConfirmBody(BaseModel):
    channel: ChannelKey
    address: str = Field(min_length=1, max_length=254)
    """The number, the email, or the directory place's id for the portal."""
    note: str = Field(default="", max_length=500)


class RecipientConfirmedModel(BaseModel):
    channel: ChannelKey
    verified_by: str


@router.get("", **SEE)
async def get_recipient_check(client: Client) -> RecipientSwitchModel:
    return RecipientSwitchModel.of(await client.gate.switch(client.tenant_id))


@router.post("/preview", **SEE)
async def preview_recipient_check(
    body: RecipientPreviewBody, client: Client
) -> RecipientPreviewModel:
    """What switching the check on would have held: changes nothing."""
    return RecipientPreviewModel.of(await client.gate.preview(client.tenant_id, days=body.days))


@router.put("", **CHANGE_SETTINGS)
async def save_recipient_check(body: RecipientSwitchBody, client: Client) -> RecipientSwitchModel:
    """Switch the check. Switching on needs the preview's count. Audited."""
    saved = await client.gate.set_switch(
        client.tenant_id, client.user_id, on=body.on, previewed=body.previewed
    )
    return RecipientSwitchModel.of(saved)


@router.post("/confirm", **SEND)
async def confirm_recipient(body: RecipientConfirmBody, client: Client) -> RecipientConfirmedModel:
    """A person confirms a recipient; the next send to it goes. Send the held message (or
    the document, or the share) again after."""
    by = await client.gate.confirm(
        client.tenant_id, client.user_id, channel=body.channel, address=body.address, note=body.note
    )
    return RecipientConfirmedModel(channel=body.channel, verified_by=by)
