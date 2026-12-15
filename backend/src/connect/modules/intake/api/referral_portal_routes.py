"""The referral portal's routes.

Public, under `/public/portal/{tenant_id}/referrals`: a referral source signs in with an
email and a one-time code, then finds a location, registers a patient with documents and
sees what they sent. The session travels as the patient portal's does (the BFF keeps it in
the portal's HttpOnly cookie for `/public/portal/...` and passes it on as
`x-portal-session`; page code never sees it), so there is one outside sign-in mechanism.

Staff, under `/tenants/{tenant_id}/intake/referral-portal`: the settings and the listed
locations need `intake.settings`; the referral sources and their referrals need
`intake.referral_sources` (read to look, write to invite, switch off or decline).
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.intake.application.referral_portal import (
    FacilityView,
    LocationRow,
    ReferralDesk,
    ReferralSignIn,
    ReferralStaff,
    Started,
    SubmissionView,
    UploadedFile,
)
from connect.modules.intake.domain.referral_portal import (
    FILE_KIND_LABEL,
    MAX_FILES,
    PATIENT_FIELDS,
    PATIENT_LABEL,
    PROGRESS_LABEL,
    SESSION_IDLE,
    USER_STATUS_LABEL,
    FileKind,
    FoundLocation,
    ListedLocation,
    PatientEntry,
    PortalSettings,
    ReferralUser,
    SubmissionStatus,
)
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import (
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import INTAKE_REFERRAL_SOURCES, INTAKE_SETTINGS, Level
from connect.platform.security.policies import require_tenant_access

SESSION_HEADER = "x-portal-session"
"""The outside person's session token, as the BFF passes it on from the portal's cookie."""
SET_SESSION_HEADER = "x-portal-session-set"
"""The API's answer to a sign-in or sign-out, which the BFF turns into the portal's cookie."""

SEE_SETTINGS = needs(INTAKE_SETTINGS, Level.READ)
CHANGE_SETTINGS = needs(INTAKE_SETTINGS, Level.WRITE)
SEE_SOURCES = needs(INTAKE_REFERRAL_SOURCES, Level.READ)
CHANGE_SOURCES = needs(INTAKE_REFERRAL_SOURCES, Level.WRITE)

MAX_UPLOAD_CHARS = 35_000_000
"""25 MB of files, base64 encoded, with room for the JSON around them."""


def session_cookie(settings: Settings) -> str:
    return "connect-portal" if settings.env == "local" else "__Host-connect-portal"


@dataclass(frozen=True, slots=True)
class ReferralRuntime:
    sign_in: Callable[[AsyncSession], ReferralSignIn]
    desk: Callable[[AsyncSession], ReferralDesk]
    staff: Callable[[AsyncSession], ReferralStaff]


def get_referral_runtime(request: Request) -> ReferralRuntime:
    runtime = getattr(request.app.state, "referral_portal", None)
    if not isinstance(runtime, ReferralRuntime):
        raise ServiceUnavailableError("the referral portal is not configured")
    return runtime


Runtime = Annotated[ReferralRuntime, Depends(get_referral_runtime)]
RequestSettings = Annotated[Settings, Depends(get_request_settings)]


@dataclass(frozen=True, slots=True)
class StaffClient:
    tenant_id: UUID
    user_id: UUID
    staff: ReferralStaff


async def get_referral_staff(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: RequestSettings,
    runtime: Runtime,
) -> AsyncIterator[StaffClient]:
    """For the organization's own people, of the organization in the path."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use the referral portal")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield StaffClient(tenant_id, principal.user_id, runtime.staff(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


@dataclass(frozen=True, slots=True)
class Door:
    tenant_id: UUID
    sign_in: ReferralSignIn
    desk: ReferralDesk
    caller: str


def _caller(request: Request) -> str:
    return request.client.host if request.client else ""


async def get_referral_door(
    tenant_id: UUID, request: Request, settings: RequestSettings, runtime: Runtime
) -> AsyncIterator[Door]:
    """Nobody signed in yet. A wrong try is kept even when the call fails."""
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield Door(tenant_id, runtime.sign_in(session), runtime.desk(session), _caller(request))
        finally:
            await session.commit()


def _token(request: Request, settings: Settings) -> str:
    return request.headers.get(SESSION_HEADER, "") or request.cookies.get(
        session_cookie(settings), ""
    )


@dataclass(frozen=True, slots=True)
class Source:
    """A signed-in referral source of one organization."""

    tenant_id: UUID
    user: ReferralUser
    desk: ReferralDesk


async def get_referral_source(
    tenant_id: UUID, request: Request, settings: RequestSettings, runtime: Runtime
) -> AsyncIterator[Source]:
    """Without a live referral session of this organization: 401."""
    token = _token(request, settings)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            _, user = await runtime.sign_in(session).session(tenant_id, token)
        except Exception:
            await session.commit()
            raise
        try:
            yield Source(tenant_id, user, runtime.desk(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Staff = Annotated[StaffClient, Depends(get_referral_staff)]
DoorDep = Annotated[Door, Depends(get_referral_door)]
SourceDep = Annotated[Source, Depends(get_referral_source)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=100000)]

public_router = APIRouter(
    prefix="/public/portal/{tenant_id}/referrals", tags=["intake-referral-portal-public"]
)
router = APIRouter(
    prefix="/tenants/{tenant_id}/intake/referral-portal", tags=["intake-referral-portal"]
)


# ---- shapes ------------------------------------------------------------------------------


class ReferralLocationModel(BaseModel):
    branch_id: UUID
    name: str
    city: str
    state: str
    zip: str
    services: list[str]
    note: str
    miles: float | None

    @classmethod
    def of(cls, found: FoundLocation) -> ReferralLocationModel:
        return cls(
            branch_id=found.branch.id,
            name=found.branch.name,
            city=found.branch.city,
            state=found.branch.state,
            zip=found.branch.zip,
            services=list(found.services),
            note=found.note,
            miles=found.miles,
        )


class ReferralPatientModel(BaseModel):
    first_name: str = Field(min_length=1, max_length=60)
    last_name: str = Field(min_length=1, max_length=60)
    dob: str = Field(min_length=8, max_length=10)
    sex: str = Field(default="", max_length=20)
    phone: str = Field(default="", max_length=30)
    email: str = Field(default="", max_length=254)
    address: str = Field(default="", max_length=120)
    city: str = Field(default="", max_length=60)
    state: str = Field(default="", max_length=2)
    zip: str = Field(default="", max_length=10)
    payer: str = Field(default="", max_length=120)
    member_id: str = Field(default="", max_length=40)
    doctor: str = Field(default="", max_length=120)
    doctor_npi: str = Field(default="", max_length=15)
    doctor_phone: str = Field(default="", max_length=30)
    needed: str = Field(min_length=1, max_length=1000)
    notes: str = Field(default="", max_length=2000)
    discharge_on: str = Field(default="", max_length=10)

    def entry(self) -> PatientEntry:
        return PatientEntry(**self.model_dump())


class ReferralFileModel(BaseModel):
    id: UUID
    kind: FileKind
    kind_label: str
    name: str
    content_type: str
    size_bytes: int


class ReferralSubmissionModel(BaseModel):
    id: UUID
    number: str
    created_at: datetime
    progress: str
    progress_label: str
    patient_name: str
    """The referral source sees the name they typed. Staff lists show initials."""
    service: str
    location: str
    facility: str
    sent_by: str
    files: list[ReferralFileModel]
    decline_reason: str

    @classmethod
    def of(cls, view: SubmissionView, *, full_name: bool) -> ReferralSubmissionModel:
        item = view.submission
        patient = item.patient
        return cls(
            id=item.id,
            number=item.number,
            created_at=item.created_at,
            progress=view.progress,
            progress_label=PROGRESS_LABEL[view.progress],
            patient_name=f"{patient.first_name} {patient.last_name}"
            if full_name
            else patient.initials,
            service=item.service,
            location=view.location,
            facility=view.facility,
            sent_by=view.sent_by,
            files=[
                ReferralFileModel(
                    id=f.id,
                    kind=f.kind,
                    kind_label=FILE_KIND_LABEL[f.kind],
                    name=f.name,
                    content_type=f.content_type,
                    size_bytes=f.size_bytes,
                )
                for f in item.files
            ],
            decline_reason=item.decline_reason,
        )


class ReferralSubmissionsResponse(BaseModel):
    items: list[ReferralSubmissionModel]
    total: int


class ReferralFieldModel(BaseModel):
    name: str
    label: str
    value: str


class ReferralSubmissionDetailResponse(BaseModel):
    submission: ReferralSubmissionModel
    patient: list[ReferralFieldModel]
    status: SubmissionStatus
    handed_over_at: datetime | None
    case_ids: list[UUID]
    problem: str


def _fields(entry: PatientEntry) -> list[ReferralFieldModel]:
    values = entry.as_dict()
    return [
        ReferralFieldModel(name=name, label=PATIENT_LABEL[name], value=values[name])
        for name in PATIENT_FIELDS
        if values[name]
    ]


def _detail(view: SubmissionView) -> ReferralSubmissionDetailResponse:
    item = view.submission
    return ReferralSubmissionDetailResponse(
        submission=ReferralSubmissionModel.of(view, full_name=True),
        patient=_fields(item.patient),
        status=item.status,
        handed_over_at=item.handed_over_at,
        case_ids=list(item.case_ids),
        problem=item.problem,
    )


# ---- the referral source's side ---------------------------------------------------------


class ReferralDoorResponse(BaseModel):
    organization: str
    phone: str
    open: bool
    """False: online referrals are not open; the page says to fax or call."""
    welcome: str
    captcha: str
    captcha_key: str


@public_router.get("")
async def get_referral_portal_door(door: DoorDep) -> ReferralDoorResponse:
    """The sign-in page's header: the organization, whether the portal is open, the CAPTCHA."""
    organization = await door.desk.organization(door.tenant_id)
    settings = await door.desk.settings(door.tenant_id)
    return ReferralDoorResponse(
        organization=organization.name,
        phone=organization.phone,
        open=settings.enabled,
        welcome=settings.welcome if settings.enabled else "",
        captcha=door.sign_in.captcha_name,
        captcha_key=door.sign_in.captcha_key,
    )


class ReferralStartedResponse(BaseModel):
    challenge_id: UUID
    sent_to: str
    resend_after_seconds: int
    message: str
    local_code: str

    @classmethod
    def of(cls, started: Started) -> ReferralStartedResponse:
        return cls(
            challenge_id=started.challenge_id,
            sent_to=started.sent_to,
            resend_after_seconds=started.resend_after_seconds,
            message=started.message,
            local_code=started.local_code,
        )


class ReferralSignInRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    captcha: str = Field(default="", max_length=4000)


@public_router.post("/sign-in")
async def start_referral_sign_in(
    body: ReferralSignInRequest, door: DoorDep
) -> ReferralStartedResponse:
    """Send a code when the email is a referral source's. The answer is the same when not."""
    return ReferralStartedResponse.of(
        await door.sign_in.start(
            door.tenant_id, email=body.email, captcha=body.captcha, caller=door.caller
        )
    )


class ReferralResendRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)


@public_router.post("/sign-in/{challenge_id}/resend")
async def resend_referral_code(
    challenge_id: UUID, body: ReferralResendRequest, door: DoorDep
) -> ReferralStartedResponse:
    return ReferralStartedResponse.of(
        await door.sign_in.resend(
            door.tenant_id, challenge_id, email=body.email, caller=door.caller
        )
    )


class ReferralMeResponse(BaseModel):
    name: str
    email: str
    facility: str
    idle_minutes: int


async def _me(desk: ReferralDesk, tenant_id: UUID, user: ReferralUser) -> ReferralMeResponse:
    return ReferralMeResponse(
        name=user.name,
        email=user.email,
        facility=await desk.facility_name(tenant_id, user.place_id),
        idle_minutes=int(SESSION_IDLE.total_seconds() // 60),
    )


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


class ReferralVerifyRequest(BaseModel):
    code: str = Field(min_length=4, max_length=10)


@public_router.post("/sign-in/{challenge_id}/verify")
async def verify_referral_code(
    challenge_id: UUID,
    body: ReferralVerifyRequest,
    door: DoorDep,
    response: Response,
    settings: RequestSettings,
) -> ReferralMeResponse:
    """A right code begins a session: the browser gets it as an HttpOnly cookie only."""
    signed = await door.sign_in.verify(
        door.tenant_id, challenge_id, code=body.code, caller=door.caller
    )
    _set_session(response, settings, signed.token)
    return await _me(door.desk, door.tenant_id, signed.user)


@public_router.get("/me")
async def get_referral_me(source: SourceDep) -> ReferralMeResponse:
    return await _me(source.desk, source.tenant_id, source.user)


@public_router.post("/sign-out")
async def sign_out_of_referral_portal(
    request: Request, door: DoorDep, response: Response, settings: RequestSettings
) -> None:
    """End the session. Signing out twice is no error."""
    await door.sign_in.end(door.tenant_id, _token(request, settings))
    _set_session(response, settings, "")


class ReferralLocationsResponse(BaseModel):
    locations: list[ReferralLocationModel]
    services: list[str]


@public_router.get("/locations")
async def find_referral_locations(
    source: SourceDep,
    zip: Annotated[str, Query(max_length=10)] = "",
    city: Annotated[str, Query(max_length=60)] = "",
    service: Annotated[str, Query(max_length=60)] = "",
) -> ReferralLocationsResponse:
    """The organization's listed locations, nearest the ZIP code first."""
    found = await source.desk.locations(source.tenant_id, zip_code=zip, city=city, service=service)
    return ReferralLocationsResponse(
        locations=[ReferralLocationModel.of(item) for item in found],
        services=await source.desk.services(source.tenant_id),
    )


class ReferralUploadModel(BaseModel):
    name: str = Field(default="", max_length=200)
    kind: FileKind = "other"
    content_type: str = Field(default="", max_length=100)
    data: str = Field(min_length=1, max_length=MAX_UPLOAD_CHARS)
    """The file, base64 encoded."""


class ReferralSubmitRequest(BaseModel):
    patient: ReferralPatientModel
    branch_id: UUID | None = None
    service: str = Field(default="", max_length=200)
    files: list[ReferralUploadModel] = Field(default_factory=list, max_length=MAX_FILES)


@public_router.post("/submissions")
async def send_referral(body: ReferralSubmitRequest, source: SourceDep) -> ReferralSubmissionModel:
    """Register a patient with the documents. It goes to the office's Intake within minutes;
    a person there confirms the patient."""
    uploads: list[UploadedFile] = []
    for item in body.files:
        try:
            data = base64.b64decode(item.data, validate=True)
        except binascii.Error, ValueError:
            raise ValidationError("a file could not be read") from None
        uploads.append(UploadedFile(item.name, item.kind, item.content_type, data))
    view = await source.desk.submit(
        source.tenant_id,
        source.user,
        patient=body.patient.entry(),
        branch_id=body.branch_id,
        service=body.service,
        files=uploads,
    )
    return ReferralSubmissionModel.of(view, full_name=True)


@public_router.get("/submissions")
async def list_my_referrals(
    source: SourceDep, limit: Limit = 50, offset: Offset = 0
) -> ReferralSubmissionsResponse:
    """What this referral source sent, newest first, and where each stands."""
    found, total = await source.desk.mine(source.tenant_id, source.user, limit=limit, offset=offset)
    return ReferralSubmissionsResponse(
        items=[ReferralSubmissionModel.of(view, full_name=True) for view in found], total=total
    )


class ReferralSentResponse(BaseModel):
    submission: ReferralSubmissionModel
    patient: list[ReferralFieldModel]


@public_router.get("/submissions/{submission_id}")
async def get_my_referral(submission_id: UUID, source: SourceDep) -> ReferralSentResponse:
    view = await source.desk.one(source.tenant_id, source.user, submission_id)
    return ReferralSentResponse(
        submission=ReferralSubmissionModel.of(view, full_name=True),
        patient=_fields(view.submission.patient),
    )


# ---- the organization's people -----------------------------------------------------------


class ReferralPortalSettingsResponse(BaseModel):
    enabled: bool
    welcome: str
    portal_url: str
    updated_at: datetime | None
    updated_by: UUID | None


def _settings_view(staff: ReferralStaff, found: PortalSettings) -> ReferralPortalSettingsResponse:
    return ReferralPortalSettingsResponse(
        enabled=found.enabled,
        welcome=found.welcome,
        portal_url=staff.portal_url(found.tenant_id),
        updated_at=found.updated_at,
        updated_by=found.updated_by,
    )


@router.get("/settings", **SEE_SETTINGS)
async def get_referral_portal_settings(client: Staff) -> ReferralPortalSettingsResponse:
    return _settings_view(client.staff, await client.staff.settings(client.tenant_id))


class ReferralPortalSettingsRequest(BaseModel):
    enabled: bool
    welcome: str = Field(default="", max_length=1000)


@router.put("/settings", **CHANGE_SETTINGS)
async def save_referral_portal_settings(
    body: ReferralPortalSettingsRequest, client: Staff
) -> ReferralPortalSettingsResponse:
    """Open or close online referrals. Closing ends every referral source's session."""
    saved = await client.staff.save_settings(
        client.tenant_id, client.user_id, enabled=body.enabled, welcome=body.welcome
    )
    return _settings_view(client.staff, saved)


class ReferralPortalLocationModel(BaseModel):
    branch_id: UUID
    name: str
    city: str
    state: str
    zip: str
    active: bool
    listed: bool
    services: list[str]
    note: str
    updated_at: datetime | None

    @classmethod
    def of(cls, row: LocationRow) -> ReferralPortalLocationModel:
        return cls(
            branch_id=row.branch.id,
            name=row.branch.name,
            city=row.branch.city,
            state=row.branch.state,
            zip=row.branch.zip,
            active=row.branch.active,
            listed=row.location.listed,
            services=list(row.location.services),
            note=row.location.note,
            updated_at=row.location.updated_at,
        )


@router.get("/locations", **SEE_SETTINGS)
async def list_referral_portal_locations(client: Staff) -> list[ReferralPortalLocationModel]:
    """Every branch, and whether and how the portal lists it."""
    return [
        ReferralPortalLocationModel.of(row)
        for row in await client.staff.locations(client.tenant_id)
    ]


class ReferralPortalLocationRequest(BaseModel):
    listed: bool
    services: list[str] = Field(default_factory=list, max_length=30)
    note: str = Field(default="", max_length=500)


@router.put("/locations/{branch_id}", **CHANGE_SETTINGS)
async def save_referral_portal_location(
    branch_id: UUID, body: ReferralPortalLocationRequest, client: Staff
) -> ReferralPortalLocationModel:
    saved: ListedLocation = await client.staff.save_location(
        client.tenant_id,
        client.user_id,
        branch_id,
        listed=body.listed,
        services=body.services,
        note=body.note,
    )
    row = next(
        (
            item
            for item in await client.staff.locations(client.tenant_id)
            if item.branch.id == branch_id
        ),
        None,
    )
    if row is None:  # pragma: no cover - the branch was just found
        raise ValidationError("that location is not one of your branches")
    return ReferralPortalLocationModel.of(LocationRow(row.branch, saved))


class ReferralFacilityModel(BaseModel):
    id: UUID
    name: str
    city: str
    state: str

    @classmethod
    def of(cls, found: FacilityView) -> ReferralFacilityModel:
        return cls(id=found.id, name=found.name, city=found.city, state=found.state)


@router.get("/facilities", **SEE_SOURCES)
async def find_referral_facilities(
    client: Staff, q: Annotated[str, Query(max_length=100)] = ""
) -> list[ReferralFacilityModel]:
    """Facilities in the directory, to invite a referral source at."""
    return [
        ReferralFacilityModel.of(item)
        for item in await client.staff.facilities(client.tenant_id, q)
    ]


class ReferralSourceModel(BaseModel):
    id: UUID
    place_id: UUID
    facility: str
    first_name: str
    last_name: str
    email: str
    phone: str
    title: str
    status: Literal["invited", "active", "disabled"]
    status_label: str
    invited_at: datetime | None
    invite_sent: bool
    last_sign_in_at: datetime | None
    disabled_at: datetime | None

    @classmethod
    def of(cls, user: ReferralUser, facility: str) -> ReferralSourceModel:
        return cls(
            id=user.id,
            place_id=user.place_id,
            facility=facility,
            first_name=user.first_name,
            last_name=user.last_name,
            email=user.email,
            phone=user.phone,
            title=user.title,
            status=user.status,
            status_label=USER_STATUS_LABEL[user.status],
            invited_at=user.invited_at,
            invite_sent=user.invite_sent,
            last_sign_in_at=user.last_sign_in_at,
            disabled_at=user.disabled_at,
        )


async def _source(client: StaffClient, user: ReferralUser) -> ReferralSourceModel:
    facilities = {
        found.id: facility
        for found, facility in await client.staff.users(client.tenant_id, place_id=user.place_id)
    }
    return ReferralSourceModel.of(user, facilities.get(user.id, ""))


@router.get("/sources", **SEE_SOURCES)
async def list_referral_sources(
    client: Staff, place_id: UUID | None = None
) -> list[ReferralSourceModel]:
    return [
        ReferralSourceModel.of(user, facility)
        for user, facility in await client.staff.users(client.tenant_id, place_id=place_id)
    ]


class ReferralInviteRequest(BaseModel):
    place_id: UUID
    first_name: str = Field(min_length=1, max_length=60)
    last_name: str = Field(min_length=1, max_length=60)
    email: str = Field(min_length=3, max_length=254)
    phone: str = Field(default="", max_length=30)
    title: str = Field(default="", max_length=80)


@router.post("/sources", **CHANGE_SOURCES)
async def invite_referral_source(body: ReferralInviteRequest, client: Staff) -> ReferralSourceModel:
    """Add a referral source at a facility and email them the portal's address."""
    user = await client.staff.invite(
        client.tenant_id,
        client.user_id,
        place_id=body.place_id,
        first_name=body.first_name,
        last_name=body.last_name,
        email=body.email,
        phone=body.phone,
        title=body.title,
    )
    return await _source(client, user)


@router.post("/sources/{user_id}/invite", **CHANGE_SOURCES)
async def reinvite_referral_source(user_id: UUID, client: Staff) -> ReferralSourceModel:
    return await _source(client, await client.staff.resend_invite(client.tenant_id, user_id))


class ReferralEnabledRequest(BaseModel):
    enabled: bool


@router.put("/sources/{user_id}/enabled", **CHANGE_SOURCES)
async def switch_referral_source(
    user_id: UUID, body: ReferralEnabledRequest, client: Staff
) -> ReferralSourceModel:
    """Switch a referral source off (their session ends) or back on."""
    user = await client.staff.set_enabled(
        client.tenant_id, client.user_id, user_id, enabled=body.enabled
    )
    return await _source(client, user)


@router.get("/submissions", **SEE_SOURCES)
async def list_referral_submissions(
    client: Staff,
    status: SubmissionStatus | None = None,
    place_id: UUID | None = None,
    user_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> ReferralSubmissionsResponse:
    """Registrations sent through the portal, newest first. Patients by initials."""
    found, total = await client.staff.submissions(
        client.tenant_id,
        status=status,
        place_id=place_id,
        user_id=user_id,
        limit=limit,
        offset=offset,
    )
    return ReferralSubmissionsResponse(
        items=[ReferralSubmissionModel.of(view, full_name=False) for view in found], total=total
    )


@router.get("/submissions/{submission_id}", **SEE_SOURCES)
async def get_referral_submission(
    submission_id: UUID, client: Staff
) -> ReferralSubmissionDetailResponse:
    return _detail(await client.staff.submission(client.tenant_id, submission_id))


@router.get("/submissions/{submission_id}/files/{file_id}", **SEE_SOURCES)
async def get_referral_submission_file(
    submission_id: UUID, file_id: UUID, client: Staff
) -> Response:
    item, data = await client.staff.file(client.tenant_id, submission_id, file_id)
    ending = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}.get(
        item.content_type, "tif"
    )
    return Response(
        content=data,
        media_type=item.content_type,
        headers={
            "content-disposition": f'attachment; filename="referral-{item.id.hex[-8:]}.{ending}"',
            "cache-control": "no-store",
        },
    )


class ReferralDeclineRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@router.post("/submissions/{submission_id}/decline", **CHANGE_SOURCES)
async def decline_referral_submission(
    submission_id: UUID, body: ReferralDeclineRequest, client: Staff
) -> ReferralSubmissionDetailResponse:
    """A registration not yet in Intake is declined; the referral source sees the reason."""
    return _detail(
        await client.staff.decline(client.tenant_id, client.user_id, submission_id, body.reason)
    )
