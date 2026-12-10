"""Template version history and approval over HTTP (t_0107).

Every saved wording of a template (doctor requests, patient messages, any module's) is kept
as a version. Looking needs `messaging.see`; approving a version and the switch "new wording
is used only once approved" need `messaging.templates.approve`. The switch is off for every
organization; switching it on needs the preview's count and is written to the audit log.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.messaging.api.dependencies import MessagingClient, get_messaging
from connect.modules.messaging.api.permissions import APPROVE_TEMPLATES, SEE
from connect.modules.messaging.domain.template_versions import (
    STATE_LABEL,
    ApprovalSetting,
    TemplateVersion,
)

router = APIRouter(prefix="/tenants/{tenant_id}/messaging", tags=["messaging"])

Client = Annotated[MessagingClient, Depends(get_messaging)]


class TemplateVersionModel(BaseModel):
    owner: str
    key: str
    channel: str
    version: int
    body: str
    state: str
    state_label: str
    saved_at: datetime
    saved_by: UUID | None
    approved_at: datetime | None
    approved_by: UUID | None
    approval_note: str

    @classmethod
    def of(cls, v: TemplateVersion) -> TemplateVersionModel:
        return cls(
            owner=v.owner,
            key=v.key,
            channel=v.channel,
            version=v.version,
            body=v.body,
            state=v.state,
            state_label=STATE_LABEL.get(v.state, v.state),
            saved_at=v.saved_at,
            saved_by=v.saved_by,
            approved_at=v.approved_at,
            approved_by=v.approved_by,
            approval_note=v.approval_note,
        )


class TemplateVersionsResponse(BaseModel):
    versions: list[TemplateVersionModel]


class TemplateApproveBody(BaseModel):
    note: str = Field(default="", max_length=500)


class TemplateApprovalModel(BaseModel):
    approved_only: bool
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, s: ApprovalSetting) -> TemplateApprovalModel:
        return cls(approved_only=s.approved_only, updated_at=s.updated_at, updated_by=s.updated_by)


class TemplateApprovalPreviewModel(BaseModel):
    unapproved: list[TemplateVersionModel]
    """The templates in use whose wording was never approved. They keep their wording; with
    the switch on, any new change of them waits for approval."""


class TemplateApprovalBody(BaseModel):
    approved_only: bool
    previewed: int | None = Field(default=None, ge=0)
    """How many templates the preview listed. Needed to switch on."""


@router.get("/templates/{owner}/{key}/{channel}/versions", **SEE)
async def list_messaging_template_versions(
    owner: str, key: str, channel: str, client: Client
) -> TemplateVersionsResponse:
    """Every saved wording of the template, newest first, with its approval."""
    found = await client.messaging.template_versions.versions(client.tenant_id, owner, key, channel)
    return TemplateVersionsResponse(versions=[TemplateVersionModel.of(v) for v in found])


@router.post("/templates/{owner}/{key}/{channel}/versions/{version}/approve", **APPROVE_TEMPLATES)
async def approve_messaging_template_version(
    owner: str, key: str, channel: str, version: int, body: TemplateApproveBody, client: Client
) -> TemplateVersionModel:
    """Approve a version another person saved. A version waiting for approval goes into use."""
    approved = await client.messaging.template_versions.approve(
        client.tenant_id, client.user_id, owner, key, channel, version, body.note
    )
    return TemplateVersionModel.of(approved)


@router.get("/template-approval", **SEE)
async def get_messaging_template_approval(client: Client) -> TemplateApprovalModel:
    return TemplateApprovalModel.of(
        await client.messaging.template_versions.setting(client.tenant_id)
    )


@router.post("/template-approval/preview", **APPROVE_TEMPLATES)
async def preview_messaging_template_approval(client: Client) -> TemplateApprovalPreviewModel:
    """What switching on would mean. Reads only."""
    preview = await client.messaging.template_versions.preview(client.tenant_id)
    return TemplateApprovalPreviewModel(
        unapproved=[TemplateVersionModel.of(v) for v in preview.unapproved]
    )


@router.put("/template-approval", **APPROVE_TEMPLATES)
async def save_messaging_template_approval(
    body: TemplateApprovalBody, client: Client
) -> TemplateApprovalModel:
    """Switch "new wording is used only once approved". Written to the audit log."""
    saved = await client.messaging.template_versions.switch(
        client.tenant_id, client.user_id, approved_only=body.approved_only, previewed=body.previewed
    )
    return TemplateApprovalModel.of(saved)
