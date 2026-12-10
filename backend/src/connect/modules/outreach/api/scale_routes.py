"""Sam at scale (campaigns Phase 6): several mailboxes, deliverability, booking events,
experiments, and one organization's line in the agency overview.

Signed-in routes are under `/tenants/{id}/sales-agent` and are checked like every Sam
route: the person must belong to that organization (the tenant in the path is checked
against the signed-in person, never trusted on its own). The one public route is the
booking webhook, which acts only on a request signed with that organization's secret.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from connect.modules.outreach.api.dependencies import (
    ClientSales,
    OutreachRuntime,
    get_client_sales,
    get_outreach_runtime,
    get_paid_sales,
    tenant_session,
)
from connect.modules.outreach.api.mailbox_routes import (
    ConnectResponse,
    MailboxAppBody,
    MailboxResponse,
    MicrosoftConnectBody,
)
from connect.modules.outreach.api.permissions import (
    APPROVE_CAMPAIGNS,
    CHANGE_CAMPAIGNS,
    CHANGE_LEADS,
    CHANGE_MAILBOX,
    CHANGE_SENDING,
    CHANGE_SETTINGS,
    SEE_CAMPAIGNS,
    SEE_MAILBOX,
    SEE_SETTINGS,
)
from connect.modules.outreach.application.agency import AgencySummary
from connect.modules.outreach.application.booking import HookStatus, MeetingDesk
from connect.modules.outreach.application.deliverability import MailboxHealthView
from connect.modules.outreach.application.mailboxes import MailboxView
from connect.modules.outreach.domain.booking import SIGNATURE_HEADER, BookingRefused
from connect.modules.outreach.domain.deliverability import Forecast, Rates, SendingRules
from connect.modules.outreach.domain.experiments import ArmResult, ExperimentResult
from connect.modules.outreach.domain.mailbox import DEFAULT_KEY
from connect.modules.outreach.infrastructure.campaign_repository import SqlCampaignStore
from connect.modules.outreach.infrastructure.repository import SqlHandoffStore, SqlLeadStore
from connect.modules.outreach.infrastructure.scale_repository import SqlScaleStore
from connect.platform.auth.dependencies import get_request_settings
from connect.platform.common.errors import ConnectError, ValidationError
from connect.platform.config.settings import Settings

router = APIRouter(prefix="/tenants/{tenant_id}/sales-agent", tags=["sales-agent"])
public_router = APIRouter(prefix="/outreach", tags=["outreach-public"])

Client = Annotated[ClientSales, Depends(get_paid_sales)]
Viewer = Annotated[ClientSales, Depends(get_client_sales)]


def _mailbox_id(key: str) -> UUID | None:
    if key == DEFAULT_KEY:
        return None
    try:
        return UUID(key)
    except ValueError:
        raise ValidationError("choose a mailbox from the list") from None


# Mailboxes


class MailboxItemResponse(BaseModel):
    # Empty for the main mailbox.
    id: str
    label: str
    from_name: str
    signature: str
    daily_cap: int
    is_default: bool
    connection: MailboxResponse
    # Campaigns (not finished) that send from it.
    campaigns: list[str]

    @classmethod
    def of(cls, view: MailboxView) -> MailboxItemResponse:
        return cls(
            id="" if view.mailbox_id is None else str(view.mailbox_id),
            label=view.label,
            from_name=view.from_name,
            signature=view.signature,
            daily_cap=view.daily_cap,
            is_default=view.is_default,
            connection=MailboxResponse.of(view.status),
            campaigns=list(view.campaigns),
        )


class MailboxListResponse(BaseModel):
    items: list[MailboxItemResponse]


class MailboxDetailsBody(BaseModel):
    label: str = Field(max_length=200)
    from_name: str = Field(default="", max_length=200)
    signature: str = Field(default="", max_length=2000)
    daily_cap: int = Field(ge=1, le=10_000)


@router.get("/mailboxes", **SEE_MAILBOX)
async def list_mailboxes(client: Client) -> MailboxListResponse:
    """The main mailbox first, then every other one."""
    return MailboxListResponse(
        items=[
            MailboxItemResponse.of(item) for item in await client.mailboxes.list(client.tenant_id)
        ]
    )


@router.post("/mailboxes", **CHANGE_MAILBOX)
async def add_mailbox(body: MailboxDetailsBody, client: Client) -> MailboxItemResponse:
    """Add a mailbox. Connect it next; it sends only for campaigns that pick it."""
    return MailboxItemResponse.of(
        await client.mailboxes.add(
            client.tenant_id,
            administrator=client.actor.administrator,
            by=client.actor.user_id,
            label=body.label,
            from_name=body.from_name,
            signature=body.signature,
            daily_cap=body.daily_cap,
        )
    )


@router.put("/mailboxes/{mailbox_id}", **CHANGE_MAILBOX)
async def update_mailbox(
    mailbox_id: UUID, body: MailboxDetailsBody, client: Client
) -> MailboxItemResponse:
    return MailboxItemResponse.of(
        await client.mailboxes.update(
            client.tenant_id,
            mailbox_id,
            administrator=client.actor.administrator,
            by=client.actor.user_id,
            label=body.label,
            from_name=body.from_name,
            signature=body.signature,
            daily_cap=body.daily_cap,
        )
    )


@router.delete("/mailboxes/{mailbox_id}", **CHANGE_MAILBOX)
async def remove_mailbox(mailbox_id: UUID, client: Client) -> MailboxListResponse:
    """Remove a mailbox no campaign sends from."""
    await client.mailboxes.remove(
        client.tenant_id,
        mailbox_id,
        administrator=client.actor.administrator,
        by=client.actor.user_id,
    )
    return await list_mailboxes(client)


@router.put("/mailboxes/{mailbox_id}/app", **CHANGE_MAILBOX)
async def save_extra_mailbox_app(
    mailbox_id: UUID, body: MailboxAppBody, client: Client
) -> MailboxResponse:
    """This mailbox's Google client id and secret, encrypted. Never sent back."""
    return MailboxResponse.of(
        await client.mailbox.save_app(
            client.tenant_id,
            administrator=client.actor.administrator,
            client_id=body.client_id,
            client_secret=body.client_secret,
            mailbox_id=mailbox_id,
        )
    )


@router.post("/mailboxes/{mailbox_id}/connect", **CHANGE_MAILBOX)
async def connect_extra_mailbox(mailbox_id: UUID, client: Client) -> ConnectResponse:
    return ConnectResponse(
        url=await client.mailbox.start(
            client.tenant_id,
            administrator=client.actor.administrator,
            user_id=client.actor.user_id,
            mailbox_id=mailbox_id,
        )
    )


@router.post("/mailboxes/{mailbox_id}/microsoft/connect", **CHANGE_MAILBOX)
async def connect_extra_microsoft_mailbox(
    mailbox_id: UUID, body: MicrosoftConnectBody, client: Client
) -> ConnectResponse:
    return ConnectResponse(
        url=await client.mailbox.start_microsoft(
            client.tenant_id,
            administrator=client.actor.administrator,
            user_id=client.actor.user_id,
            mailbox_type=body.mailbox_type,
            shared_address=body.shared_address,
            read_replies=body.read_replies,
            login_hint=body.login_hint,
            mailbox_id=mailbox_id,
        )
    )


@router.post("/mailboxes/{mailbox_id}/microsoft/check", **CHANGE_MAILBOX)
async def check_extra_shared_mailbox(mailbox_id: UUID, client: Client) -> MailboxResponse:
    return MailboxResponse.of(
        await client.mailbox.check_shared(
            client.tenant_id, administrator=client.actor.administrator, mailbox_id=mailbox_id
        )
    )


@router.delete("/mailboxes/{mailbox_id}/connection", **CHANGE_MAILBOX)
async def disconnect_extra_mailbox(mailbox_id: UUID, client: Client) -> MailboxResponse:
    """Forget this mailbox's sign-in. Its name and sending details stay."""
    return MailboxResponse.of(
        await client.mailbox.disconnect(
            client.tenant_id, administrator=client.actor.administrator, mailbox_id=mailbox_id
        )
    )


class CampaignMailboxBody(BaseModel):
    # Empty (or null) for the main mailbox.
    mailbox_id: UUID | None = None


class CampaignMailboxResponse(BaseModel):
    campaign_id: UUID
    mailbox_id: str


@router.put("/campaigns/{campaign_id}/mailbox", **CHANGE_CAMPAIGNS)
async def set_campaign_mailbox(
    campaign_id: UUID, body: CampaignMailboxBody, client: Client
) -> CampaignMailboxResponse:
    """Send this campaign from another mailbox."""
    campaign = await client.campaigns.set_mailbox(
        client.tenant_id,
        campaign_id,
        body.mailbox_id,
        by=client.actor.user_id,
        administrator=client.actor.administrator,
    )
    return CampaignMailboxResponse(campaign_id=campaign.id, mailbox_id=campaign.mailbox)


# Deliverability


class DomainCheckResponse(BaseModel):
    name: str
    # ok, missing or unknown
    state: str
    fix: str


class RatesResponse(BaseModel):
    days: int
    sends: int
    bounces: int
    complaints: int
    unsubscribes: int
    # Shares of `sends`, 0 to 1, or None before anything was sent.
    bounce_rate: float | None
    complaint_rate: float | None
    unsubscribe_rate: float | None

    @classmethod
    def of(cls, days: int, rates: Rates) -> RatesResponse:
        return cls(
            days=days,
            sends=rates.sends,
            bounces=rates.bounces,
            complaints=rates.complaints,
            unsubscribes=rates.unsubscribes,
            bounce_rate=rates.bounce_rate,
            complaint_rate=rates.complaint_rate,
            unsubscribe_rate=rates.unsubscribe_rate,
        )


class ForecastDayResponse(BaseModel):
    day: str
    needed: int


class ForecastResponse(BaseModel):
    days: int
    daily_cap: int
    needed: list[ForecastDayResponse]
    over_days: int
    peak: int
    peak_day: str | None
    # A plain warning when the campaigns need more than the limit; empty otherwise.
    warning: str

    @classmethod
    def of(cls, forecast: Forecast) -> ForecastResponse:
        return cls(
            days=forecast.days,
            daily_cap=forecast.daily_cap,
            needed=[
                ForecastDayResponse(day=day.isoformat(), needed=count)
                for day, count in forecast.needed
            ],
            over_days=forecast.over_days,
            peak=forecast.peak,
            peak_day=forecast.peak_day.isoformat() if forecast.peak_day else None,
            warning=forecast.warning,
        )


class MailboxHealthResponse(BaseModel):
    # `default` for the main mailbox, else its id.
    key: str
    label: str
    address: str
    domain: str
    connected: bool
    checks: list[DomainCheckResponse]
    rates: list[RatesResponse]
    paused: bool
    pause_reason: str
    paused_at: datetime | None
    fix: str
    warning: str
    forecast: ForecastResponse | None

    @classmethod
    def of(cls, view: MailboxHealthView) -> MailboxHealthResponse:
        return cls(
            key=DEFAULT_KEY if view.mailbox_id is None else str(view.mailbox_id),
            label=view.label,
            address=view.address,
            domain=view.domain,
            connected=view.connected,
            checks=[
                DomainCheckResponse(name=item.name, state=item.state, fix=item.fix)
                for item in view.checks
            ],
            rates=[RatesResponse.of(days, rates) for days, rates in sorted(view.rates.items())],
            paused=view.paused,
            pause_reason=view.pause_reason,
            paused_at=view.paused_at,
            fix=view.fix,
            warning=view.warning,
            forecast=ForecastResponse.of(view.forecast) if view.forecast else None,
        )


class SendingRulesModel(BaseModel):
    # Pause a mailbox's campaigns above this share of bounces (0.05 is 5 %).
    bounce_rate: float = Field(ge=0, le=1)
    # ...once at least this many emails went in the last 7 days.
    min_sends: int = Field(ge=1, le=100_000)
    # ...or at this share of complaints (0.003 is 0.3 %).
    complaint_rate: float = Field(ge=0, le=1)
    # Each version of an experiment needs this many emails before its result shows.
    experiment_min_sends: int = Field(ge=1, le=1_000_000)

    @classmethod
    def of(cls, rules: SendingRules) -> SendingRulesModel:
        return cls(
            bounce_rate=rules.bounce_rate,
            min_sends=rules.min_sends,
            complaint_rate=rules.complaint_rate,
            experiment_min_sends=rules.experiment_min_sends,
        )


class DeliverabilityResponse(BaseModel):
    mailboxes: list[MailboxHealthResponse]
    rules: SendingRulesModel


@router.get("/deliverability", **SEE_MAILBOX)
async def get_deliverability(client: Client) -> DeliverabilityResponse:
    """Per mailbox: SPF, DKIM and DMARC with the fix, bounce, complaint and unsubscribe
    rates over 7 and 30 days, the auto-pause, and the next 30 days against the limit."""
    return DeliverabilityResponse(
        mailboxes=[
            MailboxHealthResponse.of(item)
            for item in await client.deliverability.dashboard(client.tenant_id)
        ],
        rules=SendingRulesModel.of(await client.deliverability.rules(client.tenant_id)),
    )


@router.post("/deliverability/{mailbox_key}/clear", **CHANGE_SENDING)
async def clear_mailbox_pause(mailbox_key: str, client: Client) -> DeliverabilityResponse:
    """The cause is fixed: lift the pause. Each campaign is resumed on its own page."""
    await client.deliverability.clear(
        client.tenant_id,
        _mailbox_id(mailbox_key),
        administrator=client.actor.administrator,
        by=client.actor.user_id,
    )
    return await get_deliverability(client)


@router.put("/sending-rules", **CHANGE_SETTINGS)
async def save_sending_rules(body: SendingRulesModel, client: Client) -> SendingRulesModel:
    return SendingRulesModel.of(
        await client.deliverability.save_rules(
            client.tenant_id,
            administrator=client.actor.administrator,
            by=client.actor.user_id,
            bounce_rate=body.bounce_rate,
            min_sends=body.min_sends,
            complaint_rate=body.complaint_rate,
            experiment_min_sends=body.experiment_min_sends,
        )
    )


# Booking events


class BookingHookResponse(BaseModel):
    # Where the booking tool sends events.
    url: str
    configured: bool
    rotated_at: datetime | None
    available: bool
    # How to sign, for the booking tool's setup.
    signature_header: str = SIGNATURE_HEADER
    # Only right after it was made; never again.
    secret: str = ""

    @classmethod
    def of(cls, status: HookStatus, secret: str = "") -> BookingHookResponse:
        return cls(
            url=status.url,
            configured=status.configured,
            rotated_at=status.rotated_at,
            available=status.available,
            secret=secret,
        )


@router.get("/booking-webhook", **SEE_SETTINGS)
async def get_booking_webhook(client: Client) -> BookingHookResponse:
    return BookingHookResponse.of(await client.meetings.status(client.tenant_id))


@router.post("/booking-webhook/secret", **CHANGE_SETTINGS)
async def rotate_booking_secret(client: Client) -> BookingHookResponse:
    """Make a new signing secret. It is shown once; the old one stops working."""
    status, secret = await client.meetings.rotate(
        client.tenant_id, administrator=client.actor.administrator, by=client.actor.user_id
    )
    return BookingHookResponse.of(status, secret)


class MeetingBody(BaseModel):
    starts_at: datetime | None = None


class MeetingResponse(BaseModel):
    lead_id: UUID
    booked: bool


@router.post("/leads/{lead_id}/meeting", **CHANGE_LEADS)
async def mark_meeting_booked(
    lead_id: UUID, client: Client, body: MeetingBody | None = None
) -> MeetingResponse:
    """A person confirms this lead booked a meeting: emails to them stop, and it counts
    as a meeting in the results."""
    await client.meetings.mark(
        client.tenant_id,
        lead_id,
        by=client.actor.user_id,
        starts_at=body.starts_at if body else None,
    )
    return MeetingResponse(lead_id=lead_id, booked=True)


class BookingEventResponse(BaseModel):
    # booked, already (seen before), or unknown_person (no lead with that address)
    status: str


@public_router.post("/booking/{tenant_id}", response_model=BookingEventResponse)
async def booking_event(
    tenant_id: UUID,
    request: Request,
    runtime: Annotated[OutreachRuntime, Depends(get_outreach_runtime)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    signature: Annotated[str, Header(alias=SIGNATURE_HEADER)] = "",
) -> JSONResponse:
    """A booking tool's confirmed meeting, signed with the organization's secret
    (`X-Connect-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "<t>." + body>`).
    Refused (401) unless signed within five minutes; an event id seen before changes
    nothing."""
    body = await request.body()
    refused = JSONResponse(
        {"detail": "Booking events are not set up for this organization."}, status_code=401
    )
    try:
        async with tenant_session(settings, tenant_id) as session:
            desk = MeetingDesk(
                leads=SqlLeadStore(session),
                campaigns=SqlCampaignStore(session),
                handoffs=SqlHandoffStore(session),
                scale=SqlScaleStore(session),
                secrets=runtime.booking_secrets,
                api_public_url=runtime.api_public_url,
            )
            try:
                outcome = await desk.receive(tenant_id, body, signature)
            except BookingRefused as error:
                return JSONResponse({"detail": str(error)}, status_code=401)
    except ConnectError:
        # An organization that does not exist or cannot serve: the same answer as an
        # unsigned request, so the address says nothing about who is a client.
        return refused
    return JSONResponse({"status": outcome})


# Experiments


class ArmResponse(BaseModel):
    arm: str
    sends: int
    replies: int
    positive: int
    meetings: int
    reply_rate: float | None

    @classmethod
    def of(cls, arm: ArmResult) -> ArmResponse:
        return cls(
            arm=arm.arm,
            sends=arm.sends,
            replies=arm.replies,
            positive=arm.positive,
            meetings=arm.meetings,
            reply_rate=arm.reply_rate,
        )


class ExperimentResponse(BaseModel):
    position: int
    # subject or opening
    kind: str
    # Version B's subject and text, as approved.
    variant_subject: str
    variant_body: str
    a: ArmResponse
    b: ArmResponse
    # Both versions reached the minimum, so the numbers are shown.
    ready: bool
    note: str


class ExperimentListResponse(BaseModel):
    items: list[ExperimentResponse]
    min_sends: int


async def _experiments(client: ClientSales, campaign_id: UUID) -> ExperimentListResponse:
    variants = await client.campaigns.variants(client.tenant_id, campaign_id)
    results: dict[int, ExperimentResult] = {
        item.position: item
        for item in await client.campaigns.experiments(client.tenant_id, campaign_id)
    }
    items: list[ExperimentResponse] = []
    for position, variant in sorted(variants.items()):
        copy = await client.campaigns.template_version(
            client.tenant_id, variant.template_key, variant.template_version
        )
        result = results[position]
        items.append(
            ExperimentResponse(
                position=position,
                kind=variant.kind,
                variant_subject=copy.subject if copy else "",
                variant_body=copy.body if copy else "",
                a=ArmResponse.of(result.a),
                b=ArmResponse.of(result.b),
                ready=result.ready,
                note=result.note,
            )
        )
    rules = await client.deliverability.rules(client.tenant_id)
    return ExperimentListResponse(items=items, min_sends=rules.experiment_min_sends)


@router.get("/campaigns/{campaign_id}/experiments", **SEE_CAMPAIGNS)
async def list_experiments(campaign_id: UUID, client: Client) -> ExperimentListResponse:
    """Each email's version B and, once both versions reached the minimum, how each did.
    Sam never picks a winner."""
    return await _experiments(client, campaign_id)


class VariantBody(BaseModel):
    kind: Literal["subject", "opening"]
    text: str = Field(max_length=4000)


@router.post("/campaigns/{campaign_id}/steps/{position}/variant", **CHANGE_CAMPAIGNS)
async def add_variant(
    campaign_id: UUID, position: int, body: VariantBody, client: Client
) -> ExperimentListResponse:
    """Add a version B of one email (another subject or opening). It is new copy, so
    the Message checkpoint must be approved again."""
    await client.campaigns.add_variant(
        client.tenant_id,
        campaign_id,
        position=position,
        kind=body.kind,
        text=body.text,
        by=client.actor.user_id,
    )
    return await _experiments(client, campaign_id)


@router.delete("/campaigns/{campaign_id}/steps/{position}/variant", **CHANGE_CAMPAIGNS)
async def remove_variant(
    campaign_id: UUID, position: int, client: Client
) -> ExperimentListResponse:
    await client.campaigns.remove_variant(
        client.tenant_id, campaign_id, position=position, by=client.actor.user_id
    )
    return await _experiments(client, campaign_id)


class ChooseBody(BaseModel):
    keep: Literal["A", "B"]


@router.post("/campaigns/{campaign_id}/steps/{position}/variant/choose", **APPROVE_CAMPAIGNS)
async def choose_variant(
    campaign_id: UUID, position: int, body: ChooseBody, client: Client
) -> ExperimentListResponse:
    """The client keeps one version; the experiment on this email ends."""
    await client.campaigns.choose_variant(
        client.tenant_id, campaign_id, position=position, keep=body.keep, by=client.actor.user_id
    )
    return await _experiments(client, campaign_id)


# The agency overview: this organization's line


class AgencySummaryResponse(BaseModel):
    hired: bool
    live_campaigns: int
    sends_today: int
    needs_person: int
    paused_by_deliverability: int
    test_mode: bool

    @classmethod
    def of(cls, summary: AgencySummary) -> AgencySummaryResponse:
        return cls(
            hired=summary.hired,
            live_campaigns=summary.live_campaigns,
            sends_today=summary.sends_today,
            needs_person=summary.needs_person,
            paused_by_deliverability=summary.paused_by_deliverability,
            test_mode=summary.test_mode,
        )


@router.get("/agency-summary", **SEE_CAMPAIGNS)
async def agency_summary(client: Viewer) -> AgencySummaryResponse:
    """Counts only, for this one organization. The BFF asks each organization the person
    is signed in to with that organization's own token."""
    return AgencySummaryResponse.of(await client.agency.summary(client.tenant_id))
