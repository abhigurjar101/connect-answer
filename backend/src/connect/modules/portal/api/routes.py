"""The patient portal as the organization's people work it: a patient's access, the
invitations and links sent, the patients' requests and the settings.

Looking needs `portal.see`; switching access, inviting, withdrawing a link and deciding a
request need `portal.change`; the settings need `portal.settings.change`. Every route names
the organization in the path and the signed-in person must belong to it. A link's token is
never shown again after it is sent.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.portal.api.dependencies import PortalClient, get_portal
from connect.modules.portal.api.permissions import CHANGE, SEE, SETTINGS
from connect.modules.portal.application.ports import DetailsView, StaffView
from connect.modules.portal.domain.links import LINK_STATE_LABEL, SecureLink
from connect.modules.portal.domain.requests import (
    CARD_LABEL,
    FIELDS,
    REQUEST_KIND_LABEL,
    REQUEST_STATUS_LABEL,
    ChangeRequest,
    PortalSettings,
    RequestStatus,
)
from connect.platform.common.time import utcnow

router = APIRouter(prefix="/tenants/{tenant_id}/portal", tags=["portal"])

Client = Annotated[PortalClient, Depends(get_portal)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


class PortalLinkModel(BaseModel):
    id: UUID
    purpose: str
    created_at: datetime
    expires_at: datetime
    state: str
    state_label: str
    opened_at: datetime | None
    open_count: int
    used_at: datetime | None
    withdrawn_at: datetime | None
    created_by: UUID | None

    @classmethod
    def of(cls, link: SecureLink) -> PortalLinkModel:
        state = link.state(utcnow())
        return cls(
            id=link.id,
            purpose=link.purpose,
            created_at=link.created_at,
            expires_at=link.expires_at,
            state=state,
            state_label=LINK_STATE_LABEL[state],
            opened_at=link.opened_at,
            open_count=link.open_count,
            used_at=link.used_at,
            withdrawn_at=link.withdrawn_at,
            created_by=link.created_by,
        )


class PortalFieldModel(BaseModel):
    name: str
    label: str
    value: str


class PortalRequestModel(BaseModel):
    id: UUID
    contact_id: UUID
    kind: str
    kind_label: str
    status: str
    status_label: str
    created_at: datetime
    decided_at: datetime | None
    decided_by: UUID | None
    reason: str
    work_item_id: UUID | None
    fields: list[PortalFieldModel]
    """What the patient asked for. Shown on one request only, never in a list."""

    @classmethod
    def of(cls, request: ChangeRequest, *, with_values: bool) -> PortalRequestModel:
        labels = {**FIELDS[request.kind], **CARD_LABEL}
        return cls(
            id=request.id,
            contact_id=request.contact_id,
            kind=request.kind,
            kind_label=REQUEST_KIND_LABEL[request.kind],
            status=request.status,
            status_label=REQUEST_STATUS_LABEL[request.status],
            created_at=request.created_at,
            decided_at=request.decided_at,
            decided_by=request.decided_by,
            reason=request.reason,
            work_item_id=request.work_item_id,
            fields=[
                PortalFieldModel(name=name, label=labels.get(name, name), value=value)
                for name, value in request.values.items()
            ]
            if with_values
            else [],
        )


class PortalContactResponse(BaseModel):
    enabled: bool
    by_settings: bool
    changed_at: datetime | None
    changed_by: UUID | None
    last_sign_in_at: datetime | None
    can_text: bool
    can_email: bool
    links: list[PortalLinkModel]
    requests: list[PortalRequestModel]

    @classmethod
    def of(cls, view: StaffView) -> PortalContactResponse:
        return cls(
            enabled=view.enabled,
            by_settings=view.by_settings,
            changed_at=view.changed_at,
            changed_by=view.changed_by,
            last_sign_in_at=view.last_sign_in_at,
            can_text=view.can_text,
            can_email=view.can_email,
            links=[PortalLinkModel.of(link) for link in view.links],
            requests=[PortalRequestModel.of(r, with_values=False) for r in view.requests],
        )


@router.get("/contacts/{contact_id}", **SEE)
async def get_portal_contact(contact_id: UUID, client: Client) -> PortalContactResponse:
    """One patient's portal: whether they may sign in, when they last did, the invitations
    sent and their requests."""
    return PortalContactResponse.of(await client.portal.view(client.tenant_id, contact_id))


class PortalAccessRequest(BaseModel):
    enabled: bool


@router.put("/contacts/{contact_id}/access", **CHANGE)
async def set_portal_access(
    contact_id: UUID, body: PortalAccessRequest, client: Client
) -> PortalContactResponse:
    """Switch the portal on or off for one patient. Off ends their sessions at the next
    call."""
    return PortalContactResponse.of(
        await client.portal.set_access(client.tenant_id, client.user_id, contact_id, body.enabled)
    )


class PortalInviteRequest(BaseModel):
    channel: Literal["text", "email"]
    days: int | None = Field(default=None, ge=1, le=90)
    """How long the link works. Default 7 days."""


@router.post("/contacts/{contact_id}/invite", **CHANGE)
async def send_portal_invite(
    contact_id: UUID, body: PortalInviteRequest, client: Client
) -> PortalLinkModel:
    """Send the patient a link to the portal, by text or email, to the address on file.
    It switches the portal on for them; the patient still gives their date of birth and
    a code."""
    issued = await client.portal.invite(
        client.tenant_id, client.user_id, contact_id, channel=body.channel, days=body.days
    )
    return PortalLinkModel.of(issued.link)


@router.post("/links/{link_id}/withdraw", **CHANGE)
async def withdraw_portal_link(link_id: UUID, client: Client) -> None:
    """Stop a link sent to a patient. It cannot be started again: send a new one."""
    await client.portal.withdraw_link(client.tenant_id, client.user_id, link_id)


class PortalRequestsResponse(BaseModel):
    items: list[PortalRequestModel]
    total: int


@router.get("/requests", **SEE)
async def list_portal_requests(
    client: Client,
    status: Annotated[RequestStatus | None, Query()] = None,
    contact_id: Annotated[UUID | None, Query()] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> PortalRequestsResponse:
    """Patients' requests, newest first. What was asked for shows on one request only."""
    found, total = await client.portal.requests(
        client.tenant_id, status=status, contact_id=contact_id, limit=limit, offset=offset
    )
    return PortalRequestsResponse(
        items=[PortalRequestModel.of(r, with_values=False) for r in found], total=total
    )


class PortalDetailsModel(BaseModel):
    first_name: str
    last_name: str
    mobile: str
    phone: str
    email: str
    address: str
    address2: str
    city: str
    state: str
    zip: str

    @classmethod
    def of(cls, view: DetailsView) -> PortalDetailsModel:
        return cls(
            first_name=view.first_name,
            last_name=view.last_name,
            mobile=view.mobile,
            phone=view.phone,
            email=view.email,
            address=view.address,
            address2=view.address2,
            city=view.city,
            state=view.state,
            zip=view.zip,
        )


class PortalRequestResponse(BaseModel):
    request: PortalRequestModel
    on_file: PortalDetailsModel
    """What is on the contact now, to compare."""


@router.get("/requests/{request_id}", **SEE)
async def get_portal_request(request_id: UUID, client: Client) -> PortalRequestResponse:
    """One request, with what the patient asked for beside what is on file."""
    found = await client.portal.request(client.tenant_id, request_id)
    return PortalRequestResponse(
        request=PortalRequestModel.of(found, with_values=True),
        on_file=PortalDetailsModel.of(
            await client.portal.current(client.tenant_id, found.contact_id)
        ),
    )


class PortalDecisionRequest(BaseModel):
    approve: bool
    reason: str = Field(default="", max_length=500)
    """Needed to decline: the patient sees it."""


@router.post("/requests/{request_id}/decision", **CHANGE)
async def decide_portal_request(
    request_id: UUID, body: PortalDecisionRequest, client: Client
) -> PortalRequestModel:
    """Approve or decline. Approved details are saved to the contact; approved insurance
    is entered on the contact's coverage by the person approving."""
    done = await client.portal.decide(
        client.tenant_id, client.user_id, request_id, approve=body.approve, reason=body.reason
    )
    return PortalRequestModel.of(done, with_values=True)


class PortalKindModel(BaseModel):
    code: str
    label: str


class PortalSettingsResponse(BaseModel):
    everyone: bool
    document_kinds: list[str]
    known_kinds: list[PortalKindModel]
    updated_at: datetime | None
    updated_by: UUID | None
    pay_minimum_cents: int
    pay_fee_cents: int
    pay_fee_basis_points: int


async def _settings(client: PortalClient, saved: PortalSettings) -> PortalSettingsResponse:
    return PortalSettingsResponse(
        everyone=saved.everyone,
        document_kinds=list(saved.document_kinds),
        known_kinds=[
            PortalKindModel(code=code, label=label)
            for code, label in await client.portal.document_kinds(client.tenant_id)
        ],
        updated_at=saved.updated_at,
        updated_by=saved.updated_by,
        pay_minimum_cents=saved.pay_minimum_cents,
        pay_fee_cents=saved.pay_fee_cents,
        pay_fee_basis_points=saved.pay_fee_basis_points,
    )


@router.get("/settings", **SEE)
async def get_portal_settings(client: Client) -> PortalSettingsResponse:
    return await _settings(client, await client.portal.settings(client.tenant_id))


class PortalSettingsRequest(BaseModel):
    everyone: bool
    document_kinds: list[str] = Field(default_factory=list[str], max_length=100)


@router.put("/settings", **SETTINGS)
async def save_portal_settings(
    body: PortalSettingsRequest, client: Client
) -> PortalSettingsResponse:
    """Who may sign in (every patient unless switched off, or only those switched on) and
    which document kinds patients see. Forms waiting for a signature and signed forms are
    always shown."""
    saved = await client.portal.save_settings(
        client.tenant_id, client.user_id, everyone=body.everyone, document_kinds=body.document_kinds
    )
    return await _settings(client, saved)


class PortalPaySettingsRequest(BaseModel):
    minimum_cents: int = Field(ge=100, le=100_000)
    fee_cents: int = Field(default=0, ge=0, le=2_500)
    fee_basis_points: int = Field(default=0, ge=0, le=500)


@router.put("/settings/pay", **SETTINGS)
async def save_portal_pay_settings(
    body: PortalPaySettingsRequest, client: Client
) -> PortalSettingsResponse:
    """Paying online: the least a patient may choose to pay, and an online payment fee on
    top (none by default). The patient sees the fee before they pay."""
    saved = await client.portal.save_pay_settings(
        client.tenant_id,
        client.user_id,
        minimum_cents=body.minimum_cents,
        fee_cents=body.fee_cents,
        fee_basis_points=body.fee_basis_points,
    )
    return await _settings(client, saved)
