"""The doctor and facility portal as the organization's people work it: members (who may
sign in), invitations, papers sent to a doctor to sign, orders shared with a facility or
lab, doctors' asked-for changes and the settings. Looking needs `portal.see`; any change
needs `portal.change`; the settings need `portal.settings.change`."""

from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.portal.api.permissions import CHANGE, SEE, SETTINGS
from connect.modules.portal.api.pro_dependencies import ProStaffClient, get_pro_staff
from connect.modules.portal.application.ports import DocumentView
from connect.modules.portal.application.pro_ports import MemberView, ProOrder, ProPaper, SignItem
from connect.modules.portal.domain.pros import (
    PRO_KIND_LABEL,
    PROFILE_FIELDS,
    SIGN_STATUS_LABEL,
    Activity,
    ProfileRequest,
    ProRequestStatus,
    ProSettings,
    Share,
    SignStatus,
)

router = APIRouter(prefix="/tenants/{tenant_id}/portal/pros", tags=["portal"])
Staff = Annotated[ProStaffClient, Depends(get_pro_staff)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]


class ProMemberModel(BaseModel):
    id: UUID
    kind: str
    kind_label: str
    directory_id: UUID
    directory_name: str
    name: str
    email: str
    mobile: str
    npi: str
    enabled: bool
    has_pin: bool
    pin_locked_until: datetime | None
    last_sign_in_at: datetime | None
    created_at: datetime

    @classmethod
    def of(cls, view: MemberView) -> ProMemberModel:
        m = view.member
        return cls(
            id=m.id,
            kind=m.kind,
            kind_label=PRO_KIND_LABEL[m.kind],
            directory_id=m.directory_id,
            directory_name=view.directory_name,
            name=m.name,
            email=m.email,
            mobile=m.mobile,
            npi=m.npi,
            enabled=m.enabled,
            has_pin=m.has_pin,
            pin_locked_until=m.pin_locked_until,
            last_sign_in_at=m.last_sign_in_at,
            created_at=m.created_at,
        )


class ProMembersResponse(BaseModel):
    members: list[ProMemberModel]
    total: int
    organizations_index: bool
    """The platform's "My organizations" index is switched on."""


@router.get("/members", **SEE)
async def list_pro_members(
    client: Staff,
    kind: Literal["doctor", "facility"] | None = None,
    directory_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ProMembersResponse:
    found, total = await client.staff.members(
        client.tenant_id, kind=kind, directory_id=directory_id, limit=limit, offset=offset
    )
    return ProMembersResponse(
        members=[ProMemberModel.of(v) for v in found],
        total=total,
        organizations_index=client.staff.index_enabled,
    )


class ProMemberAddRequest(BaseModel):
    kind: Literal["doctor", "facility"]
    directory_id: UUID
    name: str = Field(default="", max_length=120)
    email: str = Field(default="", max_length=254)
    mobile: str = Field(default="", max_length=20)


@router.post("/members", **CHANGE)
async def add_pro_member(body: ProMemberAddRequest, client: Staff) -> ProMemberModel:
    """Let a doctor of the directory, or a person at a facility or lab, sign in."""
    return ProMemberModel.of(
        await client.staff.add(
            client.tenant_id,
            client.user_id,
            kind=body.kind,
            directory_id=body.directory_id,
            name=body.name,
            email=body.email,
            mobile=body.mobile,
        )
    )


class ProMemberChangeRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    email: str = Field(default="", max_length=254)
    mobile: str = Field(default="", max_length=20)
    enabled: bool


@router.put("/members/{member_id}", **CHANGE)
async def change_pro_member(
    member_id: UUID, body: ProMemberChangeRequest, client: Staff
) -> ProMemberModel:
    return ProMemberModel.of(
        await client.staff.change(
            client.tenant_id,
            client.user_id,
            member_id,
            name=body.name,
            email=body.email,
            mobile=body.mobile,
            enabled=body.enabled,
        )
    )


@router.post("/members/{member_id}/clear-pin", **CHANGE)
async def clear_pro_member_pin(member_id: UUID, client: Staff) -> ProMemberModel:
    """The doctor chooses a new signing PIN at their next signature."""
    return ProMemberModel.of(
        await client.staff.clear_pin(client.tenant_id, client.user_id, member_id)
    )


class ProInviteRequest(BaseModel):
    channel: Literal["text", "email"]
    days: int | None = Field(default=None, ge=1, le=90)


@router.post("/members/{member_id}/invite", **CHANGE)
async def invite_pro_member(member_id: UUID, body: ProInviteRequest, client: Staff) -> None:
    await client.staff.invite(
        client.tenant_id, client.user_id, member_id, channel=body.channel, days=body.days
    )


class ProActivityModel(BaseModel):
    action: str
    at: datetime
    record_type: str
    record_id: UUID | None

    @classmethod
    def of(cls, item: Activity) -> ProActivityModel:
        return cls(
            action=item.action, at=item.at, record_type=item.record_type, record_id=item.record_id
        )


@router.get("/members/{member_id}/activity", **SEE)
async def list_pro_member_activity(member_id: UUID, client: Staff) -> list[ProActivityModel]:
    return [
        ProActivityModel.of(a) for a in await client.staff.activity(client.tenant_id, member_id)
    ]


# ---- orders, papers and documents ------------------------------------------------------


class ProItemModel(BaseModel):
    code: str
    name: str
    quantity: int


class ProOrderModel(BaseModel):
    id: UUID
    number: str
    status: str
    status_label: str
    created_on: date
    contact_id: UUID
    patient_name: str
    patient_dob: str
    order_type: str
    items: list[ProItemModel]

    @classmethod
    def of(cls, order: ProOrder) -> ProOrderModel:
        return cls(
            id=order.id,
            number=order.number,
            status=order.status,
            status_label=order.status_label,
            created_on=order.created_on,
            contact_id=order.contact_id,
            patient_name=order.patient_name,
            patient_dob=order.patient_dob,
            order_type=order.order_type,
            items=[
                ProItemModel(code=i.code, name=i.name, quantity=i.quantity) for i in order.items
            ],
        )


class ProPaperModel(BaseModel):
    id: UUID
    order_id: UUID
    order_number: str
    kind: str
    kind_label: str
    state: str
    state_label: str
    contact_id: UUID
    patient_name: str
    patient_dob: str
    signed_on: date | None
    valid_until: date | None

    @classmethod
    def of(cls, paper: ProPaper) -> ProPaperModel:
        return cls(
            id=paper.id,
            order_id=paper.order_id,
            order_number=paper.order_number,
            kind=paper.kind,
            kind_label=paper.kind_label,
            state=paper.state,
            state_label=paper.state_label,
            contact_id=paper.contact_id,
            patient_name=paper.patient_name,
            patient_dob=paper.patient_dob,
            signed_on=paper.signed_on,
            valid_until=paper.valid_until,
        )


class ProDocumentModel(BaseModel):
    id: UUID
    title: str
    kind: str
    received_at: datetime
    content_type: str
    order_number: str

    @classmethod
    def of(cls, d: DocumentView) -> ProDocumentModel:
        return cls(
            id=d.id,
            title=d.title,
            kind=d.kind,
            received_at=d.received_at,
            content_type=d.content_type,
            order_number=d.order_number,
        )


class ProSignRequestModel(BaseModel):
    id: UUID
    doctor_id: UUID
    order_id: UUID
    paper_id: UUID
    document_id: UUID
    status: str
    status_label: str
    sent_at: datetime
    note: str
    decided_at: datetime | None
    reason: str
    signed_document_id: UUID | None
    paper: ProPaperModel | None

    @classmethod
    def of(cls, item: SignItem) -> ProSignRequestModel:
        r = item.request
        return cls(
            id=r.id,
            doctor_id=r.doctor_id,
            order_id=r.order_id,
            paper_id=r.paper_id,
            document_id=r.document_id,
            status=r.status,
            status_label=SIGN_STATUS_LABEL[r.status],
            sent_at=r.sent_at,
            note=r.note,
            decided_at=r.decided_at,
            reason=r.reason,
            signed_document_id=r.signed_document_id,
            paper=ProPaperModel.of(item.paper) if item.paper else None,
        )


class ProOrderPapersResponse(BaseModel):
    order: ProOrderModel
    papers: list[ProPaperModel]
    documents: list[ProDocumentModel]
    sent: list[ProSignRequestModel]


@router.get("/orders/{number}", **SEE)
async def get_pro_order_papers(number: str, client: Staff) -> ProOrderPapersResponse:
    """An order by its number: its papers and documents, to send one to a doctor to sign
    or to share the order with a facility or lab."""
    order, papers, documents, sent = await client.staff.order_papers(client.tenant_id, number)
    by_id = {p.id: p for p in papers}
    return ProOrderPapersResponse(
        order=ProOrderModel.of(order),
        papers=[ProPaperModel.of(p) for p in papers],
        documents=[ProDocumentModel.of(d) for d in documents],
        sent=[ProSignRequestModel.of(SignItem(s, by_id.get(s.paper_id))) for s in sent],
    )


class ProSendForSignatureRequest(BaseModel):
    order_id: UUID
    paper_id: UUID
    doctor_id: UUID
    document_id: UUID
    note: str = Field(default="", max_length=500)


@router.post("/signatures", **CHANGE)
async def send_pro_signature(
    body: ProSendForSignatureRequest, client: Staff
) -> ProSignRequestModel:
    """Put a paper on a doctor's portal to sign. The paper is recorded as asked of the
    doctor through the portal."""
    made = await client.staff.send_for_signature(
        client.tenant_id,
        client.user_id,
        order_id=body.order_id,
        paper_id=body.paper_id,
        doctor_id=body.doctor_id,
        document_id=body.document_id,
        note=body.note,
    )
    return ProSignRequestModel.of(SignItem(made, None))


class ProSignRequestsResponse(BaseModel):
    requests: list[ProSignRequestModel]
    total: int


@router.get("/signatures", **SEE)
async def list_pro_signatures(
    client: Staff,
    status: SignStatus | None = None,
    doctor_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ProSignRequestsResponse:
    found, total = await client.staff.sign_requests(
        client.tenant_id, status=status, doctor_id=doctor_id, limit=limit, offset=offset
    )
    return ProSignRequestsResponse(requests=[ProSignRequestModel.of(i) for i in found], total=total)


class ProWithdrawRequest(BaseModel):
    reason: str = Field(default="", max_length=500)


@router.post("/signatures/{request_id}/withdraw", **CHANGE)
async def withdraw_pro_signature(
    request_id: UUID, body: ProWithdrawRequest, client: Staff
) -> ProSignRequestModel:
    done = await client.staff.withdraw_signature(
        client.tenant_id, client.user_id, request_id, body.reason
    )
    return ProSignRequestModel.of(SignItem(done, None))


class ProShareModel(BaseModel):
    id: UUID
    place_id: UUID
    place_name: str
    order_id: UUID
    shared_at: datetime
    note: str
    order: ProOrderModel | None
    held: str = ""
    """Not empty: the order was not shared, because the organization's recipient check is on
    and the place is not verified; a "Needs you" item asks a person to confirm it."""

    @classmethod
    def of(cls, share: Share, order: ProOrder | None, place_name: str) -> ProShareModel:
        return cls(
            id=share.id,
            place_id=share.place_id,
            place_name=place_name,
            order_id=share.order_id,
            shared_at=share.shared_at,
            note=share.note,
            order=ProOrderModel.of(order) if order else None,
            held=share.held,
        )


class ProSharesResponse(BaseModel):
    shares: list[ProShareModel]
    total: int


@router.get("/shares", **SEE)
async def list_pro_shares(
    client: Staff,
    place_id: UUID | None = None,
    order_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ProSharesResponse:
    rows, total = await client.staff.shares(
        client.tenant_id, place_id=place_id, order_id=order_id, limit=limit, offset=offset
    )
    return ProSharesResponse(shares=[ProShareModel.of(*r) for r in rows], total=total)


class ProShareRequest(BaseModel):
    order_id: UUID
    place_id: UUID
    note: str = Field(default="", max_length=500)


@router.post("/shares", **CHANGE)
async def share_pro_order(body: ProShareRequest, client: Staff) -> ProShareModel:
    """Share an order with a facility or lab: its people see the order and the document
    kinds the settings name, and may send a result back."""
    made = await client.staff.share(
        client.tenant_id,
        client.user_id,
        order_id=body.order_id,
        place_id=body.place_id,
        note=body.note,
    )
    return ProShareModel.of(made, None, "")


@router.post("/shares/{share_id}/withdraw", **CHANGE)
async def withdraw_pro_share(share_id: UUID, client: Staff) -> ProShareModel:
    done = await client.staff.unshare(client.tenant_id, client.user_id, share_id)
    return ProShareModel.of(done, None, "")


# ---- doctors' asked-for changes ----------------------------------------------------------


class ProProfileFieldModel(BaseModel):
    name: str
    label: str
    value: str


class ProProfileRequestModel(BaseModel):
    id: UUID
    member_id: UUID
    doctor_id: UUID
    status: str
    created_at: datetime
    decided_at: datetime | None
    reason: str
    fields: list[ProProfileFieldModel]

    @classmethod
    def of(cls, r: ProfileRequest) -> ProProfileRequestModel:
        return cls(
            id=r.id,
            member_id=r.member_id,
            doctor_id=r.doctor_id,
            status=r.status,
            created_at=r.created_at,
            decided_at=r.decided_at,
            reason=r.reason,
            fields=[
                ProProfileFieldModel(name=n, label=PROFILE_FIELDS.get(n, n), value=v)
                for n, v in r.values.items()
            ],
        )


class ProProfileRequestsResponse(BaseModel):
    requests: list[ProProfileRequestModel]
    total: int


@router.get("/profile-requests", **SEE)
async def list_pro_profile_requests(
    client: Staff,
    status: ProRequestStatus | None = "pending",
    limit: Limit = 50,
    offset: Offset = 0,
) -> ProProfileRequestsResponse:
    found, total = await client.staff.profile_requests(
        client.tenant_id, status=status, limit=limit, offset=offset
    )
    return ProProfileRequestsResponse(
        requests=[ProProfileRequestModel.of(r) for r in found], total=total
    )


class ProDecisionRequest(BaseModel):
    approve: bool
    reason: str = Field(default="", max_length=500)


@router.post("/profile-requests/{request_id}/decision", **CHANGE)
async def decide_pro_profile_request(
    request_id: UUID, body: ProDecisionRequest, client: Staff
) -> ProProfileRequestModel:
    """Approved changes are saved on the doctor's directory entry."""
    return ProProfileRequestModel.of(
        await client.staff.decide_profile(
            client.tenant_id,
            client.user_id,
            request_id,
            approve=body.approve,
            reason=body.reason,
        )
    )


# ---- settings ----------------------------------------------------------------------------


class ProSettingsModel(BaseModel):
    doctor_document_kinds: list[str]
    facility_document_kinds: list[str]
    result_kind: str
    updated_at: datetime | None

    @classmethod
    def of(cls, s: ProSettings) -> ProSettingsModel:
        return cls(
            doctor_document_kinds=list(s.doctor_document_kinds),
            facility_document_kinds=list(s.facility_document_kinds),
            result_kind=s.result_kind,
            updated_at=s.updated_at,
        )


@router.get("/settings", **SEE)
async def get_pro_settings(client: Staff) -> ProSettingsModel:
    return ProSettingsModel.of(await client.staff.settings(client.tenant_id))


class ProSettingsRequest(BaseModel):
    doctor_document_kinds: list[str] = Field(default_factory=list[str], max_length=50)
    facility_document_kinds: list[str] = Field(default_factory=list[str], max_length=50)
    result_kind: str = Field(default="", max_length=60)


@router.put("/settings", **SETTINGS)
async def save_pro_settings(body: ProSettingsRequest, client: Staff) -> ProSettingsModel:
    return ProSettingsModel.of(
        await client.staff.save_settings(
            client.tenant_id,
            client.user_id,
            doctor_document_kinds=body.doctor_document_kinds,
            facility_document_kinds=body.facility_document_kinds,
            result_kind=body.result_kind,
        )
    )
