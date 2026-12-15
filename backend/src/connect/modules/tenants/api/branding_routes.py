"""Branding, the portal address and short links for an organization (final parity).

Seeing them needs `organization.setup` read; changing them needs it at write. Following
a short link is public: `GET /public/go/{code}` answers only where the link goes inside
our own apps, or that it does not work. It says nothing about the organization.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Path
from pydantic import BaseModel, Field

from connect.modules.tenants.application.branding import OrganizationLook
from connect.modules.tenants.domain.branding import (
    CODE_LENGTH,
    Branding,
    ShortLink,
    check_code,
    contrast_ink,
)
from connect.modules.tenants.infrastructure.branding_repository import (
    SqlBrandingStore,
    SqlLinkRegistry,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import ORGANIZATION_SETUP, Level
from connect.platform.security.policies import require_tenant_access

router = APIRouter(prefix="/tenants/{tenant_id}/organization", tags=["organization look"])
public_router = APIRouter(prefix="/public/go", tags=["organization look"])

SEE = needs(ORGANIZATION_SETUP, Level.READ, staff=True)
CHANGE = needs(ORGANIZATION_SETUP, Level.WRITE, staff=True)


@dataclass(frozen=True, slots=True)
class LookClient:
    tenant_id: UUID
    user_id: UUID
    look: OrganizationLook
    registry: SqlLinkRegistry
    settings: Settings


async def get_look(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> AsyncIterator[LookClient]:
    if principal.kind != "staff":
        require_tenant_access(principal, tenant_id)
    databases = get_databases(settings)
    platform = databases.platform()
    try:
        async with databases.tenant(tenant_id) as session:
            try:
                yield LookClient(
                    tenant_id,
                    principal.user_id,
                    OrganizationLook(SqlBrandingStore(session)),
                    SqlLinkRegistry(platform),
                    settings,
                )
                await platform.commit()
                await session.commit()
            except Exception:
                await session.rollback()
                raise
    except Exception:
        await platform.rollback()
        raise
    finally:
        await platform.close()


Client = Annotated[LookClient, Depends(get_look)]


def _app_origin(settings: Settings) -> str:
    """The main app's address people open (the first web origin)."""
    first = (settings.cors_origins.split(",") or [""])[0].strip()
    return first.rstrip("/")


class OrganizationBrandingModel(BaseModel):
    display_name: str
    accent_color: str
    accent_ink: str
    """Black or white: the text colour that reads on the accent colour."""
    support_email: str
    support_phone: str
    portal_welcome: str
    portal_url: str
    """Where patients sign in to this organization's portal."""
    short_link_base: str
    custom_domain_note: str

    @classmethod
    def of(cls, branding: Branding, client: LookClient) -> OrganizationBrandingModel:
        origin = _app_origin(client.settings)
        return cls(
            display_name=branding.display_name,
            accent_color=branding.accent_color,
            accent_ink=contrast_ink(branding.accent_color) if branding.accent_color else "",
            support_email=branding.support_email,
            support_phone=branding.support_phone,
            portal_welcome=branding.portal_welcome,
            portal_url=f"{origin}/p/portal/{client.tenant_id}",
            short_link_base=f"{origin}/p/go/",
            custom_domain_note=(
                "A web address of your own (like portal.example.com) needs a DNS change; "
                "ask our team."
            ),
        )


class OrganizationBrandingBody(BaseModel):
    display_name: str = Field(default="", max_length=120)
    accent_color: str = Field(default="", max_length=7)
    support_email: str = Field(default="", max_length=254)
    support_phone: str = Field(default="", max_length=25)
    portal_welcome: str = Field(default="", max_length=300)


class OrganizationShortLinkModel(BaseModel):
    code: str
    url: str
    target: str
    label: str
    created_at: datetime
    expires_at: datetime | None
    disabled: bool
    works: bool
    uses: int

    @classmethod
    def of(cls, link: ShortLink, client: LookClient) -> OrganizationShortLinkModel:
        return cls(
            code=link.code,
            url=f"{_app_origin(client.settings)}/p/go/{link.code}",
            target=link.target,
            label=link.label,
            created_at=link.created_at,
            expires_at=link.expires_at,
            disabled=link.disabled,
            works=link.works(utcnow()),
            uses=link.uses,
        )


class OrganizationShortLinkBody(BaseModel):
    target: str = Field(min_length=3, max_length=500)
    """A page of our own apps: starts with /p/ or /app/."""
    label: str = Field(default="", max_length=120)
    days: int | None = Field(default=None, ge=1, le=3650)


class OrganizationShortLinkSwitchBody(BaseModel):
    on: bool


@router.get("/branding", **SEE)
async def get_organization_branding(client: Client) -> OrganizationBrandingModel:
    return OrganizationBrandingModel.of(await client.look.branding(client.tenant_id), client)


@router.put("/branding", **CHANGE)
async def save_organization_branding(
    body: OrganizationBrandingBody, client: Client
) -> OrganizationBrandingModel:
    saved = await client.look.save_branding(
        client.tenant_id,
        client.user_id,
        Branding(
            display_name=body.display_name,
            accent_color=body.accent_color,
            support_email=body.support_email,
            support_phone=body.support_phone,
            portal_welcome=body.portal_welcome,
        ),
    )
    return OrganizationBrandingModel.of(saved, client)


@router.get("/short-links", **SEE)
async def list_organization_short_links(client: Client) -> list[OrganizationShortLinkModel]:
    return [
        OrganizationShortLinkModel.of(link, client)
        for link in await client.look.links(client.tenant_id)
    ]


@router.post("/short-links", status_code=201, **CHANGE)
async def add_organization_short_link(
    body: OrganizationShortLinkBody, client: Client
) -> OrganizationShortLinkModel:
    made = await client.look.add_link(
        client.tenant_id,
        client.user_id,
        client.registry,
        target=body.target,
        label=body.label,
        days=body.days,
    )
    return OrganizationShortLinkModel.of(made, client)


@router.post("/short-links/{code}/switch", **CHANGE)
async def switch_organization_short_link(
    code: str, body: OrganizationShortLinkSwitchBody, client: Client
) -> OrganizationShortLinkModel:
    changed = await client.look.switch_link(client.tenant_id, code[:20], on=body.on)
    return OrganizationShortLinkModel.of(changed, client)


class OrganizationShortLinkTarget(BaseModel):
    target: str


@public_router.get("/{code}")
async def follow_short_link(
    code: Annotated[str, Path(min_length=CODE_LENGTH, max_length=CODE_LENGTH)],
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> OrganizationShortLinkTarget:
    """Where a short link goes: a page of our own apps. The same answer for an unknown,
    expired or switched-off link."""
    try:
        cleaned = check_code(code)
    except ValidationError as error:
        raise NotFoundError("this link does not work") from error
    databases = get_databases(settings)
    platform = databases.platform()
    try:
        tenant_id = await SqlLinkRegistry(platform).owner(cleaned)
    finally:
        await platform.close()
    if tenant_id is None:
        raise NotFoundError("this link does not work")
    async with databases.tenant(tenant_id) as session:
        target = await OrganizationLook(SqlBrandingStore(session)).follow(tenant_id, cleaned)
        await session.commit()
    if target is None:
        raise NotFoundError("this link does not work")
    return OrganizationShortLinkTarget(target=target)
