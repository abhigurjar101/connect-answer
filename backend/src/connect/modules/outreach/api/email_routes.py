"""Several emails and groups of leads, for a tenant's signed-in people."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.outreach.api.dependencies import ClientSales, get_paid_sales
from connect.modules.outreach.api.permissions import (
    CHANGE_EMAILS,
    CHANGE_LEADS,
    SEE_EMAILS,
    SEE_LEADS,
)
from connect.modules.outreach.domain.groups import MAX_TEMPLATES, Group, SavedTemplate
from connect.modules.outreach.domain.template import (
    MAX_CHARS,
    MAX_SUBJECT,
    MAX_WORDS,
    MERGE_FIELDS,
    clean_template,
)

router = APIRouter(prefix="/tenants/{tenant_id}/sales-agent", tags=["sales-agent"])

Client = Annotated[ClientSales, Depends(get_paid_sales)]


class SavedTemplateResponse(BaseModel):
    id: UUID
    name: str
    subject: str
    body: str
    is_default: bool
    updated_at: datetime

    @classmethod
    def of(cls, template: SavedTemplate) -> SavedTemplateResponse:
        return cls(
            id=template.id,
            name=template.name,
            subject=template.subject,
            body=template.body,
            is_default=template.is_default,
            updated_at=template.updated_at,
        )


class TemplatesResponse(BaseModel):
    items: list[SavedTemplateResponse]
    max_templates: int
    merge_fields: list[str]
    max_words: int
    max_chars: int
    max_subject: int


class TemplateBody(BaseModel):
    name: str = Field(max_length=200)
    subject: str = Field(max_length=1000)
    body: str = Field(max_length=20000)


class GroupResponse(BaseModel):
    id: UUID
    name: str
    template_id: UUID | None
    size: int

    @classmethod
    def of(cls, group: Group) -> GroupResponse:
        return cls(id=group.id, name=group.name, template_id=group.template_id, size=group.size)


class GroupsResponse(BaseModel):
    items: list[GroupResponse]


class GroupBody(BaseModel):
    name: str = Field(max_length=200)
    template_id: UUID | None = None


class MembersBody(BaseModel):
    lead_ids: list[UUID] = Field(max_length=2000)


class MembersResponse(BaseModel):
    changed: int
    group: GroupResponse


async def _templates(client: ClientSales) -> TemplatesResponse:
    return TemplatesResponse(
        items=[
            SavedTemplateResponse.of(item) for item in await client.desk.templates(client.tenant_id)
        ],
        max_templates=MAX_TEMPLATES,
        merge_fields=list(MERGE_FIELDS),
        max_words=MAX_WORDS,
        max_chars=MAX_CHARS,
        max_subject=MAX_SUBJECT,
    )


@router.get("/templates", **SEE_EMAILS)
async def list_templates(client: Client) -> TemplatesResponse:
    """Up to 10 emails. The default goes to leads with no email of their own or their
    group's."""
    return await _templates(client)


@router.post("/templates", status_code=201, **CHANGE_EMAILS)
async def add_template(body: TemplateBody, client: Client) -> SavedTemplateResponse:
    return SavedTemplateResponse.of(
        await client.desk.add_template(
            client.tenant_id,
            name=body.name,
            template=clean_template(subject=body.subject, body=body.body),
            by=client.actor.user_id,
        )
    )


@router.put("/templates/{template_id}", **CHANGE_EMAILS)
async def update_template(
    template_id: UUID, body: TemplateBody, client: Client
) -> SavedTemplateResponse:
    return SavedTemplateResponse.of(
        await client.desk.update_template(
            client.tenant_id,
            template_id,
            name=body.name,
            template=clean_template(subject=body.subject, body=body.body),
            by=client.actor.user_id,
        )
    )


@router.post("/templates/{template_id}/default", **CHANGE_EMAILS)
async def make_default_template(template_id: UUID, client: Client) -> TemplatesResponse:
    await client.desk.make_default(client.tenant_id, template_id)
    return await _templates(client)


@router.delete("/templates/{template_id}", **CHANGE_EMAILS)
async def delete_template(template_id: UUID, client: Client) -> TemplatesResponse:
    """Leads and groups that used this email get the default instead."""
    await client.desk.delete_template(client.tenant_id, template_id)
    return await _templates(client)


@router.get("/groups", **SEE_LEADS)
async def list_groups(client: Client) -> GroupsResponse:
    return GroupsResponse(
        items=[GroupResponse.of(item) for item in await client.desk.groups(client.tenant_id)]
    )


@router.post("/groups", status_code=201, **CHANGE_LEADS)
async def add_group(body: GroupBody, client: Client) -> GroupResponse:
    return GroupResponse.of(
        await client.desk.add_group(client.tenant_id, name=body.name, template_id=body.template_id)
    )


@router.put("/groups/{group_id}", **CHANGE_LEADS)
async def update_group(group_id: UUID, body: GroupBody, client: Client) -> GroupResponse:
    return GroupResponse.of(
        await client.desk.update_group(
            client.tenant_id, group_id, name=body.name, template_id=body.template_id
        )
    )


@router.delete("/groups/{group_id}", status_code=204, **CHANGE_LEADS)
async def delete_group(group_id: UUID, client: Client) -> None:
    """The leads stay in the list."""
    await client.desk.delete_group(client.tenant_id, group_id)


@router.post("/groups/{group_id}/members", **CHANGE_LEADS)
async def add_members(group_id: UUID, body: MembersBody, client: Client) -> MembersResponse:
    changed = await client.desk.change_members(client.tenant_id, group_id, body.lead_ids, add=True)
    return MembersResponse(
        changed=changed,
        group=GroupResponse.of(
            next(item for item in await client.desk.groups(client.tenant_id) if item.id == group_id)
        ),
    )


@router.post("/groups/{group_id}/members/remove", **CHANGE_LEADS)
async def remove_members(group_id: UUID, body: MembersBody, client: Client) -> MembersResponse:
    changed = await client.desk.change_members(client.tenant_id, group_id, body.lead_ids, add=False)
    return MembersResponse(
        changed=changed,
        group=GroupResponse.of(
            next(item for item in await client.desk.groups(client.tenant_id) if item.id == group_id)
        ),
    )
