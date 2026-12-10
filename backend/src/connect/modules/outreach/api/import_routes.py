"""Sam's living-list routes: import batches and re-import comparisons, organizations, and
do-not-contact for a whole organization or email domain.

`/tenants/{id}/sales-agent/imports`, `/orgs`, `/domains/do-not-contact` and
`/leads/{lead_id}/sources`. Seeing them needs `sales_agent.leads` (read); changing anything
needs it with write, like the Leads tab. The Leads tab's own import routes are unchanged.
"""

from __future__ import annotations

import base64
import binascii
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.outreach.api.dependencies import ClientSales, get_paid_sales
from connect.modules.outreach.api.permissions import CHANGE_LEADS, SEE_LEADS
from connect.modules.outreach.domain.imports import (
    APPLICABLE,
    DETAIL_NAMES,
    DIFF_KINDS,
    DIFF_NAMES,
    IMPORT_FIELDS,
    DiffItem,
    FieldSource,
    ImportBatch,
    MappingProfile,
)
from connect.modules.outreach.domain.lead import Lead
from connect.modules.outreach.domain.orgs import Org
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/sales-agent", tags=["sales-agent"])

Client = Annotated[ClientSales, Depends(get_paid_sales)]

ORIGIN_NAMES = {
    "leads": "Leads tab",
    "campaigns": "Campaigns",
    "imports": "Imports",
}


class ImportFileBody(BaseModel):
    """A file the browser read, as base64 (at most 5 MB before encoding), and where it
    comes from."""

    filename: str = Field(max_length=255)
    content: str = Field(max_length=7_000_000)
    # The source's name, e.g. "Weekly list from Acme Data". Its saved column mapping is
    # used, and the mapping is saved for it when the import is applied.
    source_name: str = Field(default="", max_length=120)
    # What each column holds, in order. None uses the saved mapping or Sam's reading.
    mapping: list[str] | None = Field(default=None, max_length=60)
    # A campaign that is not running, for new people to join.
    campaign_id: UUID | None = None

    def data(self) -> bytes:
        try:
            return base64.b64decode(self.content, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValidationError("the file did not arrive whole. Try again") from exc


class ImportApplyBody(BaseModel):
    # Whole groups to apply: new, changed, now_eligible, conflict.
    groups: list[str] = Field(default_factory=list, max_length=10)
    # Single rows to apply, by their key.
    keys: list[str] = Field(default_factory=list, max_length=5000)


class DiffChangeResponse(BaseModel):
    field: str
    label: str
    before: str
    after: str


class DiffItemResponse(BaseModel):
    key: str
    kind: str
    email: str
    name: str
    org: str
    reason: str
    can_apply: bool
    lead_id: UUID | None
    row: int
    changes: list[DiffChangeResponse]
    # Why the person may have moved to another organization, or "".
    moved: str
    applied: bool

    @classmethod
    def of(cls, item: DiffItem) -> DiffItemResponse:
        return cls(
            key=item.key,
            kind=item.kind,
            email=item.email,
            name=item.name,
            org=item.org,
            reason=item.reason,
            can_apply=item.can_apply,
            lead_id=item.lead_id,
            row=item.row,
            changes=[
                DiffChangeResponse(
                    field=change.field,
                    label=DETAIL_NAMES.get(change.field, change.field),
                    before=change.before,
                    after=change.after,
                )
                for change in item.changes
            ],
            moved=item.moved,
            applied=item.applied,
        )


class DiffGroupResponse(BaseModel):
    kind: str
    name: str
    count: int
    # Whether this group can be applied (the others are shown so nothing is silent).
    can_apply: bool


class ImportBatchResponse(BaseModel):
    id: UUID
    origin: str
    origin_name: str
    filename: str
    state: str
    created_at: datetime
    applied_at: datetime | None
    source_name: str
    # A saved column mapping was used for this file.
    profile_used: bool
    campaign_id: UUID | None
    counts: dict[str, int]
    headers: list[str]
    mapping: list[str]
    # Why the mapping needs a look, or "".
    structure_note: str
    groups: list[DiffGroupResponse]
    items: list[DiffItemResponse]

    @classmethod
    def of(cls, batch: ImportBatch) -> ImportBatchResponse:
        visible = [item for item in batch.diff if item.kind != "unchanged"]
        return cls(
            id=batch.id,
            origin=batch.origin,
            origin_name=ORIGIN_NAMES.get(batch.origin, batch.origin),
            filename=batch.filename,
            state=batch.state,
            created_at=batch.created_at,
            applied_at=batch.applied_at,
            source_name=batch.source_name,
            profile_used=batch.profile_id is not None,
            campaign_id=batch.campaign_id,
            counts=batch.counts,
            headers=list(batch.headers),
            mapping=list(batch.mapping),
            structure_note=batch.structure_note,
            groups=[
                DiffGroupResponse(
                    kind=kind,
                    name=DIFF_NAMES[kind],
                    count=batch.counts.get(kind, 0),
                    can_apply=kind in APPLICABLE,
                )
                for kind in DIFF_KINDS
            ]
            if batch.origin == "imports"
            else [],
            items=[DiffItemResponse.of(item) for item in visible],
        )


class ImportBatchListResponse(BaseModel):
    items: list[ImportBatchResponse]
    # What each column can hold, for the mapping choices.
    fields: list[str]


class MappingProfileResponse(BaseModel):
    id: UUID
    name: str
    headers: list[str]
    mapping: list[str]
    updated_at: datetime

    @classmethod
    def of(cls, profile: MappingProfile) -> MappingProfileResponse:
        return cls(
            id=profile.id,
            name=profile.name,
            headers=list(profile.headers),
            mapping=list(profile.mapping),
            updated_at=profile.updated_at,
        )


class MappingProfileListResponse(BaseModel):
    items: list[MappingProfileResponse]


class OrgResponse(BaseModel):
    id: UUID
    name: str
    domain: str
    do_not_contact: bool
    people: int

    @classmethod
    def of(cls, org: Org) -> OrgResponse:
        return cls(
            id=org.id,
            name=org.name,
            domain=org.domain,
            do_not_contact=org.do_not_contact,
            people=org.people,
        )


class OrgPageResponse(BaseModel):
    items: list[OrgResponse]
    total: int


class OrgPersonResponse(BaseModel):
    id: UUID
    email: str
    name: str
    title: str
    status: str
    moved: str

    @classmethod
    def of(cls, lead: Lead) -> OrgPersonResponse:
        return cls(
            id=lead.id,
            email=lead.email,
            name=f"{lead.first_name} {lead.last_name}".strip(),
            title=lead.title,
            status=lead.status,
            moved=lead.moved,
        )


class OrgDetailResponse(BaseModel):
    org: OrgResponse
    people: list[OrgPersonResponse]


class OrgStopBody(BaseModel):
    stop: bool


class DomainStopBody(BaseModel):
    domain: str = Field(max_length=255)
    stop: bool


class DomainListResponse(BaseModel):
    domains: list[str]


class LeadSourceResponse(BaseModel):
    batch_id: UUID
    field: str
    label: str
    source_value: str
    normalised_value: str
    certainty: str

    @classmethod
    def of(cls, source: FieldSource) -> LeadSourceResponse:
        return cls(
            batch_id=source.batch_id,
            field=source.field,
            label=DETAIL_NAMES.get(source.field, source.field.replace("_", " ").capitalize()),
            source_value=source.source_value,
            normalised_value=source.normalised_value,
            certainty=source.certainty,
        )


class LeadSourceListResponse(BaseModel):
    items: list[LeadSourceResponse]


# Imports


@router.get("/imports", **SEE_LEADS)
async def list_sales_imports(
    client: Client,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ImportBatchListResponse:
    """Every upload, newest first: Leads tab imports, Campaigns intake and Imports."""
    found = await client.imports.batches(client.tenant_id, limit=limit, offset=offset)
    return ImportBatchListResponse(
        items=[ImportBatchResponse.of(item) for item in found], fields=list(IMPORT_FIELDS)
    )


@router.get("/imports/profiles", **SEE_LEADS)
async def list_sales_import_profiles(client: Client) -> MappingProfileListResponse:
    """Saved column mappings, one per source."""
    found = await client.imports.profiles(client.tenant_id)
    return MappingProfileListResponse(items=[MappingProfileResponse.of(item) for item in found])


@router.post("/imports/preview", **CHANGE_LEADS)
async def preview_sales_import(body: ImportFileBody, client: Client) -> ImportBatchResponse:
    """Compare a file with Sam's list: new, changed, now ready to email, needs your
    decision, stays stopped, and not in this file. Nothing about any lead changes."""
    return ImportBatchResponse.of(
        await client.imports.preview(
            client.tenant_id,
            filename=body.filename,
            data=body.data(),
            by=client.actor.user_id,
            source_name=body.source_name,
            mapping=body.mapping,
            campaign_id=body.campaign_id,
        )
    )


@router.get("/imports/{batch_id}", **SEE_LEADS)
async def get_sales_import(batch_id: UUID, client: Client) -> ImportBatchResponse:
    return ImportBatchResponse.of(await client.imports.batch(client.tenant_id, batch_id))


@router.post("/imports/{batch_id}/apply", **CHANGE_LEADS)
async def apply_sales_import(
    batch_id: UUID, body: ImportApplyBody, client: Client
) -> ImportBatchResponse:
    """Apply the accepted groups and rows. Sequences are never restarted, stopped people
    are never revived, and nobody is deleted."""
    return ImportBatchResponse.of(
        await client.imports.apply(
            client.tenant_id,
            batch_id,
            by=client.actor.user_id,
            groups=body.groups,
            keys=body.keys,
        )
    )


@router.get("/leads/{lead_id}/sources", **SEE_LEADS)
async def list_sales_lead_sources(lead_id: UUID, client: Client) -> LeadSourceListResponse:
    """Where each of this lead's details came from, file by file."""
    found = await client.imports.sources(client.tenant_id, lead_id)
    return LeadSourceListResponse(items=[LeadSourceResponse.of(item) for item in found])


# Organizations and domains


@router.get("/orgs", **SEE_LEADS)
async def list_sales_orgs(
    client: Client,
    q: Annotated[str, Query(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrgPageResponse:
    """Organizations, the ones with the most people first."""
    found, total = await client.orgs.list(client.tenant_id, query=q, limit=limit, offset=offset)
    return OrgPageResponse(items=[OrgResponse.of(item) for item in found], total=total)


@router.get("/orgs/{org_id}", **SEE_LEADS)
async def get_sales_org(org_id: UUID, client: Client) -> OrgDetailResponse:
    org, people = await client.orgs.get(client.tenant_id, org_id)
    return OrgDetailResponse(
        org=OrgResponse.of(org).model_copy(update={"people": len(people)}),
        people=[OrgPersonResponse.of(item) for item in people],
    )


@router.put("/orgs/{org_id}/do-not-contact", **CHANGE_LEADS)
async def set_sales_org_do_not_contact(
    org_id: UUID, body: OrgStopBody, client: Client
) -> OrgResponse:
    """Stop, or allow again, Sam writing to everyone at this organization."""
    return OrgResponse.of(
        await client.orgs.set_do_not_contact(
            client.tenant_id, org_id, stop=body.stop, by=client.actor.user_id
        )
    )


@router.get("/domains/do-not-contact", **SEE_LEADS)
async def list_sales_blocked_domains(client: Client) -> DomainListResponse:
    return DomainListResponse(domains=await client.orgs.blocked_domains(client.tenant_id))


@router.put("/domains/do-not-contact", **CHANGE_LEADS)
async def set_sales_domain_do_not_contact(
    body: DomainStopBody, client: Client
) -> DomainListResponse:
    """Stop, or allow again, Sam writing to every address at an email domain."""
    return DomainListResponse(
        domains=await client.orgs.set_domain(
            client.tenant_id, body.domain, stop=body.stop, by=client.actor.user_id
        )
    )
