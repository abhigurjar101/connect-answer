"""Payer and plan master data over HTTP (t_0107): the history of a payer, plan,
administrator or network; a payer's end date; plan administrators and provider networks; the
ids other systems know a record by; and the payer portal and integration directory.

Looking needs `coverage.see`; changing needs `coverage.change`, as for payers and plans.
Nothing is deleted: an administrator, network or source id is switched off.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field

from connect.modules.coverage.api.dependencies import CoverageClient, get_coverage
from connect.modules.coverage.api.permissions import CHANGE, SEE
from connect.modules.coverage.api.routes import CoveragePayerModel, CoveragePayerRouteIdsModel
from connect.modules.coverage.application.master import DirectoryEntry
from connect.modules.coverage.domain.master import (
    PARTY_KIND_LABEL,
    HistoryLine,
    PlanParty,
    SourceId,
    TypedDetail,
)
from connect.platform.common.time import utcnow

router = APIRouter(prefix="/tenants/{tenant_id}/coverage", tags=["coverage"])

Client = Annotated[CoverageClient, Depends(get_coverage)]
PayerId = Annotated[str, Path(min_length=1, max_length=40)]
PartyKindName = Literal["administrator", "network"]
MappedKindName = Literal["payer", "plan", "administrator", "network"]


# ---- history ------------------------------------------------------------------------------


class CoverageFieldChangeModel(BaseModel):
    field: str
    before: str
    after: str


class CoverageHistoryLineModel(BaseModel):
    id: UUID
    entity_kind: str
    entity_key: str
    at: datetime
    by: UUID | None
    action: str
    changes: list[CoverageFieldChangeModel]
    note: str

    @classmethod
    def of(cls, line: HistoryLine) -> CoverageHistoryLineModel:
        return cls(
            id=line.id,
            entity_kind=line.entity_kind,
            entity_key=line.entity_key,
            at=line.at,
            by=line.by,
            action=line.action,
            changes=[
                CoverageFieldChangeModel(field=c.field, before=c.before, after=c.after)
                for c in line.changes
            ],
            note=line.note,
        )


class CoverageHistoryResponse(BaseModel):
    lines: list[CoverageHistoryLineModel]


@router.get("/payers/{payer_id}/history", **SEE)
async def coverage_payer_history(payer_id: PayerId, client: Client) -> CoverageHistoryResponse:
    """Each change of the payer, newest first: the fields that changed, before and after."""
    payer = await client.payers.existing(client.tenant_id, payer_id)
    lines = await client.need_history().of(client.tenant_id, "payer", payer.payer_id)
    return CoverageHistoryResponse(lines=[CoverageHistoryLineModel.of(x) for x in lines])


@router.get("/plans/{plan_id}/history", **SEE)
async def coverage_plan_history(plan_id: UUID, client: Client) -> CoverageHistoryResponse:
    plan = await client.need_plans().plan(client.tenant_id, plan_id)
    lines = await client.need_history().of(client.tenant_id, "plan", str(plan.id))
    return CoverageHistoryResponse(lines=[CoverageHistoryLineModel.of(x) for x in lines])


@router.get("/plan-parties/{party_id}/history", **SEE)
async def coverage_plan_party_history(party_id: UUID, client: Client) -> CoverageHistoryResponse:
    party = await client.need_parties().party(client.tenant_id, party_id)
    lines = await client.need_history().of(client.tenant_id, party.kind, str(party.id))
    return CoverageHistoryResponse(lines=[CoverageHistoryLineModel.of(x) for x in lines])


# ---- a payer's end date -------------------------------------------------------------------


class CoveragePayerEndDateBody(BaseModel):
    end_date: date | None = None
    """The day the payer stops being used. Empty: no end date."""
    note: str = Field(default="", max_length=1000)


@router.put("/payers/{payer_id}/end-date", **CHANGE)
async def set_coverage_payer_end_date(
    payer_id: PayerId, body: CoveragePayerEndDateBody, client: Client
) -> CoveragePayerModel:
    """Informational: an end date does not change matching or what is offered."""
    payer = await client.payers.set_end_date(
        client.tenant_id, payer_id, body.end_date, by=client.user_id, note=body.note
    )
    return CoveragePayerModel.of(payer)


# ---- administrators and networks ----------------------------------------------------------


class CoveragePlanPartyBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    code: str = Field(default="", max_length=45)
    phone: str = Field(default="", max_length=30)
    website: str = Field(default="", max_length=300)
    notes: str = Field(default="", max_length=1000)
    active: bool = True

    def party(self, tenant_id: UUID, kind: PartyKindName) -> PlanParty:
        now = utcnow()
        return PlanParty(
            id=UUID(int=0),
            tenant_id=tenant_id,
            kind=kind,
            name=self.name,
            created_at=now,
            updated_at=now,
            code=self.code,
            phone=self.phone,
            website=self.website,
            notes=self.notes,
            active=self.active,
        )


class CoveragePlanPartyAddBody(CoveragePlanPartyBody):
    kind: PartyKindName


class CoveragePlanPartyModel(BaseModel):
    id: UUID
    kind: PartyKindName
    kind_label: str
    name: str
    code: str
    phone: str
    website: str
    notes: str
    active: bool
    source: str
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, party: PlanParty) -> CoveragePlanPartyModel:
        return cls(
            id=party.id,
            kind=party.kind,
            kind_label=PARTY_KIND_LABEL[party.kind],
            name=party.name,
            code=party.code,
            phone=party.phone,
            website=party.website,
            notes=party.notes,
            active=party.active,
            source=party.source,
            created_at=party.created_at,
            updated_at=party.updated_at,
        )


class CoveragePlanPartiesResponse(BaseModel):
    parties: list[CoveragePlanPartyModel]


@router.get("/plan-parties", **SEE)
async def list_coverage_plan_parties(
    client: Client,
    kind: Annotated[PartyKindName | None, Query()] = None,
    inactive: bool = True,
) -> CoveragePlanPartiesResponse:
    """Plan administrators and provider networks, active ones first."""
    found = await client.need_parties().parties(
        client.tenant_id, kind=kind, include_inactive=inactive
    )
    return CoveragePlanPartiesResponse(parties=[CoveragePlanPartyModel.of(p) for p in found])


@router.post("/plan-parties", status_code=201, **CHANGE)
async def add_coverage_plan_party(
    body: CoveragePlanPartyAddBody, client: Client
) -> CoveragePlanPartyModel:
    added = await client.need_parties().add(
        client.tenant_id, client.user_id, body.party(client.tenant_id, body.kind)
    )
    return CoveragePlanPartyModel.of(added)


@router.put("/plan-parties/{party_id}", **CHANGE)
async def change_coverage_plan_party(
    party_id: UUID, body: CoveragePlanPartyBody, client: Client
) -> CoveragePlanPartyModel:
    """Its kind stays. `active` false switches it off."""
    parties = client.need_parties()
    before = await parties.party(client.tenant_id, party_id)
    changed = await parties.change(
        client.tenant_id, client.user_id, party_id, body.party(client.tenant_id, before.kind)
    )
    return CoveragePlanPartyModel.of(changed)


# ---- source ids ---------------------------------------------------------------------------


class CoverageSourceIdBody(BaseModel):
    entity_kind: MappedKindName
    entity_key: str = Field(min_length=1, max_length=80)
    """The payer's id, or the plan's, administrator's or network's id."""
    system: str = Field(min_length=1, max_length=40)
    """The other system, such as `legacy`, `availity` or `fee_file`."""
    source_id: str = Field(min_length=1, max_length=120)
    note: str = Field(default="", max_length=500)


class CoverageSourceIdModel(BaseModel):
    id: UUID
    entity_kind: MappedKindName
    entity_key: str
    system: str
    source_id: str
    note: str
    active: bool
    created_at: datetime

    @classmethod
    def of(cls, item: SourceId) -> CoverageSourceIdModel:
        return cls(
            id=item.id,
            entity_kind=item.entity_kind,
            entity_key=item.entity_key,
            system=item.system,
            source_id=item.source_id,
            note=item.note,
            active=item.active,
            created_at=item.created_at,
        )


class CoverageSourceIdsResponse(BaseModel):
    source_ids: list[CoverageSourceIdModel]


class CoverageSourceIdNoteBody(BaseModel):
    note: str = Field(default="", max_length=1000)


class CoverageSourceIdResolved(BaseModel):
    entity_key: str | None
    """The record the id names, or none: never a guess."""


@router.get("/source-ids", **SEE)
async def list_coverage_source_ids(
    client: Client,
    entity_kind: Annotated[MappedKindName, Query()],
    entity_key: Annotated[str, Query(min_length=1, max_length=80)],
) -> CoverageSourceIdsResponse:
    found = await client.need_source_ids().of_entity(client.tenant_id, entity_kind, entity_key)
    return CoverageSourceIdsResponse(source_ids=[CoverageSourceIdModel.of(x) for x in found])


@router.get("/source-ids/resolve", **SEE)
async def resolve_coverage_source_id(
    client: Client,
    entity_kind: Annotated[MappedKindName, Query()],
    system: Annotated[str, Query(min_length=1, max_length=40)],
    source_id: Annotated[str, Query(min_length=1, max_length=120)],
) -> CoverageSourceIdResolved:
    """The record another system's id names."""
    key = await client.need_source_ids().resolve(client.tenant_id, entity_kind, system, source_id)
    return CoverageSourceIdResolved(entity_key=key)


@router.post("/source-ids", status_code=201, **CHANGE)
async def add_coverage_source_id(
    body: CoverageSourceIdBody, client: Client
) -> CoverageSourceIdModel:
    """One id of one system names one record of a kind."""
    added = await client.need_source_ids().add(
        client.tenant_id,
        client.user_id,
        entity_kind=body.entity_kind,
        entity_key=body.entity_key,
        system=body.system,
        source_id=body.source_id,
        note=body.note,
    )
    return CoverageSourceIdModel.of(added)


@router.post("/source-ids/{item_id}/switch-off", **CHANGE)
async def switch_off_coverage_source_id(
    item_id: UUID, body: CoverageSourceIdNoteBody, client: Client
) -> CoverageSourceIdModel:
    off = await client.need_source_ids().switch_off(
        client.tenant_id, client.user_id, item_id, body.note
    )
    return CoverageSourceIdModel.of(off)


# ---- the payer portal and integration directory -------------------------------------------


class CoverageTypedDetailModel(BaseModel):
    key: str
    kind: Literal["money", "percent"]
    written: str
    value: Decimal | None
    """Dollars, or the percentage (12.5 for 12.5%). Empty when it is not a number."""
    warning: str

    @classmethod
    def of(cls, item: TypedDetail) -> CoverageTypedDetailModel:
        return cls(
            key=item.key,
            kind=item.kind,
            written=item.written,
            value=item.value,
            warning=item.warning,
        )


class CoveragePayerDirectoryEntry(BaseModel):
    payer_id: str
    name: str
    active: bool
    medicare: bool
    end_date: date | None
    ended: bool
    authorization_route: str
    """How the payer takes prior authorization: availity, portal, fax, call or empty."""
    website: str
    phone: str
    fax: str
    auth_fax: str
    claims_address: str
    eligibility_payer_id: str
    """The id an eligibility check names the payer by."""
    route_ids: CoveragePayerRouteIdsModel
    portal: dict[str, str | bool | int]
    """Portal, remittance and claim submission details as written."""
    edi: list[str]
    """EDI transactions marked as supported: 837P, 837I, 835, 276."""
    source_ids: list[CoverageSourceIdModel]
    typed_details: list[CoverageTypedDetailModel]

    @classmethod
    def of(cls, entry: DirectoryEntry) -> CoveragePayerDirectoryEntry:
        payer = entry.payer
        return cls(
            payer_id=payer.payer_id,
            name=payer.name,
            active=payer.active,
            medicare=payer.medicare,
            end_date=payer.end_date,
            ended=entry.ended,
            authorization_route=payer.route,
            website=payer.website,
            phone=payer.phone,
            fax=payer.fax,
            auth_fax=payer.auth_fax,
            claims_address=payer.claims_address,
            eligibility_payer_id=payer.source_payer_id,
            route_ids=CoveragePayerRouteIdsModel(**dict(payer.route_ids)),
            portal=dict(entry.portal),
            edi=list(entry.edi),
            source_ids=[CoverageSourceIdModel.of(x) for x in entry.source_ids],
            typed_details=[CoverageTypedDetailModel.of(x) for x in entry.typed],
        )


class CoveragePayerDirectoryResponse(BaseModel):
    entries: list[CoveragePayerDirectoryEntry]
    total: int


@router.get("/payer-directory", **SEE)
async def coverage_payer_directory(
    client: Client,
    q: Annotated[str, Query(max_length=100)] = "",
    inactive: bool = False,
    portal: Annotated[str, Query(max_length=100)] = "",
) -> CoveragePayerDirectoryResponse:
    """How to reach each payer and which integrations it takes, by name. Read-only."""
    entries = await client.need_directory().entries(
        client.tenant_id, query=q, include_inactive=inactive, portal=portal
    )
    return CoveragePayerDirectoryResponse(
        entries=[CoveragePayerDirectoryEntry.of(x) for x in entries], total=len(entries)
    )
