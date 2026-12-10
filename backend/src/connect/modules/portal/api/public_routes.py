"""The patient's side of the portal, and the page any secure link opens.

Public: no platform sign-in. Signing in needs a phone or email, a date of birth, the
CAPTCHA and a one-time code; every other patient route needs a live portal session of the
organization in the path, and acts only for the patient the session chose. Nothing here
says whether a phone, email or date of birth is on file.
"""

from __future__ import annotations

import base64
import binascii
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field

from connect.modules.portal.api.dependencies import (
    SET_SESSION_HEADER,
    PatientClient,
    PortalDoor,
    PortalRuntime,
    get_door,
    get_patient,
    get_portal_runtime,
    session_cookie,
    session_token,
)
from connect.modules.portal.application.links import LinkRefused
from connect.modules.portal.application.ports import Started
from connect.modules.portal.domain.requests import (
    CARD_LABEL,
    FIELDS,
    REQUEST_KIND_LABEL,
    REQUEST_STATUS_LABEL,
    ChangeRequest,
)
from connect.modules.portal.domain.sign_in import SESSION_IDLE, Session
from connect.platform.auth.dependencies import get_request_settings
from connect.platform.common.errors import ValidationError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases

public_router = APIRouter(prefix="/public/portal/{tenant_id}", tags=["portal-public"])
link_router = APIRouter(prefix="/public/links/{tenant_id}", tags=["portal-public"])

Door = Annotated[PortalDoor, Depends(get_door)]
Patient = Annotated[PatientClient, Depends(get_patient)]
MAX_DRAWING = 200_000


# ---- the door ------------------------------------------------------------------------------


class PortalDoorResponse(BaseModel):
    organization: str
    phone: str
    accent_color: str = ""
    """The organization's colour (`#RRGGBB`), or empty for the product's own."""
    accent_ink: str = ""
    welcome: str = ""
    captcha: str
    """The CAPTCHA widget to show: `fake` on a developer's machine, empty when none."""
    captcha_key: str


@public_router.get("")
async def get_portal_door(
    tenant_id: UUID,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[PortalRuntime, Depends(get_portal_runtime)],
) -> PortalDoorResponse:
    """The sign-in page's header: the organization's name and phone, and the CAPTCHA."""
    async with get_databases(settings).tenant(tenant_id) as session:
        patient = runtime.patient(session)
        sign_in = runtime.sign_in(session)
        found = await patient.organization(tenant_id)
        return PortalDoorResponse(
            organization=found.name,
            phone=found.phone,
            accent_color=found.accent_color,
            accent_ink=found.accent_ink,
            welcome=found.welcome,
            captcha=sign_in.captcha_name,
            captcha_key=sign_in.captcha_key,
        )


class PortalStartedResponse(BaseModel):
    challenge_id: UUID
    sent_to: str
    resend_after_seconds: int
    message: str
    local_code: str
    """On a developer's machine only, where nothing is really sent."""

    @classmethod
    def of(cls, started: Started) -> PortalStartedResponse:
        return cls(
            challenge_id=started.challenge_id,
            sent_to=started.sent_to,
            resend_after_seconds=started.resend_after_seconds,
            message=started.message,
            local_code=started.local_code,
        )


class PortalSignInRequest(BaseModel):
    kind: Literal["text", "email"]
    address: str = Field(min_length=3, max_length=254)
    dob: str = Field(min_length=8, max_length=10)
    captcha: str = Field(default="", max_length=4000)


@public_router.post("/sign-in")
async def start_portal_sign_in(body: PortalSignInRequest, door: Door) -> PortalStartedResponse:
    """Send a code when the details match a patient who may sign in. The answer is the
    same whether or not they match."""
    return PortalStartedResponse.of(
        await door.sign_in.start(
            door.tenant_id,
            kind=body.kind,
            address=body.address,
            dob=body.dob,
            captcha=body.captcha,
            caller=door.caller,
        )
    )


class PortalInviteSignInRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    dob: str = Field(min_length=8, max_length=10)
    captcha: str = Field(default="", max_length=4000)


@public_router.post("/sign-in/invite")
async def start_portal_invite_sign_in(
    body: PortalInviteSignInRequest, door: Door
) -> PortalStartedResponse:
    """From an invitation link: the code goes to the phone or email on file."""
    return PortalStartedResponse.of(
        await door.sign_in.start_from_invite(
            door.tenant_id,
            token=body.token,
            dob=body.dob,
            captcha=body.captcha,
            caller=door.caller,
        )
    )


class PortalResendRequest(BaseModel):
    address: str = Field(min_length=3, max_length=254)


@public_router.post("/sign-in/{challenge_id}/resend")
async def resend_portal_code(
    challenge_id: UUID, body: PortalResendRequest, door: Door
) -> PortalStartedResponse:
    """A new code, a minute after the last one, to the same phone or email."""
    return PortalStartedResponse.of(
        await door.sign_in.resend(
            door.tenant_id, challenge_id, address=body.address, caller=door.caller
        )
    )


class PortalPatientModel(BaseModel):
    contact_id: UUID
    name: str
    """First name and last initial."""


class PortalSessionResponse(BaseModel):
    patients: list[PortalPatientModel]
    contact_id: UUID | None
    """The patient the session acts for; None until a caregiver chooses."""
    expires_at: datetime
    idle_minutes: int


def _session_view(
    client_session: Session, door_names: list[tuple[UUID, str]]
) -> PortalSessionResponse:
    return PortalSessionResponse(
        patients=[PortalPatientModel(contact_id=cid, name=name) for cid, name in door_names],
        contact_id=client_session.contact_id,
        expires_at=client_session.expires_at,
        idle_minutes=int(SESSION_IDLE.total_seconds() // 60),
    )


class PortalVerifyRequest(BaseModel):
    code: str = Field(min_length=4, max_length=10)


def _set_session(response: Response, settings: Settings, token: str) -> None:
    response.headers[SET_SESSION_HEADER] = token
    if token:
        response.set_cookie(
            session_cookie(settings),
            token,
            httponly=True,
            secure=settings.env != "local",
            samesite="lax",
            path="/",
        )
    else:
        response.delete_cookie(session_cookie(settings), path="/")


@public_router.post("/sign-in/{challenge_id}/verify")
async def verify_portal_code(
    challenge_id: UUID,
    body: PortalVerifyRequest,
    door: Door,
    response: Response,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> PortalSessionResponse:
    """A right code begins a session: the browser gets it as an HttpOnly cookie only."""
    signed = await door.sign_in.verify(
        door.tenant_id, challenge_id, code=body.code, caller=door.caller
    )
    _set_session(response, settings, signed.token)
    return _session_view(
        signed.session,
        await door.sign_in.names(door.tenant_id, signed.session.contact_ids),
    )


@public_router.get("/session")
async def get_portal_session(patient: Patient) -> PortalSessionResponse:
    return _session_view(
        patient.session,
        await patient.sign_in.names(patient.tenant_id, patient.session.contact_ids),
    )


class PortalChooseRequest(BaseModel):
    contact_id: UUID


@public_router.post("/session/patient")
async def choose_portal_patient(
    body: PortalChooseRequest, patient: Patient
) -> PortalSessionResponse:
    """A caregiver picks which patient to act for."""
    changed = await patient.sign_in.choose(patient.tenant_id, patient.token, body.contact_id)
    return _session_view(
        changed, await patient.sign_in.names(patient.tenant_id, changed.contact_ids)
    )


@public_router.post("/sign-out")
async def sign_out_of_portal(
    request: Request,
    door: Door,
    response: Response,
    settings: Annotated[Settings, Depends(get_request_settings)],
) -> None:
    """End the session. Signing out twice is no error."""
    await door.sign_in.end(door.tenant_id, session_token(request, settings))
    _set_session(response, settings, "")


# ---- the patient's records ---------------------------------------------------------------


class PortalHomeResponse(BaseModel):
    open_orders: int
    documents: int
    to_sign: int
    open_requests: int
    balance_cents: int


@public_router.get("/home")
async def get_portal_home(patient: Patient) -> PortalHomeResponse:
    counts = await patient.portal.home(patient.session)
    return PortalHomeResponse(
        open_orders=counts.open_orders,
        documents=counts.documents,
        to_sign=counts.to_sign,
        open_requests=counts.open_requests,
        balance_cents=counts.balance_cents,
    )


class PortalOrderLineModel(BaseModel):
    code: str
    quantity: int
    name: str


class PortalOrderModel(BaseModel):
    id: UUID
    number: str
    status: str
    status_label: str
    created_on: date
    items: list[PortalOrderLineModel]
    delivery: str
    delivery_status: str
    delivery_on: datetime | None
    tracking: str


@public_router.get("/orders")
async def list_portal_orders(patient: Patient) -> list[PortalOrderModel]:
    return [
        PortalOrderModel(
            id=o.id,
            number=o.number,
            status=o.status,
            status_label=o.status_label,
            created_on=o.created_on,
            items=[
                PortalOrderLineModel(code=i.code, quantity=i.quantity, name=i.name) for i in o.items
            ],
            delivery=o.delivery,
            delivery_status=o.delivery_status,
            delivery_on=o.delivery_on,
            tracking=o.tracking,
        )
        for o in await patient.portal.orders(patient.session)
    ]


class PortalDocumentModel(BaseModel):
    id: UUID
    title: str
    kind: str
    received_at: datetime
    content_type: str
    order_number: str


@public_router.get("/documents")
async def list_portal_documents(patient: Patient) -> list[PortalDocumentModel]:
    return [
        PortalDocumentModel(
            id=d.id,
            title=d.title,
            kind=d.kind,
            received_at=d.received_at,
            content_type=d.content_type,
            order_number=d.order_number,
        )
        for d in await patient.portal.documents(patient.session)
    ]


@public_router.get("/documents/{document_id}/file")
async def download_portal_document(document_id: UUID, patient: Patient) -> Response:
    """The file, when it is one of the patient's documents the portal shows, or a form
    waiting for their signature."""
    found = await patient.portal.download(patient.session, document_id)
    safe = "".join(c for c in found.title if c.isalnum() or c in " -_.")[:80] or "document"
    return Response(
        content=found.data,
        media_type=found.content_type,
        headers={
            "content-disposition": f'attachment; filename="{safe}"',
            "cache-control": "no-store",
        },
    )


class PortalFormModel(BaseModel):
    id: UUID
    order_id: UUID
    order_number: str
    title: str
    document_id: UUID
    printed_at: datetime


@public_router.get("/forms")
async def list_portal_forms(patient: Patient) -> list[PortalFormModel]:
    """Forms waiting for the patient's signature."""
    return [
        PortalFormModel(
            id=f.id,
            order_id=f.order_id,
            order_number=f.order_number,
            title=f.title,
            document_id=f.document_id,
            printed_at=f.printed_at,
        )
        for f in await patient.portal.forms(patient.session)
    ]


class PortalSignRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    relation: str = Field(default="Self", max_length=60)
    drawing: str = Field(default="", max_length=300_000)
    """A drawn signature as a base64 PNG. Optional."""
    agreed: bool


@public_router.post("/forms/{order_id}/{form_id}/sign")
async def sign_portal_form(
    order_id: UUID, form_id: UUID, body: PortalSignRequest, patient: Patient
) -> None:
    """Sign a form waiting for the patient. Typing the name, and ticking the box, is the
    signature; a drawing may be added."""
    try:
        drawing = base64.b64decode(body.drawing, validate=True) if body.drawing else b""
    except (binascii.Error, ValueError) as error:
        raise ValidationError("the drawn signature could not be read") from error
    if len(drawing) > MAX_DRAWING:
        raise ValidationError("the drawn signature is too large")
    await patient.portal.sign(
        patient.session,
        order_id,
        form_id,
        name=body.name,
        relation=body.relation,
        drawing=drawing,
        agreed=body.agreed,
    )


class PortalInvoiceModel(BaseModel):
    id: UUID
    number: str
    issued_on: date
    due_on: date | None
    amount_cents: int
    open_cents: int
    status: str


class PortalPayLinkModel(BaseModel):
    id: UUID
    amount_cents: int
    description: str
    url: str
    created_at: datetime


class PortalBillsResponse(BaseModel):
    balance_cents: int
    currency: str
    invoices: list[PortalInvoiceModel]
    pay_links: list[PortalPayLinkModel]
    can_pay: bool
    pay_minimum_cents: int
    pay_fee_cents: int
    pay_fee_basis_points: int
    """An online payment fee on top: a fixed amount plus hundredths of a percent."""


@public_router.get("/bills")
async def get_portal_bills(patient: Patient) -> PortalBillsResponse:
    bills = await patient.portal.bills(patient.session)
    return PortalBillsResponse(
        balance_cents=bills.balance_cents,
        currency=bills.currency,
        invoices=[
            PortalInvoiceModel(
                id=i.id,
                number=i.number,
                issued_on=i.issued_on,
                due_on=i.due_on,
                amount_cents=i.amount_cents,
                open_cents=i.open_cents,
                status=i.status,
            )
            for i in bills.invoices
        ],
        pay_links=[
            PortalPayLinkModel(
                id=p.id,
                amount_cents=p.amount_cents,
                description=p.description,
                url=p.url,
                created_at=p.created_at,
            )
            for p in bills.pay_links
        ],
        can_pay=bills.can_pay,
        pay_minimum_cents=bills.pay_minimum_cents,
        pay_fee_cents=bills.pay_fee_cents,
        pay_fee_basis_points=bills.pay_fee_basis_points,
    )


class PortalPayRequest(BaseModel):
    return_url: str = Field(min_length=8, max_length=500)
    amount_cents: int | None = Field(default=None, gt=0, le=100_000_000)
    """The part of the balance to pay; the whole balance when left out."""


class PortalPayResponse(BaseModel):
    url: str
    """The payment provider's page."""


@public_router.post("/bills/pay")
async def pay_portal_balance(body: PortalPayRequest, patient: Patient) -> PortalPayResponse:
    """A payment link for the balance, through billing. The patient pays on the provider's
    page; billing records the payment from the provider's verified answer."""
    return PortalPayResponse(
        url=await patient.portal.pay(patient.session, body.return_url, body.amount_cents)
    )


class PortalDetailsResponse(BaseModel):
    first_name: str
    last_name: str
    mobile: str
    phone: str
    email: str
    address: str
    address2: str
    city: str
    state: str
    zip: str


@public_router.get("/details")
async def get_portal_details(patient: Patient) -> PortalDetailsResponse:
    view = await patient.portal.details(patient.session)
    return PortalDetailsResponse(
        first_name=view.first_name,
        last_name=view.last_name,
        mobile=view.mobile,
        phone=view.phone,
        email=view.email,
        address=view.address,
        address2=view.address2,
        city=view.city,
        state=view.state,
        zip=view.zip,
    )


class PortalPolicyModel(BaseModel):
    payer_name: str
    rank: str
    member_id_end: str
    active: bool
    starts_on: date | None
    ends_on: date | None


@public_router.get("/insurance")
async def get_portal_insurance(patient: Patient) -> list[PortalPolicyModel]:
    return [
        PortalPolicyModel(
            payer_name=p.payer_name,
            rank=p.rank,
            member_id_end=p.member_id_end,
            active=p.active,
            starts_on=p.starts_on,
            ends_on=p.ends_on,
        )
        for p in await patient.portal.insurance(patient.session)
    ]


class PortalAskedFieldModel(BaseModel):
    name: str
    label: str
    value: str


class PortalAskedModel(BaseModel):
    id: UUID
    kind: str
    kind_label: str
    status: str
    status_label: str
    created_at: datetime
    decided_at: datetime | None
    reason: str
    fields: list[PortalAskedFieldModel]

    @classmethod
    def of(cls, request: ChangeRequest) -> PortalAskedModel:
        labels = {**FIELDS[request.kind], **CARD_LABEL}
        return cls(
            id=request.id,
            kind=request.kind,
            kind_label=REQUEST_KIND_LABEL[request.kind],
            status=request.status,
            status_label=REQUEST_STATUS_LABEL[request.status],
            created_at=request.created_at,
            decided_at=request.decided_at,
            reason=request.reason,
            fields=[
                PortalAskedFieldModel(name=n, label=labels.get(n, n), value=v)
                for n, v in request.values.items()
            ],
        )


@public_router.get("/requests")
async def list_portal_patient_requests(patient: Patient) -> list[PortalAskedModel]:
    return [PortalAskedModel.of(r) for r in await patient.portal.requests(patient.session)]


class PortalAskRequest(BaseModel):
    kind: Literal["details", "insurance"]
    values: dict[str, str] = Field(max_length=20)


@public_router.post("/requests")
async def ask_portal_change(body: PortalAskRequest, patient: Patient) -> PortalAskedModel:
    """Ask the office to change contact details or insurance. A person approves it."""
    return PortalAskedModel.of(await patient.portal.ask(patient.session, body.kind, body.values))


class PortalOfficeModel(BaseModel):
    name: str
    line1: str
    line2: str
    city: str
    state: str
    zip: str
    phone: str
    miles: float | None


class PortalOfficesResponse(BaseModel):
    zip: str
    offices: list[PortalOfficeModel]


@public_router.get("/offices")
async def list_portal_offices(
    patient: Patient, zip: Annotated[str, Query(max_length=10)] = ""
) -> PortalOfficesResponse:
    """The organization's offices, nearest the ZIP code (the patient's own by default)."""
    asked, found = await patient.portal.offices(patient.session, zip)
    return PortalOfficesResponse(
        zip=asked,
        offices=[
            PortalOfficeModel(
                name=o.name,
                line1=o.line1,
                line2=o.line2,
                city=o.city,
                state=o.state,
                zip=o.zip,
                phone=o.phone,
                miles=o.miles,
            )
            for o in found
        ],
    )


class PortalCardRequest(BaseModel):
    side: Literal["front", "back"]
    content_type: str = Field(max_length=100)
    data: str = Field(min_length=4, max_length=14_000_000)
    """The photo, base64."""


@public_router.post("/requests/{request_id}/card")
async def add_portal_card_photo(
    request_id: UUID, body: PortalCardRequest, patient: Patient
) -> PortalAskedModel:
    """A photo of the insurance card on an insurance request still waiting."""
    try:
        data = base64.b64decode(body.data, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValidationError("that photo could not be read") from error
    return PortalAskedModel.of(
        await patient.portal.attach_card(
            patient.session,
            request_id,
            side=body.side,
            data=data,
            content_type=body.content_type,
        )
    )


@public_router.post("/requests/{request_id}/withdraw")
async def withdraw_portal_change(request_id: UUID, patient: Patient) -> PortalAskedModel:
    return PortalAskedModel.of(await patient.portal.withdraw(patient.session, request_id))


# ---- any secure link -----------------------------------------------------------------------


class LinkCheckRequest(BaseModel):
    token: str = Field(min_length=20, max_length=200)
    purpose: str = Field(min_length=3, max_length=64)


class LinkCheckResponse(BaseModel):
    state: str
    """`open`, `expired`, `used` or `withdrawn`."""
    message: str
    """What to tell the person when it no longer works."""


@link_router.post("/check")
async def check_secure_link(
    tenant_id: UUID,
    body: LinkCheckRequest,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[PortalRuntime, Depends(get_portal_runtime)],
) -> LinkCheckResponse:
    """Whether a link still works, before its page asks anything. A token that is not a
    link for this purpose is answered as not found."""
    async with get_databases(settings).tenant(tenant_id) as session:
        links = runtime.links(session)
        try:
            await links.open(tenant_id, body.token, body.purpose)
        except LinkRefused as refused:
            return LinkCheckResponse(state=refused.state, message=refused.message)
        finally:
            await session.commit()
        return LinkCheckResponse(state="open", message="")
