"""Coverage over HTTP: the client's payers.

Looking needs `coverage.see`; adding, changing, deactivating and reactivating need
`coverage.change`, as does saving the whole list at once. A payer is never deleted one at a
time; saving the whole list keeps only the payers in it, as Intake's Fee schedule always
saved it.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field

from connect.modules.coverage.api.dependencies import CoverageClient, get_coverage
from connect.modules.coverage.api.permissions import CHANGE, SEE
from connect.modules.coverage.domain.master import typed_details
from connect.modules.coverage.domain.payer_class import payer_class_of
from connect.modules.coverage.domain.payers import EligibilityIdentity, Payer
from connect.platform.common.errors import NotFoundError

router = APIRouter(prefix="/tenants/{tenant_id}/coverage", tags=["coverage"])

Client = Annotated[CoverageClient, Depends(get_coverage)]
Search = Annotated[str, Query(max_length=100)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]
PayerId = Annotated[str, Path(min_length=1, max_length=40)]


class CoveragePayerRouteIdsModel(BaseModel):
    """The payer's own id on a route, when it is not its payer id. Empty: the payer id."""

    claims: str = Field(default="", max_length=80)
    authorizations: str = Field(default="", max_length=80)
    remittance: str = Field(default="", max_length=80)


class CoveragePayerIdentityModel(BaseModel):
    """Who eligibility requests to this payer name as the provider, when not the branch's
    own billing identity. Empty: the branch's."""

    npi: str = Field(default="", max_length=15)
    name: str = Field(default="", max_length=200)
    tax_id: str = Field(default="", max_length=15)


class CoveragePayerDetailsModel(BaseModel):
    """The payer's other details as the old Insurance Provider and Billing Payer screens
    kept them, written and read as they are. A select's value is a code of one of
    coverage's lists (or a workflow or rule set id); `par_fields` are "kind:label" with kind
    input, radio or check."""

    tax_type: str = Field(default="", max_length=500)
    group: str = Field(default="", max_length=500)
    legacy_code: str = Field(default="", max_length=500)
    provider_number: str = Field(default="", max_length=500)
    fee_schedule_type: str = Field(default="", max_length=500)
    ignore_creating_order: bool = False
    percentage: str = Field(default="", max_length=500)
    override_charges: bool = False
    custom_field_1: str = Field(default="", max_length=500)
    additional_classification: str = Field(default="", max_length=500)
    admin_fee_hcpcs: str = Field(default="", max_length=500)
    admin_fee_percent: str = Field(default="", max_length=500)
    admin_fee_flat: str = Field(default="", max_length=500)
    physician_first_name: str = Field(default="", max_length=500)
    physician_last_name: str = Field(default="", max_length=500)
    rendering_npi: str = Field(default="", max_length=500)
    shared_taxonomy_24j: str = Field(default="", max_length=500)
    billing_taxonomy: str = Field(default="", max_length=500)
    payment_terms: str = Field(default="", max_length=500)
    penalty_hcpcs: str = Field(default="", max_length=500)
    penalty_percent: str = Field(default="", max_length=500)
    penalty_flat: str = Field(default="", max_length=500)
    penalty_workflow: str = Field(default="", max_length=500)
    wfs_post_penalty: bool = False
    invoice_message: str = Field(default="", max_length=500)
    portal_type: str = Field(default="", max_length=500)
    portal_email: str = Field(default="", max_length=500)
    portal_claims: str = Field(default="", max_length=500)
    verification_url: str = Field(default="", max_length=500)
    portal_comment: str = Field(default="", max_length=500)
    mark_compliant: bool = False
    tracking_bucket: bool = False
    bucket: str = Field(default="", max_length=500)
    rule_group: str = Field(default="", max_length=500)
    long_term_report: bool = False
    long_term_rule_group: str = Field(default="", max_length=500)
    interval_days: int | None = Field(default=None, ge=0, le=3650)
    default_covered: bool = False
    insurance_type: str = Field(default="", max_length=500)
    eligibility_field_config: str = Field(default="", max_length=500)
    preferred_provider: str = Field(default="", max_length=500)
    service_type: str = Field(default="", max_length=500)
    default_network: str = Field(default="", max_length=500)
    facility_billing: bool = False
    transmission_type: str = Field(default="", max_length=500)
    submission: str = Field(default="", max_length=500)
    enrollment_required: bool = False
    send_advance_payment: bool = False
    pricing_methodology: str = Field(default="", max_length=500)
    hcpcs_description_in_claims: bool = False
    taxonomy_in_24j: bool = False
    auto_claim_status: bool = False
    status_after_days: int | None = Field(default=None, ge=0, le=3650)
    workflow_after_request: str = Field(default="", max_length=500)
    response_wait_days: int | None = Field(default=None, ge=0, le=3650)
    workflow_no_response: str = Field(default="", max_length=500)
    remit_contact: str = Field(default="", max_length=500)
    remit_type: str = Field(default="", max_length=500)
    remit_phone: str = Field(default="", max_length=500)
    remit_email: str = Field(default="", max_length=500)
    remit_payer_name: str = Field(default="", max_length=500)
    remit_url: str = Field(default="", max_length=500)
    remit_comments: str = Field(default="", max_length=500)
    claim_filing_indicator: str = Field(default="", max_length=500)
    submission_type: str = Field(default="", max_length=500)
    edi_277_accept: str = Field(default="", max_length=500)
    edi_277_reject: str = Field(default="", max_length=500)
    enrollment: str = Field(default="", max_length=500)
    edi_837p: bool = False
    edi_837i: bool = False
    edi_835: bool = False
    primary_support: bool = False
    secondary_support: bool = False
    tertiary_support: bool = False
    professional_claim_sub: bool = False
    institutional_claim_sub: bool = False
    edi_276: bool = False
    par_fields: list[str] = Field(default_factory=list[str], max_length=100)

    def values(self) -> dict[str, object]:
        return self.model_dump(exclude_defaults=True)


class CoveragePayerBody(BaseModel):
    """A payer as someone changes it. Its id is in the path and does not change."""

    name: str = Field(max_length=200)
    aliases: list[str] = Field(default_factory=list, max_length=20)
    """Other names the payer is written as on documents."""
    route: str = Field(default="", max_length=20)
    """How the payer takes prior authorization: `availity`, `portal`, `fax`, `call`, or
    empty."""
    medicare: bool = False
    phone: str = Field(default="", max_length=30)
    fax: str = Field(default="", max_length=30)
    claims_address: str = Field(default="", max_length=500)
    website: str = Field(default="", max_length=300)
    notes: str = Field(default="", max_length=2000)
    auth_fax: str = Field(default="", max_length=30)
    """The fax number for authorization requests and appeals. Empty: the payer's fax."""
    appeal_days: int = 60
    """Days after a denial the payer accepts an appeal. 1 to 365."""
    states: list[str] = Field(default_factory=list[str], max_length=60)
    """Two-letter states the payer covers members in. A signal when matching, never a rule."""
    member_prefixes: list[str] = Field(default_factory=list[str], max_length=60)
    """Letters a member ID of this payer starts with, such as XQB. A signal when matching."""
    branch_ids: list[UUID] = Field(default_factory=list[UUID], max_length=200)
    """The branches that use this payer. Empty: every branch."""
    route_ids: CoveragePayerRouteIdsModel = Field(default_factory=CoveragePayerRouteIdsModel)
    eligibility_identity: CoveragePayerIdentityModel = Field(
        default_factory=CoveragePayerIdentityModel
    )
    member_id_formats: list[str] = Field(default_factory=list[str], max_length=10)
    """Shapes of this payer's member ids: # a digit, @ a letter, ? either, * anything after.
    A Medicare payer's member id is checked as an MBI instead."""
    details: CoveragePayerDetailsModel | None = None
    """The payer's other details. Left out when changing a payer: they stay as they are."""

    def payer(self, payer_id: str) -> Payer:
        values = self.model_dump(
            exclude={
                "payer_id",
                "branch_ids",
                "route_ids",
                "eligibility_identity",
                "member_id_formats",
                "details",
            }
        )
        values["details"] = self.details.values() if self.details is not None else {}
        values["aliases"] = tuple(values["aliases"])
        values["states"] = tuple(values["states"])
        values["member_prefixes"] = tuple(values["member_prefixes"])
        return Payer(
            payer_id=payer_id,
            branch_ids=tuple(self.branch_ids),
            route_ids=tuple(self.route_ids.model_dump().items()),
            eligibility_identity=EligibilityIdentity(**self.eligibility_identity.model_dump()),
            member_id_formats=tuple(self.member_id_formats),
            **values,
        )


class NewCoveragePayerBody(CoveragePayerBody):
    payer_id: str = Field(min_length=1, max_length=40)
    """The id the client's eligibility and claims systems know the payer by. Unique in the
    client's payers."""


class CoveragePayerListItem(NewCoveragePayerBody):
    """One payer of a whole list, inactive ones too."""

    active: bool = True


class CoveragePayerListBody(BaseModel):
    payers: list[CoveragePayerListItem] = Field(max_length=5000)
    """Every payer, as the list is now. A payer left out is no longer in the list."""


class CoveragePayerTypedDetailModel(BaseModel):
    """A money or percent detail read as a number beside what was written (t_0107). A value
    that is not a number is kept as written, with a warning; it is never refused."""

    key: str
    kind: Literal["money", "percent"]
    written: str
    value: Decimal | None
    warning: str = ""


class CoveragePayerModel(BaseModel):
    payer_id: str
    name: str
    aliases: list[str]
    route: str
    medicare: bool
    phone: str
    fax: str
    claims_address: str
    website: str
    notes: str
    active: bool
    """An inactive payer is kept for old orders but no longer matched to a document."""
    auth_fax: str
    appeal_days: int
    source: str
    eligibility_payer_id: str = ""
    """The eligibility provider's own id for this payer, when it is not `payer_id`."""
    source_payer_id: str = ""
    """The id an eligibility check names this payer by at the provider."""
    states: list[str] = Field(default_factory=list[str])
    member_prefixes: list[str] = Field(default_factory=list[str])
    branch_ids: list[UUID] = Field(default_factory=list[UUID])
    """The branches that use this payer. Empty: every branch."""
    route_ids: CoveragePayerRouteIdsModel = Field(default_factory=CoveragePayerRouteIdsModel)
    eligibility_identity: CoveragePayerIdentityModel = Field(
        default_factory=CoveragePayerIdentityModel
    )
    member_id_formats: list[str] = Field(default_factory=list[str])
    details: CoveragePayerDetailsModel = Field(default_factory=CoveragePayerDetailsModel)
    record_id: UUID | None = None
    """The payer's fixed UUID: documents kept on the payer are owned by
    (`coverage_payer`, this id)."""
    end_date: date | None = None
    """The day the payer stops being used (t_0107). Informational."""
    typed_details: list[CoveragePayerTypedDetailModel] = Field(
        default_factory=list[CoveragePayerTypedDetailModel]
    )
    """The money and percent details read as numbers, with any warning (t_0107)."""
    payer_class: str = ""
    """The payer's own class (GF1), a code of the `payer_class` list. Empty: none of its
    own. Set on `PUT /payers/{payer_id}/class`; changing the payer keeps it."""
    payer_class_effective: str = ""
    """The class rules read for the payer: its own, else the default from the record
    (Medicare flag, additional classification MA or MCD). Empty: not known. A plan of the
    payer may have its own class."""
    payer_class_from: Literal["payer", "derived", ""] = ""
    """Where `payer_class_effective` came from."""

    @classmethod
    def of(cls, payer: Payer) -> CoveragePayerModel:
        found = payer_class_of(payer)
        return cls(
            payer_class=payer.payer_class,
            payer_class_effective=found.code,
            payer_class_from="payer"
            if found.source == "payer"
            else "derived"
            if found.source == "derived"
            else "",
            payer_id=payer.payer_id,
            name=payer.name,
            aliases=list(payer.aliases),
            route=payer.route,
            medicare=payer.medicare,
            phone=payer.phone,
            fax=payer.fax,
            claims_address=payer.claims_address,
            website=payer.website,
            notes=payer.notes,
            active=payer.active,
            auth_fax=payer.auth_fax,
            appeal_days=payer.appeal_days,
            source=payer.source,
            eligibility_payer_id=payer.eligibility_payer_id,
            source_payer_id=payer.source_payer_id,
            states=list(payer.states),
            member_prefixes=list(payer.member_prefixes),
            branch_ids=list(payer.branch_ids),
            route_ids=CoveragePayerRouteIdsModel(**dict(payer.route_ids)),
            eligibility_identity=CoveragePayerIdentityModel(
                npi=payer.eligibility_identity.npi,
                name=payer.eligibility_identity.name,
                tax_id=payer.eligibility_identity.tax_id,
            ),
            member_id_formats=list(payer.member_id_formats),
            details=CoveragePayerDetailsModel.model_validate(dict(payer.details)),
            record_id=payer.record_id,
            end_date=payer.end_date,
            typed_details=[
                CoveragePayerTypedDetailModel(
                    key=item.key,
                    kind=item.kind,
                    written=item.written,
                    value=item.value,
                    warning=item.warning,
                )
                for item in typed_details(payer.details)
            ],
        )


class CoveragePayersResponse(BaseModel):
    payers: list[CoveragePayerModel]
    total: int
    """How many payers fit the search, across every page."""


@router.get("/payers", **SEE)
async def list_coverage_payers(
    client: Client,
    q: Search = "",
    inactive: bool = False,
    limit: Limit = 50,
    offset: Offset = 0,
    branch_id: UUID | None = None,
) -> CoveragePayersResponse:
    """Search by payer id, name or another name the payer is written as. With a branch,
    only the payers used at it (a payer limited to no branch is used at every one)."""
    payers, total = await client.payers.payers(
        client.tenant_id,
        query=q,
        include_inactive=inactive,
        limit=limit,
        offset=offset,
        branch_id=branch_id,
    )

    return CoveragePayersResponse(
        payers=[CoveragePayerModel.of(payer) for payer in payers], total=total
    )


@router.put("/payers", **CHANGE)
async def save_coverage_payers(
    body: CoveragePayerListBody, client: Client
) -> CoveragePayersResponse:
    """Save the whole payer list at once, inactive payers too, in one step: a screen that
    edits the list as a table saves it here. Each payer is checked as when it is added; a
    payer id given twice refuses the list. A payer that was in the list keeps where it came
    from. Answers every payer, by name."""
    saved = await client.payers.replace_all(
        client.tenant_id, [item.payer(item.payer_id) for item in body.payers], by=client.user_id
    )
    ordered = sorted(saved, key=lambda payer: payer.name.casefold())
    return CoveragePayersResponse(
        payers=[CoveragePayerModel.of(payer) for payer in ordered], total=len(ordered)
    )


@router.get("/payers/{payer_id}", **SEE)
async def get_coverage_payer(payer_id: PayerId, client: Client) -> CoveragePayerModel:
    payer = await client.payers.payer(client.tenant_id, payer_id)
    if payer is None:
        raise NotFoundError("that payer is not in your payers")
    return CoveragePayerModel.of(payer)


@router.post("/payers", **CHANGE)
async def add_coverage_payer(body: NewCoveragePayerBody, client: Client) -> CoveragePayerModel:
    payer = await client.payers.add(client.tenant_id, body.payer(body.payer_id), by=client.user_id)
    return CoveragePayerModel.of(payer)


@router.put("/payers/{payer_id}", **CHANGE)
async def change_coverage_payer(
    payer_id: PayerId, body: CoveragePayerBody, client: Client
) -> CoveragePayerModel:
    payer = await client.payers.change(
        client.tenant_id,
        payer_id,
        body.payer(payer_id),
        keep_details=body.details is None,
        by=client.user_id,
    )

    return CoveragePayerModel.of(payer)


class CoveragePayerClassBody(BaseModel):
    payer_class: str = Field(default="", max_length=40)
    """A code of the `payer_class` list, such as `medicare_replacement`. Empty: the payer
    has no class of its own (rules then read the default from its record, if any)."""


@router.put("/payers/{payer_id}/class", **CHANGE)
async def set_coverage_payer_class(
    payer_id: PayerId, body: CoveragePayerClassBody, client: Client
) -> CoveragePayerModel:
    """Set the payer's class (GF1), which rules and Intake's process read as `payer_class`
    and `payer.class`. Kept in the payer's history."""
    payer = await client.payers.set_payer_class(
        client.tenant_id, payer_id, body.payer_class, by=client.user_id
    )
    return CoveragePayerModel.of(payer)


@router.post("/payers/{payer_id}/deactivate", **CHANGE)
async def deactivate_coverage_payer(payer_id: PayerId, client: Client) -> CoveragePayerModel:
    return CoveragePayerModel.of(
        await client.payers.set_active(client.tenant_id, payer_id, False, by=client.user_id)
    )


@router.post("/payers/{payer_id}/reactivate", **CHANGE)
async def reactivate_coverage_payer(payer_id: PayerId, client: Client) -> CoveragePayerModel:
    return CoveragePayerModel.of(
        await client.payers.set_active(client.tenant_id, payer_id, True, by=client.user_id)
    )
