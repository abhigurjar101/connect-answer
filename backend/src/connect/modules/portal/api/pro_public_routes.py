"""The doctor and facility portal's own side. Public: no platform sign-in. Signing in needs
a phone or email the office put on file, the CAPTCHA and a one-time code; every other
route needs a live session of the organization in the path, and acts only for its member.
A doctor signs with a PIN. Nothing here says whether a phone or email is on file."""

from __future__ import annotations

import base64
import binascii
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from connect.modules.portal.api.pro_dependencies import (
    PRO_SET_SESSION_HEADER,
    ProClient,
    ProDoor,
    ProRuntime,
    get_pro,
    get_pro_door,
    get_pro_runtime,
    pro_cookie,
    pro_token,
)
from connect.modules.portal.api.pro_routes import (
    ProDocumentModel,
    ProOrderModel,
    ProPaperModel,
    ProProfileRequestModel,
)
from connect.modules.portal.application.ports import FileView
from connect.modules.portal.application.pro_ports import ComplianceView, ProStarted, SignItem
from connect.modules.portal.domain.pros import (
    PRO_KIND_LABEL,
    PROFILE_FIELDS,
    SIGN_STATUS_LABEL,
    SignStatus,
)
from connect.modules.portal.domain.sign_in import SESSION_IDLE
from connect.platform.auth.dependencies import get_request_settings
from connect.platform.common.errors import ValidationError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases

pro_public_router = APIRouter(prefix="/public/pro/{tenant_id}", tags=["portal-public"])

Door = Annotated[ProDoor, Depends(get_pro_door)]
Pro = Annotated[ProClient, Depends(get_pro)]
MAX_FILE = 20 * 1024 * 1024


class ProDoorResponse(BaseModel):
    organization: str
    phone: str
    captcha: str
    captcha_key: str


@pro_public_router.get("")
async def get_pro_door_info(
    tenant_id: UUID,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[ProRuntime, Depends(get_pro_runtime)],
) -> ProDoorResponse:
    async with get_databases(settings).tenant(tenant_id) as session:
        name, phone = await runtime.records(session).organization_name(tenant_id)
        sign_in = runtime.sign_in(session)
        return ProDoorResponse(
            organization=name,
            phone=phone,
            captcha=sign_in.captcha_name,
            captcha_key=sign_in.captcha_key,
        )


class ProStartedResponse(BaseModel):
    challenge_id: UUID
    sent_to: str
    resend_after_seconds: int
    message: str
    local_code: str

    @classmethod
    def of(cls, started: ProStarted) -> ProStartedResponse:
        return cls(
            challenge_id=started.challenge_id,
            sent_to=started.sent_to,
            resend_after_seconds=started.resend_after_seconds,
            message=started.message,
            local_code=started.local_code,
        )


class ProSignInRequest(BaseModel):
    kind: Literal["text", "email"]
    address: str = Field(min_length=3, max_length=254)
    captcha: str = Field(default="", max_length=4000)


@pro_public_router.post("/sign-in")
async def start_pro_sign_in(body: ProSignInRequest, door: Door) -> ProStartedResponse:
    return ProStartedResponse.of(
        await door.sign_in.start(
            door.tenant_id,
            kind=body.kind,
            address=body.address,
            captcha=body.captcha,
            caller=door.caller,
        )
    )


class ProInviteSignInRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    captcha: str = Field(default="", max_length=4000)


@pro_public_router.post("/sign-in/invite")
async def start_pro_invite_sign_in(body: ProInviteSignInRequest, door: Door) -> ProStartedResponse:
    return ProStartedResponse.of(
        await door.sign_in.start_from_invite(
            door.tenant_id, token=body.token, captcha=body.captcha, caller=door.caller
        )
    )


class ProResendRequest(BaseModel):
    address: str = Field(min_length=3, max_length=254)


@pro_public_router.post("/sign-in/{challenge_id}/resend")
async def resend_pro_code(
    challenge_id: UUID, body: ProResendRequest, door: Door
) -> ProStartedResponse:
    return ProStartedResponse.of(
        await door.sign_in.resend(
            door.tenant_id, challenge_id, address=body.address, caller=door.caller
        )
    )


class ProOtherOrganizationModel(BaseModel):
    tenant_id: UUID
    name: str


class ProSessionResponse(BaseModel):
    member_id: UUID
    kind: str
    kind_label: str
    name: str
    """The member's own name."""
    organization_name: str
    """The doctor's name as the office has it, or the facility or lab."""
    npi: str
    has_pin: bool
    expires_at: datetime
    idle_minutes: int
    organizations_index: bool


async def _session_view(pro: ProClient) -> ProSessionResponse:
    member = pro.member
    name, npi = await pro.portal.who(member)
    return ProSessionResponse(
        member_id=member.id,
        kind=member.kind,
        kind_label=PRO_KIND_LABEL[member.kind],
        name=member.name,
        organization_name=name,
        npi=npi,
        has_pin=member.has_pin,
        expires_at=pro.session.expires_at,
        idle_minutes=int(SESSION_IDLE.total_seconds() // 60),
        organizations_index=pro.sign_in.index_enabled,
    )


class ProVerifyRequest(BaseModel):
    code: str = Field(min_length=4, max_length=10)


def _set_session(response: Response, settings: Settings, token: str) -> None:
    response.headers[PRO_SET_SESSION_HEADER] = token
    if token:
        response.set_cookie(
            pro_cookie(settings),
            token,
            httponly=True,
            secure=settings.env != "local",
            samesite="lax",
            path="/",
        )
    else:
        response.delete_cookie(pro_cookie(settings), path="/")


class ProSignedInResponse(BaseModel):
    member_id: UUID
    kind: str
    has_pin: bool


@pro_public_router.post("/sign-in/{challenge_id}/verify")
async def verify_pro_code(
    challenge_id: UUID,
    body: ProVerifyRequest,
    door: Door,
    response: Response,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> ProSignedInResponse:
    signed = await door.sign_in.verify(
        door.tenant_id, challenge_id, code=body.code, caller=door.caller
    )
    _set_session(response, settings, signed.token)
    return ProSignedInResponse(
        member_id=signed.member.id, kind=signed.member.kind, has_pin=signed.member.has_pin
    )


@pro_public_router.get("/session")
async def get_pro_session(pro: Pro) -> ProSessionResponse:
    return await _session_view(pro)


@pro_public_router.post("/sign-out")
async def sign_out_of_pro_portal(
    request: Request,
    door: Door,
    response: Response,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> None:
    await door.sign_in.end(door.tenant_id, pro_token(request, settings))
    _set_session(response, settings, "")


@pro_public_router.get("/organizations")
async def list_pro_organizations(pro: Pro) -> list[ProOtherOrganizationModel]:
    """The other organizations where the same doctor signed in, when the platform's index
    is switched on. Switching asks that organization's own code."""
    return [
        ProOtherOrganizationModel(tenant_id=o.tenant_id, name=o.name)
        for o in await pro.sign_in.other_organizations(pro.session, pro.member)
    ]


# ---- the signing PIN ----------------------------------------------------------------------


class ProPinRequest(BaseModel):
    pin: str = Field(min_length=4, max_length=10)


@pro_public_router.post("/pin")
async def set_pro_pin(body: ProPinRequest, pro: Pro) -> None:
    """The first signing PIN."""
    await pro.sign_in.set_pin(pro.member, body.pin)


class ProPinResetStartRequest(BaseModel):
    channel: Literal["text", "email"]


@pro_public_router.post("/pin/reset")
async def start_pro_pin_reset(body: ProPinResetStartRequest, pro: Pro) -> ProStartedResponse:
    return ProStartedResponse.of(
        await pro.sign_in.start_pin_reset(pro.member, channel=body.channel, caller=pro.caller)
    )


class ProPinResetRequest(BaseModel):
    code: str = Field(min_length=4, max_length=10)
    pin: str = Field(min_length=4, max_length=10)


@pro_public_router.post("/pin/reset/{challenge_id}")
async def reset_pro_pin(challenge_id: UUID, body: ProPinResetRequest, pro: Pro) -> None:
    await pro.sign_in.reset_pin(
        pro.member, challenge_id, code=body.code, pin=body.pin, caller=pro.caller
    )


# ---- what the professional sees -----------------------------------------------------------


class ProHomeResponse(BaseModel):
    to_sign: int
    signed_recently: int
    open_orders: int
    patients: int
    shared_orders: int
    documents: int


@pro_public_router.get("/home")
async def get_pro_home(pro: Pro) -> ProHomeResponse:
    h = await pro.portal.home(pro.member)
    return ProHomeResponse(
        to_sign=h.to_sign,
        signed_recently=h.signed_recently,
        open_orders=h.open_orders,
        patients=h.patients,
        shared_orders=h.shared_orders,
        documents=h.documents,
    )


class ProToSignModel(BaseModel):
    id: UUID
    status: str
    status_label: str
    sent_at: datetime
    note: str
    decided_at: datetime | None
    reason: str
    paper: ProPaperModel | None

    @classmethod
    def of(cls, item: SignItem) -> ProToSignModel:
        r = item.request
        return cls(
            id=r.id,
            status=r.status,
            status_label=SIGN_STATUS_LABEL[r.status],
            sent_at=r.sent_at,
            note=r.note,
            decided_at=r.decided_at,
            reason=r.reason,
            paper=ProPaperModel.of(item.paper) if item.paper else None,
        )


@pro_public_router.get("/papers")
async def list_pro_papers(pro: Pro, status: SignStatus = "waiting") -> list[ProToSignModel]:
    """Papers the office sent for the doctor's signature (waiting), or signed, declined."""
    return [ProToSignModel.of(i) for i in await pro.portal.to_sign(pro.member, status=status)]


def _file(found: FileView, *, inline: bool) -> Response:
    safe = "".join(c for c in found.title if c.isalnum() or c in " -_.")[:80] or "document"
    return Response(
        content=found.data,
        media_type=found.content_type,
        headers={
            "content-disposition": f'{"inline" if inline else "attachment"}; filename="{safe}"',
            "cache-control": "no-store",
            "x-content-type-options": "nosniff",
        },
    )


@pro_public_router.get("/papers/{request_id}/file")
async def open_pro_paper(request_id: UUID, pro: Pro) -> Response:
    """The paper to read before signing (or its signed copy), shown in the page."""
    return _file(await pro.portal.draft(pro.member, request_id), inline=True)


class ProSignRequest(BaseModel):
    request_ids: list[UUID] = Field(min_length=1, max_length=50)
    pin: str = Field(min_length=4, max_length=10)
    agreed: bool


class ProSignedResponse(BaseModel):
    signed: list[UUID]


@pro_public_router.post("/papers/sign")
async def sign_pro_papers(body: ProSignRequest, pro: Pro) -> ProSignedResponse:
    """Sign the chosen papers with the signing PIN. Each signed copy is filed on its order."""
    if not body.agreed:
        raise ValidationError("tick the box to agree that your PIN is your signature")
    return ProSignedResponse(signed=await pro.portal.sign(pro.member, body.request_ids, body.pin))


class ProDeclineRequest(BaseModel):
    reason: str = Field(min_length=2, max_length=500)


@pro_public_router.post("/papers/{request_id}/decline")
async def decline_pro_paper(request_id: UUID, body: ProDeclineRequest, pro: Pro) -> ProToSignModel:
    return ProToSignModel.of(
        SignItem(await pro.portal.decline(pro.member, request_id, body.reason), None)
    )


@pro_public_router.get("/orders")
async def list_pro_doctor_orders(
    pro: Pro, state: Literal["open", "closed", "all"] = "open"
) -> list[ProOrderModel]:
    """The orders the doctor prescribed (by NPI)."""
    open_only = {"open": True, "closed": False, "all": None}[state]
    return [ProOrderModel.of(o) for o in await pro.portal.orders(pro.member, open_only=open_only)]


class ProPatientModel(BaseModel):
    contact_id: UUID
    name: str
    dob: str
    phone: str
    city: str
    state: str


@pro_public_router.get("/patients")
async def list_pro_patients(
    pro: Pro, q: Annotated[str, Query(max_length=80)] = ""
) -> list[ProPatientModel]:
    return [
        ProPatientModel(
            contact_id=p.contact_id,
            name=p.name,
            dob=p.dob,
            phone=p.phone,
            city=p.city,
            state=p.state,
        )
        for p in await pro.portal.patients(pro.member, q)
    ]


class ProComplianceModel(BaseModel):
    device_id: UUID
    contact_id: UUID
    order_id: UUID
    item_code: str
    item_name: str
    setup_on: date
    status: str
    status_label: str
    days_met: int
    days_required: int
    window_end: date | None
    patient_name: str

    @classmethod
    def of(cls, c: ComplianceView, patient_name: str = "") -> ProComplianceModel:
        return cls(
            device_id=c.device_id,
            contact_id=c.contact_id,
            order_id=c.order_id,
            item_code=c.item_code,
            item_name=c.item_name,
            setup_on=c.setup_on,
            status=c.status,
            status_label=c.status_label,
            days_met=c.days_met,
            days_required=c.days_required,
            window_end=c.window_end,
            patient_name=patient_name,
        )


class ProPatientDetailResponse(BaseModel):
    patient: ProPatientModel
    orders: list[ProOrderModel]
    papers: list[ProPaperModel]
    compliance: list[ProComplianceModel]


@pro_public_router.get("/patients/{contact_id}")
async def get_pro_patient(contact_id: UUID, pro: Pro) -> ProPatientDetailResponse:
    p, orders, papers, devices = await pro.portal.patient(pro.member, contact_id)
    return ProPatientDetailResponse(
        patient=ProPatientModel(
            contact_id=p.contact_id,
            name=p.name,
            dob=p.dob,
            phone=p.phone,
            city=p.city,
            state=p.state,
        ),
        orders=[ProOrderModel.of(o) for o in orders],
        papers=[ProPaperModel.of(x) for x in papers],
        compliance=[ProComplianceModel.of(d, p.name) for d in devices],
    )


@pro_public_router.get("/compliance")
async def list_pro_compliance(pro: Pro) -> list[ProComplianceModel]:
    """Usage compliance of the devices on the doctor's orders."""
    names = {o.contact_id: o.patient_name for o in await pro.portal.orders(pro.member)}
    return [
        ProComplianceModel.of(c, names.get(c.contact_id, ""))
        for c in await pro.portal.compliance(pro.member)
    ]


@pro_public_router.get("/documents")
async def list_pro_documents(pro: Pro) -> list[ProDocumentModel]:
    found = (
        await pro.portal.doctor_documents(pro.member)
        if pro.member.kind == "doctor"
        else await pro.portal.facility_documents(pro.member)
    )
    return [ProDocumentModel.of(d) for d in found]


@pro_public_router.get("/documents/{document_id}/file")
async def download_pro_document(document_id: UUID, pro: Pro) -> Response:
    return _file(await pro.portal.download(pro.member, document_id), inline=False)


class ProProfileFieldValueModel(BaseModel):
    name: str
    label: str
    value: str


class ProProfileResponse(BaseModel):
    name: str
    npi: str
    fields: list[ProProfileFieldValueModel]
    requests: list[ProProfileRequestModel]


@pro_public_router.get("/profile")
async def get_pro_profile(pro: Pro) -> ProProfileResponse:
    doctor, requests = await pro.portal.profile(pro.member)
    values = {
        "phone": doctor.phone if doctor else "",
        "fax": doctor.fax if doctor else "",
        "email": doctor.email if doctor else "",
        "line1": doctor.line1 if doctor else "",
        "line2": doctor.line2 if doctor else "",
        "city": doctor.city if doctor else "",
        "state": doctor.state if doctor else "",
        "zip": doctor.zip if doctor else "",
        "practice_name": doctor.practice_name if doctor else "",
    }
    return ProProfileResponse(
        name=doctor.name if doctor else pro.member.name,
        npi=doctor.npi if doctor else pro.member.npi,
        fields=[
            ProProfileFieldValueModel(name=n, label=PROFILE_FIELDS[n], value=v)
            for n, v in values.items()
        ],
        requests=[ProProfileRequestModel.of(r) for r in requests],
    )


class ProProfileAskRequest(BaseModel):
    values: dict[str, str] = Field(max_length=12)


@pro_public_router.post("/profile/requests")
async def ask_pro_profile_change(body: ProProfileAskRequest, pro: Pro) -> ProProfileRequestModel:
    """A change of the doctor's details, for the office to approve."""
    return ProProfileRequestModel.of(await pro.portal.ask_profile(pro.member, body.values))


# ---- a facility or lab --------------------------------------------------------------------


class ProSharedOrderModel(BaseModel):
    share_id: UUID
    shared_at: datetime
    note: str
    order: ProOrderModel


@pro_public_router.get("/shared")
async def list_pro_shared_orders(pro: Pro) -> list[ProSharedOrderModel]:
    return [
        ProSharedOrderModel(
            share_id=s.id, shared_at=s.shared_at, note=s.note, order=ProOrderModel.of(o)
        )
        for s, o in await pro.portal.shared_orders(pro.member)
    ]


@pro_public_router.get("/shared/{order_id}/documents")
async def list_pro_shared_documents(order_id: UUID, pro: Pro) -> list[ProDocumentModel]:
    return [
        ProDocumentModel.of(d) for d in await pro.portal.facility_documents(pro.member, order_id)
    ]


@pro_public_router.get("/shared/{order_id}/zip")
async def download_pro_shared_zip(order_id: UUID, pro: Pro) -> Response:
    """Every document of the order the facility may see, in one zip file."""
    data = await pro.portal.download_all(pro.member, order_id)
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "content-disposition": 'attachment; filename="documents.zip"',
            "cache-control": "no-store",
        },
    )


class ProResultResponse(BaseModel):
    document_id: UUID


class ProResultRequest(BaseModel):
    title: str = Field(default="Result", max_length=120)
    content_type: str = Field(max_length=100)
    data: str = Field(min_length=4, max_length=MAX_FILE * 4 // 3 + 8)
    """The file, base64."""


@pro_public_router.post("/shared/{order_id}/results")
async def send_pro_result(order_id: UUID, body: ProResultRequest, pro: Pro) -> ProResultResponse:
    """A result sent back on a shared order: filed on the order, and the office is told."""
    try:
        data = base64.b64decode(body.data, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValidationError("that file could not be read") from error
    return ProResultResponse(
        document_id=await pro.portal.send_result(
            pro.member,
            order_id,
            title=body.title,
            data=data,
            content_type=body.content_type,
        )
    )
