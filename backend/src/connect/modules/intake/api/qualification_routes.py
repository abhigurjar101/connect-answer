"""Medicare's LCDs beside the qualification rules over HTTP:
`/tenants/{id}/intake/qualification/...`.

The LCD reference the weekly load keeps, the approved base rule sets Medicare has changed
since ("Medicare changed: review"), the drafted base rule sets Connect Answer ships, and
adding them as drafts. Writing, approving and retiring rule sets go through the `rules`
routes (owner `intake`): only a person approves one, and nothing here approves anything.

Looking needs Intake's settings read permission; adding the drafts needs its write
permission and an owner or administrator.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.intake.api.dependencies import ClientIntake, get_client_intake
from connect.modules.intake.api.permissions import CHANGE_SETTINGS, SEE_SETTINGS
from connect.modules.intake.application.qualification_rules import QualificationRules
from connect.modules.intake.domain.lcd import Lcd
from connect.modules.intake.domain.lcd_seeds import SEED_NOTICE
from connect.modules.intake.domain.order_type import ORDER_KINDS, OrderKind
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/intake/qualification", tags=["intake"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]


def _desk(client: ClientIntake) -> QualificationRules:
    if client.qualification is None:
        raise ServiceUnavailableError("the qualification rules are not set up here")
    return client.qualification


class LcdSummaryModel(BaseModel):
    lcd_id: str
    title: str
    version: int | None
    effective: str
    contractors: list[str]
    hcpcs: list[str]
    loaded_at: datetime | None

    @classmethod
    def of(cls, lcd: Lcd) -> LcdSummaryModel:
        return cls(
            lcd_id=lcd.lcd_id,
            title=lcd.title,
            version=lcd.version,
            effective=lcd.effective,
            contractors=list(lcd.contractors),
            hcpcs=list(lcd.hcpcs),
            loaded_at=lcd.loaded_at,
        )


class LcdModel(LcdSummaryModel):
    text: str
    source: str


class MedicareFlagModel(BaseModel):
    """An approved base rule set whose LCD has a newer version than the one it cites."""

    rule_set_id: UUID
    lcd_id: str
    cited_version: int | None
    current_version: int | None
    reason: str


class MedicareDraftModel(BaseModel):
    """A base rule set Connect Answer drafted from an LCD, and whether this organization
    has added it."""

    lcd_id: str
    lcd_title: str
    name: str
    hcpcs: str
    codes: list[str]
    added: bool
    newer_version: bool = False
    """True when this organization has the set but not the newer edition of the draft (the
    documents for each order type): adding the drafts adds it as a new draft version."""
    order_types: list[OrderKind] = Field(default_factory=list[OrderKind])
    """The order types the draft lists documents for."""


class MedicareResponse(BaseModel):
    loaded_at: datetime | None
    """When the LCD reference was last loaded. None: never."""
    lcds: list[LcdSummaryModel]
    flags: list[MedicareFlagModel]
    drafts: list[MedicareDraftModel]
    notice: str
    """The note every drafted base rule set carries."""


class MedicareDraftsAdded(BaseModel):
    added: list[UUID]
    """The new drafts. Empty when every drafted set was already added."""


@router.get("/medicare", **SEE_SETTINGS)
async def get_intake_medicare_rules(client: Viewer) -> MedicareResponse:
    view = await _desk(client).overview(client.tenant_id)
    return MedicareResponse(
        loaded_at=view.loaded_at,
        lcds=[LcdSummaryModel.of(lcd) for lcd in view.lcds],
        flags=[
            MedicareFlagModel(
                rule_set_id=flag.rule_set_id,
                lcd_id=flag.lcd_id,
                cited_version=flag.cited,
                current_version=flag.current,
                reason=flag.reason,
            )
            for flag in view.flags
        ],
        drafts=[
            MedicareDraftModel(
                lcd_id=offered.seed.lcd.id,
                lcd_title=offered.seed.lcd.title,
                name=offered.seed.name,
                hcpcs=offered.seed.hcpcs,
                codes=list(offered.seed.codes),
                added=offered.added,
                newer_version=offered.newer,
                order_types=list(ORDER_KINDS),
            )
            for offered in view.offered
        ],
        notice=SEED_NOTICE,
    )


@router.get("/medicare/lcds/{lcd_id}", **SEE_SETTINGS)
async def get_intake_medicare_lcd(lcd_id: str, client: Viewer) -> LcdModel:
    lcd = await _desk(client).lcd(client.tenant_id, lcd_id)
    return LcdModel(**LcdSummaryModel.of(lcd).model_dump(), text=lcd.text, source=lcd.source)


@router.post("/medicare/drafts", **CHANGE_SETTINGS)
async def add_intake_medicare_drafts(client: Viewer) -> MedicareDraftsAdded:
    """Add Connect Answer's drafted base rule sets this organization does not have yet, as
    drafts, and the newer edition of a set it has only an older edition of, as a new draft
    version. Adding twice adds nothing more; no approved version is changed. A person
    approves each on the Rules screen."""
    added = await _desk(client).add_medicare_drafts(client.tenant_id, client.actor)
    return MedicareDraftsAdded(added=[rule_set.id for rule_set in added])
