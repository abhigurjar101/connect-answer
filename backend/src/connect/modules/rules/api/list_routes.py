"""The list checks, the payer prescription rules switch and the diagnosis mapping drafts
(wave 3). Seeing them needs `rules.see`; setting a list check's level or drafting mappings
needs `rules.change`; the switch and its preview need `rules.approve` (the organization's
approver). Approving a mapping or a prescription rule set is the rule set flow's own route.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.rules.api.dependencies import ListsClient, get_lists
from connect.modules.rules.api.permissions import APPROVE, CHANGE, SEE
from connect.modules.rules.api.routes import RulesRuleSetModel
from connect.modules.rules.application.list_ports import SwitchState
from connect.modules.rules.application.lists import (
    Extraction,
    ListCheckRow,
    RxPreview,
)
from connect.modules.rules.domain.lists import LIST_LEVELS
from connect.modules.rules.domain.rx import RX_KEY_LABELS, RX_LEVELS

router = APIRouter(prefix="/tenants/{tenant_id}/rules/lists", tags=["rules"])

Lists = Annotated[ListsClient, Depends(get_lists)]


class ListsPublishedModel(BaseModel):
    source: str
    version: str
    effective_from: date | None


class ListsCheckModel(BaseModel):
    key: str
    label: str
    description: str
    source: str
    level: str
    levels: list[str]
    published: ListsPublishedModel | None
    needs_review: bool

    @classmethod
    def of(cls, row: ListCheckRow) -> ListsCheckModel:
        p = row.published
        return cls(
            key=row.check.key,
            label=row.check.label,
            description=row.check.description,
            source=row.check.source,
            level=row.level,
            levels=list(LIST_LEVELS),
            published=(
                ListsPublishedModel(
                    source=p.source, version=p.version, effective_from=p.effective_from
                )
                if p is not None
                else None
            ),
            needs_review=row.needs_review,
        )


class ListsChecksResponse(BaseModel):
    checks: list[ListsCheckModel]


class ListsLevelBody(BaseModel):
    level: str = Field(min_length=1, max_length=20)


class ListsSwitchModel(BaseModel):
    key: str
    on: bool
    updated_at: datetime | None
    updated_by: UUID | None

    @classmethod
    def of(cls, s: SwitchState) -> ListsSwitchModel:
        return cls(key=s.key, on=s.on, updated_at=s.updated_at, updated_by=s.updated_by)


class ListsRxChangeModel(BaseModel):
    item: str
    label: str
    before: str
    after: str


class ListsRxSetModel(BaseModel):
    rule_set_id: UUID
    name: str
    payer_id: str
    plan_id: str
    changes: list[ListsRxChangeModel]
    open_cases: int


class ListsRxPreviewModel(BaseModel):
    switch: ListsSwitchModel
    sets: list[ListsRxSetModel]
    open_cases: int
    items: dict[str, str]
    """Each prescription item's label, by key."""
    levels: list[str]

    @classmethod
    def of(cls, p: RxPreview) -> ListsRxPreviewModel:
        return cls(
            switch=ListsSwitchModel.of(p.switch),
            sets=[
                ListsRxSetModel(
                    rule_set_id=s.rule_set_id,
                    name=s.name,
                    payer_id=s.payer_id,
                    plan_id=s.plan_id,
                    changes=[
                        ListsRxChangeModel(
                            item=c.item, label=c.label, before=c.before, after=c.after
                        )
                        for c in s.changes
                    ],
                    open_cases=s.open_cases,
                )
                for s in p.sets
            ],
            open_cases=p.open_cases,
            items=dict(RX_KEY_LABELS),
            levels=list(RX_LEVELS),
        )


class ListsRxSwitchBody(BaseModel):
    on: bool
    previewed: int | None = Field(default=None, ge=0)
    """The preview's count of open cases, when switching on."""


class ListsExtractBody(BaseModel):
    hcpcs: list[str] = Field(min_length=1, max_length=50)


class ListsDraftedModel(BaseModel):
    hcpcs: str
    rule_set_id: UUID | None
    groups: int
    codes: int
    unchanged: bool


class ListsExtractionModel(BaseModel):
    drafted: list[ListsDraftedModel]
    nothing: list[str]

    @classmethod
    def of(cls, e: Extraction) -> ListsExtractionModel:
        return cls(
            drafted=[
                ListsDraftedModel(
                    hcpcs=d.hcpcs,
                    rule_set_id=d.rule_set_id,
                    groups=d.groups,
                    codes=d.codes,
                    unchanged=d.unchanged,
                )
                for d in e.drafted
            ],
            nothing=list(e.nothing),
        )


class ListsMappingsResponse(BaseModel):
    mappings: list[RulesRuleSetModel]


@router.get("/checks", **SEE)
async def list_library_list_checks(client: Lists) -> ListsChecksResponse:
    """The checks against the knowledge library's published lists, with their level and
    whether the list is published. Each is off until set; none blocks."""
    rows = await client.lists.list_checks(client.tenant_id)
    return ListsChecksResponse(checks=[ListsCheckModel.of(r) for r in rows])


@router.put("/checks/{key}", **CHANGE)
async def set_library_list_check(key: str, body: ListsLevelBody, client: Lists) -> ListsCheckModel:
    """Set a list check to off, information or warning for every order."""
    row = await client.lists.set_list_check(client.tenant_id, client.user_id, key, body.level)
    return ListsCheckModel.of(row)


@router.get("/rx-switch", **SEE)
async def get_rx_payer_rules(client: Lists) -> ListsSwitchModel:
    """Whether Intake reads the payer prescription rules. Off until switched on."""
    return ListsSwitchModel.of(await client.lists.rx_switch(client.tenant_id))


@router.post("/rx-switch/preview", **APPROVE)
async def preview_rx_payer_rules(client: Lists) -> ListsRxPreviewModel:
    """What switching the payer prescription rules on would change: each approved rule set's
    changes to the fixed checklist and Intake's open cases for its payer. Reads only."""
    return ListsRxPreviewModel.of(await client.lists.rx_preview(client.tenant_id))


@router.put("/rx-switch", **APPROVE)
async def save_rx_payer_rules(body: ListsRxSwitchBody, client: Lists) -> ListsSwitchModel:
    """Switch the payer prescription rules on (after the preview) or off. Audited."""
    saved = await client.lists.set_rx_switch(
        client.tenant_id, client.user_id, on=body.on, previewed=body.previewed
    )
    return ListsSwitchModel.of(saved)


@router.get("/diagnosis-mappings", **SEE)
async def list_diagnosis_mappings(client: Lists) -> ListsMappingsResponse:
    """Every version of the diagnosis mappings drafted from policy articles."""
    found = await client.lists.mappings(client.tenant_id)
    return ListsMappingsResponse(mappings=[RulesRuleSetModel.of(s) for s in found])


@router.post("/diagnosis-mappings/extract", **CHANGE)
async def extract_diagnosis_mappings(body: ListsExtractBody, client: Lists) -> ListsExtractionModel:
    """Draft a diagnosis mapping for each item code from the published policy articles.
    Drafts only: a person reviews and approves each in the rule set flow."""
    found = await client.lists.extract_mappings(client.tenant_id, client.user_id, body.hcpcs)
    return ListsExtractionModel.of(found)
