"""The template library over HTTP: an organization's own voice scripts and letters.

Looking and previewing needs `messaging.see`; adding, changing, going back to a version,
switching on or off and choosing the default needs `messaging.templates.change`
(administrators by default); making a letter from a contact's record, and keeping it as
the contact's document, needs `messaging.send`. Every route names the organization in the
path; a template of another organization is answered as not found. Nothing is deleted.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.messaging.api.permissions import CHANGE_TEMPLATES, SEE, SEND
from connect.modules.messaging.application.library import (
    LibraryService,
    Preview,
    TemplateDraft,
    placeholder_list,
)
from connect.modules.messaging.domain.library import (
    KINDS,
    LIMIT,
    USES,
    LibraryTemplate,
    LibraryVersion,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/messaging/library", tags=["messaging"])


@dataclass(frozen=True, slots=True)
class LibraryRuntime:
    service: Callable[[AsyncSession], LibraryService]


@dataclass(frozen=True, slots=True)
class LibraryClient:
    tenant_id: UUID
    user_id: UUID
    library: LibraryService


def get_library_runtime(request: Request) -> LibraryRuntime:
    runtime = getattr(request.app.state, "messaging_library", None)
    if not isinstance(runtime, LibraryRuntime):
        raise ServiceUnavailableError("the template library is not configured")
    return runtime


async def get_library(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[LibraryRuntime, Depends(get_library_runtime)],
) -> AsyncIterator[LibraryClient]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use templates")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield LibraryClient(tenant_id, principal.user_id, runtime.service(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Client = Annotated[LibraryClient, Depends(get_library)]
Kind = Literal["voice", "letter"]


class MessagingLibraryTemplateModel(BaseModel):
    id: UUID
    kind: str
    use: str
    use_label: str
    name: str
    title: str
    body: str
    document_kind: str
    version: int
    active: bool
    is_default: bool
    created_at: datetime
    updated_at: datetime
    updated_by: UUID | None

    @classmethod
    def of(cls, template: LibraryTemplate) -> MessagingLibraryTemplateModel:
        return cls(
            id=template.id,
            kind=template.kind,
            use=template.use,
            use_label=USES[template.kind].get(template.use, template.use),
            name=template.name,
            title=template.title,
            body=template.body,
            document_kind=template.document_kind,
            version=template.version,
            active=template.active,
            is_default=template.is_default,
            created_at=template.created_at,
            updated_at=template.updated_at,
            updated_by=template.updated_by,
        )


class MessagingLibraryVersionModel(BaseModel):
    version: int
    name: str
    title: str
    body: str
    saved_at: datetime
    saved_by: UUID | None

    @classmethod
    def of(cls, version: LibraryVersion) -> MessagingLibraryVersionModel:
        return cls(
            version=version.version,
            name=version.name,
            title=version.title,
            body=version.body,
            saved_at=version.saved_at,
            saved_by=version.saved_by,
        )


class MessagingLibraryPlaceholderModel(BaseModel):
    name: str
    label: str


class MessagingLibraryKindModel(BaseModel):
    kind: str
    uses: dict[str, str]
    placeholders: list[MessagingLibraryPlaceholderModel]
    limit: int


class MessagingLibraryResponse(BaseModel):
    templates: list[MessagingLibraryTemplateModel]
    kinds: list[MessagingLibraryKindModel]
    """What each kind is used for and the placeholders it may use."""


class MessagingLibraryVersionsResponse(BaseModel):
    versions: list[MessagingLibraryVersionModel]
    """Newest first."""


class MessagingLibraryAddBody(BaseModel):
    kind: Kind
    use: str = Field(min_length=1, max_length=40)
    name: str = Field(min_length=1, max_length=200)
    title: str = Field(default="", max_length=200)
    body: str = Field(min_length=1, max_length=9000)
    document_kind: str = Field(default="OT", max_length=20)


class MessagingLibraryChangeBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    title: str = Field(default="", max_length=200)
    body: str = Field(min_length=1, max_length=9000)
    document_kind: str = Field(default="OT", max_length=20)


class MessagingLibrarySwitchBody(BaseModel):
    active: bool


class MessagingLibraryPreviewBody(BaseModel):
    kind: Kind
    title: str = Field(default="", max_length=200)
    body: str = Field(min_length=1, max_length=9000)


class MessagingLibraryPreviewModel(BaseModel):
    title: str
    text: str
    seconds: int
    """About how long a voice takes to say it; 0 for a letter."""
    values: dict[str, str]
    """The made-up values used."""

    @classmethod
    def of(cls, preview: Preview) -> MessagingLibraryPreviewModel:
        return cls(
            title=preview.title, text=preview.text, seconds=preview.seconds, values=preview.values
        )


class MessagingLibraryLetterBody(BaseModel):
    contact_id: UUID
    order_id: UUID | None = None


class MessagingLibraryKeptModel(BaseModel):
    document_id: UUID


def _kinds() -> list[MessagingLibraryKindModel]:
    return [
        MessagingLibraryKindModel(
            kind=kind,
            uses=USES[kind],
            placeholders=[
                MessagingLibraryPlaceholderModel(name=name, label=label)
                for name, label in placeholder_list(kind)
            ],
            limit=LIMIT[kind],
        )
        for kind in KINDS
    ]


def _pdf(data: bytes, name: str) -> Response:
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in name)[:80] or "letter"
    return Response(
        data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{safe}.pdf"',
            "Cache-Control": "no-store",
        },
    )


_PDF: dict[str, Any] = {
    "response_class": Response,
    "responses": {200: {"content": {"application/pdf": {}}}},
}


@router.get("", **SEE)
async def list_messaging_library(
    client: Client, kind: Annotated[Kind | None, Query()] = None
) -> MessagingLibraryResponse:
    found = await client.library.list(client.tenant_id, kind)
    return MessagingLibraryResponse(
        templates=[MessagingLibraryTemplateModel.of(t) for t in found], kinds=_kinds()
    )


@router.post("", **CHANGE_TEMPLATES)
async def add_messaging_library_template(
    body: MessagingLibraryAddBody, client: Client
) -> MessagingLibraryTemplateModel:
    added = await client.library.add(
        client.tenant_id,
        TemplateDraft(
            kind=body.kind,
            use=body.use,
            name=body.name,
            body=body.body,
            title=body.title,
            document_kind=body.document_kind,
        ),
        by=client.user_id,
    )
    return MessagingLibraryTemplateModel.of(added)


@router.post("/preview", **SEE)
async def preview_messaging_library_template(
    body: MessagingLibraryPreviewBody, client: Client
) -> MessagingLibraryPreviewModel:
    """The wording filled with made-up values, before it is saved."""
    return MessagingLibraryPreviewModel.of(
        client.library.preview_draft(body.kind, body.body, body.title)
    )


@router.post("/preview.pdf", **_PDF, **SEE)
async def preview_messaging_library_pdf(
    body: MessagingLibraryPreviewBody, client: Client
) -> Response:
    """A letter's wording printed with made-up values."""
    return _pdf(client.library.sample_pdf(body.body, body.title), "letter-preview")


@router.get("/{template_id}", **SEE)
async def get_messaging_library_template(
    template_id: UUID, client: Client
) -> MessagingLibraryTemplateModel:
    return MessagingLibraryTemplateModel.of(await client.library.get(client.tenant_id, template_id))


@router.put("/{template_id}", **CHANGE_TEMPLATES)
async def change_messaging_library_template(
    template_id: UUID, body: MessagingLibraryChangeBody, client: Client
) -> MessagingLibraryTemplateModel:
    saved = await client.library.change(
        client.tenant_id,
        template_id,
        name=body.name,
        title=body.title,
        body=body.body,
        document_kind=body.document_kind,
        by=client.user_id,
    )
    return MessagingLibraryTemplateModel.of(saved)


@router.get("/{template_id}/versions", **SEE)
async def list_messaging_library_versions(
    template_id: UUID, client: Client
) -> MessagingLibraryVersionsResponse:
    found = await client.library.versions(client.tenant_id, template_id)
    return MessagingLibraryVersionsResponse(
        versions=[MessagingLibraryVersionModel.of(v) for v in found]
    )


@router.post("/{template_id}/versions/{version}/restore", **CHANGE_TEMPLATES)
async def restore_messaging_library_version(
    template_id: UUID, version: int, client: Client
) -> MessagingLibraryTemplateModel:
    """Go back to an earlier version; it is saved again as the newest."""
    saved = await client.library.restore(client.tenant_id, template_id, version, by=client.user_id)
    return MessagingLibraryTemplateModel.of(saved)


@router.post("/{template_id}/switch", **CHANGE_TEMPLATES)
async def switch_messaging_library_template(
    template_id: UUID, body: MessagingLibrarySwitchBody, client: Client
) -> MessagingLibraryTemplateModel:
    saved = await client.library.switch(
        client.tenant_id, template_id, active=body.active, by=client.user_id
    )
    return MessagingLibraryTemplateModel.of(saved)


@router.post("/{template_id}/default", **CHANGE_TEMPLATES)
async def make_messaging_library_default(
    template_id: UUID, client: Client
) -> MessagingLibraryTemplateModel:
    saved = await client.library.make_default(client.tenant_id, template_id, by=client.user_id)
    return MessagingLibraryTemplateModel.of(saved)


@router.post("/{template_id}/letter", **_PDF, **SEND)
async def make_messaging_library_letter(
    template_id: UUID, body: MessagingLibraryLetterBody, client: Client
) -> Response:
    """The letter filled from the contact's record (and the order's), as a PDF to look at.
    Nothing is kept."""
    template, data = await client.library.letter(
        client.tenant_id, template_id, body.contact_id, body.order_id, by=client.user_id
    )
    return _pdf(data, template.name)


@router.post("/{template_id}/letter/keep", **SEND)
async def keep_messaging_library_letter(
    template_id: UUID, body: MessagingLibraryLetterBody, client: Client
) -> MessagingLibraryKeptModel:
    """Make the letter and keep it as a document of the contact."""
    document_id = await client.library.keep_letter(
        client.tenant_id, template_id, body.contact_id, body.order_id, by=client.user_id
    )
    return MessagingLibraryKeptModel(document_id=document_id)
