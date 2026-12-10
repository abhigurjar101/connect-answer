"""GF11: the Configured checks stage over HTTP (Intake settings).

- `GET /tenants/{id}/intake/configured-checks`: whether the organization switched the stage
  on (off for every organization until then) and the level it runs at. Settings read.
- `GET .../configured-checks/preview?last=20`: what the stage would have said about the last
  N orders (1 to 50), computed now. Writes nothing. Settings read.
- `PUT .../configured-checks`: switch it on or off. Settings write, payment, and an owner or
  administrator; switching on needs `previewed`. Audited.

A case's last run is part of the case's checks (`CaseChecksModel.configured`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.intake.api.dependencies import ClientIntake, get_client_intake, get_paid_intake
from connect.modules.intake.api.permissions import CHANGE_SETTINGS, SEE_SETTINGS
from connect.modules.intake.application.configured_checks import ConfiguredChecksDesk
from connect.modules.intake.domain.configured_checks import (
    OUTCOME_LABEL,
    PREVIEW_DEFAULT,
    PREVIEW_MAX,
    SEVERITY_LABEL,
    ConfiguredRun,
    Finding,
    Preview,
    PreviewOrder,
    SwitchView,
)
from connect.modules.intake.domain.workflow import STAGE_LABEL
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
Client = Annotated[ClientIntake, Depends(get_paid_intake)]

Act = Literal["report", "stop", "go"]


def _desk(client: ClientIntake) -> ConfiguredChecksDesk:
    if client.configured is None:
        raise ServiceUnavailableError("the configured checks are not set up here")
    return client.configured


class FindingModel(BaseModel):
    key: str
    label: str
    severity: Literal["error", "warning", "information"]
    severity_label: str
    """Mandatory, Advisory or Information."""
    outcome: Literal["pass", "fail", "needs_review", "skipped"]
    outcome_label: str
    source: str
    reference: str
    """The rule reference: "Custom check 'No portable concentrator' version 2"."""
    rule_set_id: UUID | None = None
    rule_version: int = 0
    detail: str = ""
    evidence: list[str] = Field(default_factory=list[str])
    """The facts the check read, by name. Never a patient's value."""
    action: str = ""
    """The recommended action, for an open finding."""
    accepted: bool = False
    """A person accepted it on this order."""

    @classmethod
    def of(cls, finding: Finding, accepted: bool = False) -> FindingModel:
        return cls(
            key=finding.key,
            label=finding.label,
            severity=finding.severity,
            severity_label=SEVERITY_LABEL[finding.severity],
            outcome=finding.outcome,
            outcome_label=OUTCOME_LABEL[finding.outcome],
            source=finding.source,
            reference=finding.reference,
            rule_set_id=finding.rule_set_id,
            rule_version=finding.rule_version,
            detail=finding.detail,
            evidence=list(finding.fields),
            action=finding.action if finding.counts else "",
            accepted=accepted,
        )


class ConfiguredRunModel(BaseModel):
    """The last run of the stage on a case."""

    stage_label: str
    at: datetime
    level: Literal["shadow", "suggest", "automatic"]
    act: Act
    """`report` (Shadow: said only), `stop` (a mandatory check waits for a person) or `go`."""
    summary: str
    blocking: int
    warnings: int
    frozen: bool
    by_person: bool
    findings: list[FindingModel]
    payer_fallback: str = ""
    """The payer Intake matched on the case, which the checks read because the patient has
    no policy on file. Empty when the payer was read from coverage."""

    @classmethod
    def of(cls, run: ConfiguredRun) -> ConfiguredRunModel:
        accepted = set(run.accepted)
        order = {"error": 0, "warning": 1, "information": 2}
        findings = sorted(
            run.findings, key=lambda f: (not f.counts, order[f.severity], f.label.casefold())
        )
        return cls(
            stage_label=STAGE_LABEL["checks"],
            at=run.at,
            level=run.level,
            act=run.act,
            summary=run.summary,
            blocking=len(run.blocking),
            warnings=len(run.warnings),
            frozen=run.frozen,
            by_person=run.by_person,
            findings=[FindingModel.of(f, f.key in accepted) for f in findings],
            payer_fallback=run.payer_fallback,
        )


class ConfiguredSwitchResponse(BaseModel):
    on: bool
    level: Literal["shadow", "suggest", "automatic"]
    """The Qualification Checker's level, which the stage runs at."""
    stage_label: str
    preview_default: int
    preview_max: int

    @classmethod
    def of(cls, view: SwitchView) -> ConfiguredSwitchResponse:
        return cls(
            on=view.on,
            level=view.level,
            stage_label=STAGE_LABEL["checks"],
            preview_default=PREVIEW_DEFAULT,
            preview_max=PREVIEW_MAX,
        )


class ConfiguredSwitchBody(BaseModel):
    on: bool
    previewed: bool = False
    """The person looked at the preview first. Needed to switch the stage on."""


class PreviewOrderModel(BaseModel):
    case_id: UUID
    case_number: str
    order_id: UUID
    stage_label: str
    act: Act
    checked: int
    frozen: bool
    blocking: list[FindingModel]
    warnings: list[FindingModel]

    @classmethod
    def of(cls, order: PreviewOrder) -> PreviewOrderModel:
        return cls(
            case_id=order.case_id,
            case_number=order.case_number,
            order_id=order.order_id,
            stage_label=STAGE_LABEL[order.stage],
            act=order.act,
            checked=order.checked,
            frozen=order.frozen,
            blocking=[FindingModel.of(f) for f in order.blocking],
            warnings=[FindingModel.of(f) for f in order.warnings],
        )


class FiredModel(BaseModel):
    key: str
    label: str
    severity: Literal["error", "warning", "information"]
    orders: int


class ConfiguredPreviewResponse(BaseModel):
    """What the stage would have said about the last orders. Nothing was written."""

    level: Literal["shadow", "suggest", "automatic"]
    orders: list[PreviewOrderModel]
    looked_at: int
    failed: int
    would_stop: int
    would_warn: int
    clean: int
    fired: list[FiredModel]

    @classmethod
    def of(cls, preview: Preview) -> ConfiguredPreviewResponse:
        return cls(
            level=preview.level,
            orders=[PreviewOrderModel.of(order) for order in preview.orders],
            looked_at=preview.looked_at,
            failed=preview.failed,
            would_stop=preview.would_stop,
            would_warn=preview.would_warn,
            clean=preview.clean,
            fired=[
                FiredModel(key=key, label=label, severity=severity, orders=count)
                for key, label, severity, count in preview.fired()
            ],
        )


@router.get("/configured-checks", **SEE_SETTINGS)
async def get_intake_configured_checks(client: Viewer) -> ConfiguredSwitchResponse:
    """Whether the Configured checks stage is on (off until switched on)."""
    return ConfiguredSwitchResponse.of(await _desk(client).view(client.tenant_id))


@router.get("/configured-checks/preview", **SEE_SETTINGS)
async def preview_intake_configured_checks(
    client: Viewer,
    last: Annotated[int, Query(ge=1, le=PREVIEW_MAX)] = PREVIEW_DEFAULT,
) -> ConfiguredPreviewResponse:
    """What the stage would have said about the last `last` orders, computed now. Nothing
    is written: no item, no run, no move."""
    return ConfiguredPreviewResponse.of(await _desk(client).preview(client.tenant_id, last))


@router.put("/configured-checks", **CHANGE_SETTINGS)
async def switch_intake_configured_checks(
    body: ConfiguredSwitchBody, client: Client
) -> ConfiguredSwitchResponse:
    """Switch the stage on (after the preview) or off. Owner or administrator. Audited."""
    view = await _desk(client).switch(
        client.tenant_id, client.actor, body.on, previewed=body.previewed
    )
    return ConfiguredSwitchResponse.of(view)
