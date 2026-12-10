"""The checks on an order beside its rule sets, over HTTP (wireframe page 6):
`/tenants/{id}/intake/cases/{case_id}/...`.

- `CaseChecksModel`: what the case screen shows in sections A (required documents), B
  (qualification rules, kept in `requirements` and `rule_trees`), C (Rx validity) and the
  result summary, with the matrix the order was checked under. It is part of the case
  (`CaseResponse.checks`).
- `POST .../recheck`: "Re-run checks".
- `GET .../same-similar`: the Same or Similar checks on the patient's file.
- `POST .../same-similar`: record a Same or Similar result a person got themselves.

Every result here was decided by code. No model's own score is shown.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.intake.api.configured_checks_routes import ConfiguredRunModel
from connect.modules.intake.api.dependencies import ClientIntake, get_client_intake, get_paid_intake
from connect.modules.intake.api.permissions import CHANGE_REVIEW, SEE_ORDERS
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.order_checks import (
    RX_STATUS_LABEL,
    ChecksRun,
    ManualSameSimilar,
    RxItem,
    SameSimilarResult,
    open_problems,
    open_warnings,
)
from connect.modules.intake.domain.order_type import KIND_LABEL
from connect.modules.intake.domain.orders import DOCUMENT_LABEL

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]
Client = Annotated[ClientIntake, Depends(get_paid_intake)]

_TYPE_LABEL: dict[str, str] = {str(key): label for key, label in KIND_LABEL.items()}
_DOCUMENT_LABEL: dict[str, str] = {str(key): label for key, label in DOCUMENT_LABEL.items()}


class RxItemModel(BaseModel):
    key: str
    label: str
    status: str
    """ok, missing, invalid or not_checked."""
    status_label: str
    why: str
    quote: str
    page: int
    """The page the value is on. 0 when there is none."""
    fax_id: UUID | None = None
    field: str = ""
    """The value the evidence is of, as in `values`."""
    warning: bool = False
    """Missing or not valid on an item that only warns (the length of need): it does not
    block a clean order and is not asked of the doctor by code."""

    @classmethod
    def of(cls, item: RxItem) -> RxItemModel:
        return cls(
            key=item.key,
            label=item.label,
            status=item.status,
            status_label=RX_STATUS_LABEL[item.status],
            why=item.why,
            quote=item.quote,
            page=item.page,
            fax_id=item.fax_id,
            field=item.field,
            warning=item.warning,
        )


class RuleUsedModel(BaseModel):
    rule_set_id: UUID
    name: str
    version: int
    source: str


class ChecksRunModel(BaseModel):
    at: datetime
    by_person: bool
    order_type: str
    order_type_label: str
    payer_id: str
    payer_name: str
    codes: list[str]
    matrix: str
    """"New setup x Medicare x E0601"."""
    rules: list[RuleUsedModel]
    rx_version: int
    versions: str
    """"Rules run: CPAP v1, Rx checks v1"."""
    rx_summary: str
    rx: list[RxItemModel]

    @classmethod
    def of(cls, run: ChecksRun) -> ChecksRunModel:
        return cls(
            at=run.at,
            by_person=run.by_person,
            order_type=run.order_type,
            order_type_label=_TYPE_LABEL.get(run.order_type, ""),
            payer_id=run.payer_id,
            payer_name=run.payer_name,
            codes=list(run.codes),
            matrix=run.matrix,
            rules=[
                RuleUsedModel(
                    rule_set_id=rule.rule_set_id,
                    name=rule.name,
                    version=rule.version,
                    source=rule.source,
                )
                for rule in run.rules
            ],
            rx_version=run.rx.version,
            versions=run.versions,
            rx_summary=run.rx.summary,
            rx=[RxItemModel.of(item) for item in run.rx.items],
        )


class SameSimilarModel(BaseModel):
    similar_found: bool
    result_label: str
    """Clear, or Similar item found."""
    detail: str
    source: str
    checked_at: datetime
    codes: list[str]
    years: int
    reference: str
    case_number: str
    recorded_by: str = ""
    """The person who recorded a result they got themselves. Empty for an automatic check."""
    found_hcpcs: str = ""
    found_on: str = ""
    """The date of service of the item a person found, ISO."""
    found_supplier: str = ""
    note: str = ""

    @classmethod
    def of(cls, result: SameSimilarResult) -> SameSimilarModel:
        return cls(
            similar_found=result.similar_found,
            result_label=result.result_label,
            detail=result.detail,
            source=result.source,
            checked_at=result.checked_at,
            codes=list(result.codes),
            years=result.years,
            reference=result.reference,
            case_number=result.case_number,
            recorded_by=(result.recorded_by or "A person") if result.by_person else "",
            found_hcpcs=result.found_hcpcs,
            found_on=result.found_on,
            found_supplier=result.found_supplier,
            note=result.note,
        )


class SameSimilarBody(BaseModel):
    """A Same or Similar result a person got by phone or from a portal."""

    source: str = Field(max_length=10)
    """phone, portal or other."""
    checked_at: datetime
    codes: list[str] = Field(min_length=1, max_length=20)
    years: int = 5
    similar_found: bool
    found_hcpcs: str = Field(default="", max_length=10)
    found_on: str = Field(default="", max_length=10)
    """The date of service of the item found, ISO."""
    found_supplier: str = Field(default="", max_length=120)
    reference: str = Field(default="", max_length=120)
    note: str = Field(default="", max_length=1000)


class RequiredDocumentModel(BaseModel):
    key: str
    label: str
    present: bool
    """What counts: a person's mark when there is one."""
    pages: list[int]
    hcpcs: list[str]


class CaseChecksModel(BaseModel):
    """Sections A, C and the result of the case screen; B is `requirements`."""

    run: ChecksRunModel | None
    """The last run. None before the first run since runs were kept."""
    documents: list[RequiredDocumentModel]
    documents_present: int
    rules_total: int
    """Requirements that are not documents."""
    rules_met: int
    rules_review: int
    complete: bool
    """True when nothing is open: every requirement met and every Rx item OK."""
    problems: list[str]
    """Every open problem, in plain words, for the result summary."""
    warnings: list[str] = Field(default_factory=list[str])
    """Rx warnings ("Warning: length of need not given"). They do not make the order
    incomplete."""
    same_similar: SameSimilarModel | None = None
    configured: ConfiguredRunModel | None = None
    """GF11: the last run of the Configured checks stage, with each configured check's result,
    rule reference, evidence and recommended action. None when the stage never ran on the
    order (it is off until the organization switches it on)."""

    @classmethod
    def of(cls, case: Case) -> CaseChecksModel:
        marks = case.marked
        documents: list[RequiredDocumentModel] = []
        met = review = total = 0
        for check in case.checks:
            mark = marks.get(check.id)
            outcome = check.outcome if mark is None else ("pass" if mark else "fail")
            if check.kind == "document":
                pages = [
                    page
                    for document in case.documents
                    if document.kind == check.key
                    for page in document.pages
                ]
                label = check.label or _DOCUMENT_LABEL.get(check.key, check.key)
                documents.append(
                    RequiredDocumentModel(
                        key=check.key,
                        label=label,
                        present=outcome == "pass",
                        pages=pages,
                        hcpcs=list(check.hcpcs),
                    )
                )
                continue
            total += 1
            met += outcome == "pass"
            review += outcome == "needs_review"
        run = case.checks_run
        problems = open_problems(case.checks, marks, run.rx if run else None)
        return cls(
            run=ChecksRunModel.of(run) if run else None,
            documents=documents,
            documents_present=sum(document.present for document in documents),
            rules_total=total,
            rules_met=met,
            rules_review=review,
            complete=bool(case.checks or run) and not problems,
            problems=list(problems),
            warnings=list(open_warnings(run.rx if run else None)),
            same_similar=SameSimilarModel.of(case.same_similar_check)
            if case.same_similar_check
            else None,
            configured=ConfiguredRunModel.of(case.configured_checks)
            if case.configured_checks
            else None,
        )


class SameSimilarFileResponse(BaseModel):
    results: list[SameSimilarModel] = Field(default_factory=list[SameSimilarModel])
    """Newest first. Empty when the patient is not known yet or has none."""


@router.get("/cases/{case_id}/same-similar", **SEE_ORDERS)
async def get_intake_same_similar_file(case_id: UUID, client: Viewer) -> SameSimilarFileResponse:
    """The Same or Similar checks on the file of this order's patient, from any order."""
    found = await client.desk.same_similar_on_file(client.tenant_id, case_id)
    return SameSimilarFileResponse(results=[SameSimilarModel.of(result) for result in found])


@router.post("/cases/{case_id}/same-similar", **CHANGE_REVIEW)
async def record_intake_same_similar(
    case_id: UUID, body: SameSimilarBody, client: Client
) -> CaseChecksModel:
    """Record a Same or Similar result a person got by phone or from a portal. It is kept
    on the order and the patient's file like an automatic result, shown as recorded by
    them, and settles the Same or Similar step. Read the case again for the rest."""
    case = await client.desk.record_same_similar(
        client.tenant_id,
        client.actor,
        case_id,
        ManualSameSimilar(
            source=body.source,
            checked_at=body.checked_at,
            codes=tuple(body.codes),
            years=body.years,
            similar_found=body.similar_found,
            found_hcpcs=body.found_hcpcs,
            found_on=body.found_on,
            found_supplier=body.found_supplier,
            reference=body.reference,
            note=body.note,
        ),
    )
    return CaseChecksModel.of(case)


@router.post("/cases/{case_id}/recheck", **CHANGE_REVIEW)
async def recheck_intake_case(case_id: UUID, client: Client) -> CaseChecksModel:
    """Re-run qualification and the Rx checks on the order. The run, with the rule set
    versions used, is said in the order's activity. Read the case again for the rest."""
    case = await client.desk.recheck(client.tenant_id, client.actor, case_id)
    return CaseChecksModel.of(case)
