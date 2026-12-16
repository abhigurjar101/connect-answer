"""Sam's routes for a tenant's own people: `/tenants/{id}/sales-agent/...`."""

from __future__ import annotations

import base64
import binascii
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.outreach.api.dependencies import (
    ClientSales,
    get_client_sales,
    get_paid_sales,
)
from connect.modules.outreach.api.permissions import (
    CHANGE_EMAILS,
    CHANGE_LEADS,
    CHANGE_SETTINGS,
    SEE_EMAILS,
    SEE_LEADS,
    SEE_SETTINGS,
)
from connect.modules.outreach.application.desk import ImportResult, Overview
from connect.modules.outreach.domain.agent import (
    DEFAULT_HOT,
    DEFAULT_SEND_DAYS,
    MAX_TOUCHES,
    TIME_ZONES,
    Settings,
    clean_settings,
)
from connect.modules.outreach.domain.checklist import Checklist
from connect.modules.outreach.domain.intake import FIELDS, is_shared
from connect.modules.outreach.domain.lead import MAX_IMPORT_CHARS, Lead, LeadDetails, clean_lead
from connect.modules.outreach.domain.template import (
    MAX_CHARS,
    MAX_SUBJECT,
    MAX_WORDS,
    MERGE_FIELDS,
    EmailTemplate,
    Preview,
    clean_template,
)
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/sales-agent", tags=["sales-agent"])

# `Viewer` may look at Sam. `Client` is paying for Sam and may use it.
Viewer = Annotated[ClientSales, Depends(get_client_sales)]
Client = Annotated[ClientSales, Depends(get_paid_sales)]


class SettingsModel(BaseModel):
    agent_name: str = Field(max_length=200)
    business_name: str = Field(default="", max_length=400)
    from_name: str = Field(default="", max_length=400)
    reply_to: str = Field(default="", max_length=320)
    mailing_address: str = Field(default="", max_length=1000)
    time_zone: str = Field(max_length=64)
    mode: str = Field(max_length=20)
    test_mode: bool
    test_address: str = Field(default="", max_length=320)
    follow_up_gap_days: int
    max_touches: int
    daily_cap: int
    window_start: str = Field(max_length=5)
    window_end: str = Field(max_length=5)
    # Read only. Start and Pause change it, not this form.
    running: bool = False
    track_opens: bool = True
    summary: str = Field(default="off", max_length=10)
    signature: str = Field(default="", max_length=2000)
    booking_url: str = Field(default="", max_length=600)
    append_booking: bool = True
    hot_on: list[str] = Field(default_factory=lambda: list(DEFAULT_HOT), max_length=10)
    notify_emails: list[str] = Field(default_factory=list, max_length=10)
    report_emails: list[str] = Field(default_factory=list, max_length=10)
    weekly_report: bool = True
    # Weekdays Sam may send by itself, Monday 0. At least one.
    send_days: list[int] = Field(default_factory=lambda: list(DEFAULT_SEND_DAYS), max_length=7)

    @classmethod
    def of(cls, settings: Settings) -> SettingsModel:
        return cls(
            agent_name=settings.agent_name,
            business_name=settings.business_name,
            from_name=settings.from_name,
            reply_to=settings.reply_to,
            mailing_address=settings.mailing_address,
            time_zone=settings.time_zone,
            mode=settings.mode,
            test_mode=settings.test_mode,
            test_address=settings.test_address,
            follow_up_gap_days=settings.follow_up_gap_days,
            max_touches=settings.max_touches,
            daily_cap=settings.daily_cap,
            window_start=settings.window_start,
            window_end=settings.window_end,
            running=settings.running,
            track_opens=settings.track_opens,
            summary=settings.summary,
            signature=settings.signature,
            booking_url=settings.booking_url,
            append_booking=settings.append_booking,
            hot_on=list(settings.hot_on),
            notify_emails=list(settings.notify_emails),
            report_emails=list(settings.report_emails),
            weekly_report=settings.weekly_report,
            send_days=list(settings.send_days),
        )

    def to_domain(self) -> Settings:
        return clean_settings(
            agent_name=self.agent_name,
            business_name=self.business_name,
            from_name=self.from_name,
            reply_to=self.reply_to,
            mailing_address=self.mailing_address,
            time_zone=self.time_zone,
            mode=self.mode,
            test_mode=self.test_mode,
            test_address=self.test_address,
            follow_up_gap_days=self.follow_up_gap_days,
            max_touches=self.max_touches,
            daily_cap=self.daily_cap,
            window_start=self.window_start,
            window_end=self.window_end,
            track_opens=self.track_opens,
            summary=self.summary,
            signature=self.signature,
            booking_url=self.booking_url,
            append_booking=self.append_booking,
            hot_on=self.hot_on,
            notify_emails=self.notify_emails,
            report_emails=self.report_emails,
            weekly_report=self.weekly_report,
            send_days=self.send_days,
        )


class ChecklistItemResponse(BaseModel):
    key: str
    title: str
    detail: str
    state: str


class ChecklistResponse(BaseModel):
    items: list[ChecklistItemResponse]
    done: int
    total: int
    ready: bool

    @classmethod
    def of(cls, checklist: Checklist) -> ChecklistResponse:
        return cls(
            items=[
                ChecklistItemResponse(
                    key=item.key, title=item.title, detail=item.detail, state=item.state
                )
                for item in checklist.items
            ],
            done=checklist.done,
            total=len(checklist.items),
            ready=checklist.ready,
        )


class OverviewResponse(BaseModel):
    """Sam for this organization. `hired` is false until someone hires it."""

    hired: bool
    hired_at: datetime | None
    # Whether the organization is paying for Sam. Sam cannot be used until it is.
    paid: bool
    can_manage: bool
    settings: SettingsModel | None
    checklist: ChecklistResponse | None
    active_leads: int
    stopped_leads: int
    template_saved: bool
    time_zones: list[str]

    @classmethod
    def of(cls, overview: Overview, *, can_manage: bool, paid: bool) -> OverviewResponse:
        agent = overview.agent
        return cls(
            hired=agent is not None,
            hired_at=agent.hired_at if agent else None,
            paid=paid,
            can_manage=can_manage,
            settings=SettingsModel.of(agent.settings) if agent else None,
            checklist=ChecklistResponse.of(overview.checklist) if overview.checklist else None,
            active_leads=overview.active_leads,
            stopped_leads=overview.stopped_leads,
            template_saved=overview.template_saved,
            time_zones=list(TIME_ZONES),
        )


class HireBody(BaseModel):
    business_name: str = Field(default="", max_length=400)


class LeadBody(BaseModel):
    email: str = Field(max_length=320)
    first_name: str = Field(default="", max_length=200)
    last_name: str = Field(default="", max_length=200)
    company: str = Field(default="", max_length=400)
    title: str = Field(default="", max_length=300)
    phone: str = Field(default="", max_length=100)
    website: str = Field(default="", max_length=400)
    city: str = Field(default="", max_length=200)
    industry: str = Field(default="", max_length=200)
    notes: str = Field(default="", max_length=2000)
    custom_fields: dict[str, str] = Field(default_factory=dict)
    # The email this lead gets first. None uses its group's email or the default.
    template_id: UUID | None = None

    def details(self, *, allow_blank_email: bool = False) -> LeadDetails:
        return clean_lead(
            email=self.email,
            first_name=self.first_name,
            last_name=self.last_name,
            company=self.company,
            title=self.title,
            phone=self.phone,
            website=self.website,
            city=self.city,
            industry=self.industry,
            notes=self.notes,
            custom_fields=self.custom_fields,
            allow_blank_email=allow_blank_email,
        )


class LeadResponse(BaseModel):
    id: UUID
    email: str
    first_name: str
    last_name: str
    company: str
    status: str
    source: str
    created_at: datetime
    title: str = ""
    phone: str = ""
    website: str = ""
    city: str = ""
    industry: str = ""
    notes: str = ""
    # Details Sam filled in by guessing, for the person to check.
    guessed: list[str] = Field(default_factory=list)
    template_id: UUID | None = None
    group_ids: list[UUID] = Field(default_factory=list)
    # A team inbox such as info@, not a person.
    shared_inbox: bool = False
    # Why Sam stopped trying to email this lead, such as "Stopped after 3 failed tries:
    # ...", or empty.
    send_problem: str = ""
    # The organization Sam linked this person to, and its name (t_0064).
    org_id: UUID | None = None
    org_name: str = ""
    # Why this person may have moved to another organization, or empty.
    moved: str = ""
    custom_fields: dict[str, str] = Field(default_factory=dict)
    phone_e164: str = ""

    @classmethod
    def of(cls, lead: Lead) -> LeadResponse:
        return cls(
            id=lead.id,
            email=lead.email,
            first_name=lead.first_name,
            last_name=lead.last_name,
            company=lead.company,
            status=lead.status,
            source=lead.source,
            created_at=lead.created_at,
            title=lead.title,
            phone=lead.phone,
            website=lead.website,
            city=lead.city,
            industry=lead.industry,
            notes=lead.notes,
            guessed=list(lead.guessed),
            template_id=lead.template_id,
            shared_inbox=is_shared(lead.email),
            org_id=lead.org_id,
            moved=lead.moved,
            custom_fields=dict(lead.custom_fields),
            phone_e164=lead.phone_e164,
        )


class LeadPageResponse(BaseModel):
    items: list[LeadResponse]
    total: int


class ImportBody(BaseModel):
    """The text of a CSV file. The browser reads the file and sends its contents."""

    csv: str = Field(min_length=1, max_length=MAX_IMPORT_CHARS)


class InvalidRowResponse(BaseModel):
    line: int
    reason: str


class ImportResponse(BaseModel):
    added: int
    duplicates: int
    suppressed: int
    repeated: int
    invalid_total: int
    invalid: list[InvalidRowResponse]
    guessed: dict[str, int] = Field(default_factory=dict)
    incomplete: int = 0
    shared_inboxes: int = 0
    group_id: UUID | None = None
    group_name: str = ""

    @classmethod
    def of(cls, result: ImportResult) -> ImportResponse:
        return cls(
            added=result.added,
            duplicates=result.duplicates,
            suppressed=result.suppressed,
            repeated=result.repeated,
            invalid_total=result.invalid_total,
            invalid=[
                InvalidRowResponse(line=row.line, reason=row.reason) for row in result.invalid
            ],
            guessed=result.guessed,
            incomplete=result.incomplete,
            shared_inboxes=result.shared_inboxes,
            group_id=result.group.id if result.group else None,
            group_name=result.group.name if result.group else "",
        )


class FileBody(BaseModel):
    """A file the browser read, as base64. At most 5 MB before encoding."""

    filename: str = Field(max_length=255)
    content: str = Field(max_length=7_000_000)

    def data(self) -> bytes:
        try:
            return base64.b64decode(self.content, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValidationError("the file did not arrive whole. Try again") from exc


class FileImportBody(FileBody):
    # What each column holds, in order. None lets Sam match the columns.
    mapping: list[str] | None = Field(default=None, max_length=60)
    # Fill a missing first name or company from the address when it is clear.
    fill_gaps: bool = True
    group_id: UUID | None = None
    new_group: str = Field(default="", max_length=200)


class FilePreviewResponse(BaseModel):
    kind: str
    headers: list[str]
    sample: list[list[str]]
    rows: int
    mapping: list[str]
    made_up_headers: bool
    fields: list[str]


class DoNotContactBody(BaseModel):
    stop: bool


class TemplateBody(BaseModel):
    subject: str = Field(max_length=1000)
    body: str = Field(max_length=20000)


class TemplateResponse(BaseModel):
    """The saved email, or empty strings with `saved` false when there is none yet."""

    saved: bool
    subject: str
    body: str
    merge_fields: list[str]
    max_words: int
    max_chars: int
    max_subject: int

    @classmethod
    def of(cls, template: EmailTemplate | None) -> TemplateResponse:
        return cls(
            saved=template is not None,
            subject=template.subject if template else "",
            body=template.body if template else "",
            merge_fields=list(MERGE_FIELDS),
            max_words=MAX_WORDS,
            max_chars=MAX_CHARS,
            max_subject=MAX_SUBJECT,
        )


class PreviewResponse(BaseModel):
    subject: str
    body: str
    missing: list[str]

    @classmethod
    def of(cls, preview: Preview) -> PreviewResponse:
        return cls(subject=preview.subject, body=preview.body, missing=list(preview.missing))


async def _overview(client: ClientSales) -> OverviewResponse:
    return OverviewResponse.of(
        await client.desk.overview(client.tenant_id),
        can_manage=client.actor.administrator,
        paid=client.paid,
    )


@router.get("", **SEE_SETTINGS)
async def sales_agent_overview(client: Viewer) -> OverviewResponse:
    return await _overview(client)


@router.post("/hire", **CHANGE_SETTINGS)
async def hire_sales_agent(body: HireBody, client: Client) -> OverviewResponse:
    """Set Sam up for this organization once it is paid for. It starts in manual mode
    with test mode on, and sends nothing."""
    await client.desk.hire(client.actor, client.tenant_id, business_name=body.business_name)
    return await _overview(client)


@router.put("/settings", **CHANGE_SETTINGS)
async def save_sales_agent_settings(body: SettingsModel, client: Client) -> OverviewResponse:
    await client.desk.update_settings(client.actor, client.tenant_id, body.to_domain())
    return await _overview(client)


class FollowUpBody(BaseModel):
    subject: str = Field(max_length=1000)
    body: str = Field(max_length=20000)


class FollowUpItem(BaseModel):
    touch: int
    subject: str
    body: str


class FollowUpsResponse(BaseModel):
    items: list[FollowUpItem]
    max_touches: int


async def _follow_ups(client: ClientSales) -> FollowUpsResponse:
    steps = await client.desk.follow_ups(client.tenant_id)
    return FollowUpsResponse(
        items=[
            FollowUpItem(touch=touch, subject=step.subject, body=step.body)
            for touch, step in sorted(steps.items())
        ],
        max_touches=MAX_TOUCHES,
    )


@router.get("/follow-ups", **SEE_EMAILS)
async def get_sales_follow_ups(client: Client) -> FollowUpsResponse:
    """The emails after the first. Each goes out the gap in days after the one before,
    to people who have not asked to stop."""
    return await _follow_ups(client)


@router.put("/follow-ups/{touch}", **CHANGE_EMAILS)
async def save_sales_follow_up(touch: int, body: FollowUpBody, client: Client) -> FollowUpsResponse:
    await client.desk.save_follow_up(
        client.tenant_id,
        touch,
        clean_template(subject=body.subject, body=body.body),
        by=client.actor.user_id,
    )
    return await _follow_ups(client)


@router.delete("/follow-ups/{touch}", **CHANGE_EMAILS)
async def delete_sales_follow_up(touch: int, client: Client) -> FollowUpsResponse:
    """Remove this step and the ones after it."""
    await client.desk.delete_follow_up(client.tenant_id, touch, by=client.actor.user_id)
    return await _follow_ups(client)


@router.get("/leads", **SEE_LEADS)
async def list_sales_leads(
    client: Client,
    q: Annotated[str, Query(max_length=100)] = "",
    status: Annotated[str | None, Query(max_length=20)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
    group_id: UUID | None = None,
    needs: bool = False,
) -> LeadPageResponse:
    page = await client.desk.leads(
        client.tenant_id,
        query=q,
        status=status or None,
        limit=limit,
        offset=offset,
        group_id=group_id,
        needs=needs,
    )
    ids = [item.id for item in page.items]
    groups = await client.desk.groups_of(client.tenant_id, ids)
    problems = await client.sender.stopped_reasons(client.tenant_id, ids)
    org_names = await client.orgs.names(
        client.tenant_id, [item.org_id for item in page.items if item.org_id is not None]
    )
    return LeadPageResponse(
        items=[
            LeadResponse.of(item).model_copy(
                update={
                    "group_ids": groups.get(item.id, []),
                    "send_problem": problems.get(item.id, ""),
                    "org_name": org_names.get(item.org_id, "") if item.org_id else "",
                }
            )
            for item in page.items
        ],
        total=page.total,
    )


@router.put("/leads/{lead_id}", **CHANGE_LEADS)
async def update_sales_lead(lead_id: UUID, body: LeadBody, client: Client) -> LeadResponse:
    """Change a lead's details or the email it gets. The address cannot change."""
    return LeadResponse.of(
        await client.desk.update_lead(
            client.tenant_id,
            lead_id,
            body.details(allow_blank_email=True),
            template_id=body.template_id,
        )
    )


@router.post("/leads/files/preview", **CHANGE_LEADS)
async def preview_lead_file(body: FileBody, client: Client) -> FilePreviewResponse:
    """What is in a file, and which column holds what, before anything is added."""
    found = await client.desk.preview_file(
        client.tenant_id, filename=body.filename, data=body.data()
    )
    return FilePreviewResponse(
        kind=found.kind,
        headers=list(found.headers),
        sample=[list(row) for row in found.sample],
        rows=found.rows,
        mapping=found.mapping,
        made_up_headers=found.made_up_headers,
        fields=list(FIELDS),
    )


@router.post("/leads/files/import", **CHANGE_LEADS)
async def import_lead_file(body: FileImportBody, client: Client) -> ImportResponse:
    """Add leads from a spreadsheet, CSV, contacts file, JSON, Word, PDF or text."""
    return ImportResponse.of(
        await client.desk.import_file(
            client.tenant_id,
            filename=body.filename,
            data=body.data(),
            mapping=body.mapping,
            fill_gaps=body.fill_gaps,
            group_id=body.group_id,
            new_group=body.new_group,
            by=client.actor.user_id,
        )
    )


@router.post("/leads", status_code=201, **CHANGE_LEADS)
async def add_sales_lead(body: LeadBody, client: Client) -> LeadResponse:
    details = body.details()
    return LeadResponse.of(await client.desk.add_lead(client.tenant_id, details))


@router.post("/leads/import", **CHANGE_LEADS)
async def import_sales_leads(body: ImportBody, client: Client) -> ImportResponse:
    """Add leads from CSV text. Leads already in the list, and addresses marked do not
    contact, are skipped and counted."""
    return ImportResponse.of(
        await client.desk.import_leads(client.tenant_id, body.csv, by=client.actor.user_id)
    )


@router.put("/leads/{lead_id}/do-not-contact", **CHANGE_LEADS)
async def set_sales_lead_do_not_contact(
    lead_id: UUID, body: DoNotContactBody, client: Client
) -> LeadResponse:
    return LeadResponse.of(
        await client.desk.set_do_not_contact(
            client.tenant_id, lead_id, stop=body.stop, by=client.actor.user_id
        )
    )


@router.get("/email", **SEE_EMAILS)
async def get_sales_email(client: Client) -> TemplateResponse:
    return TemplateResponse.of(await client.desk.template(client.tenant_id))


@router.put("/email", **CHANGE_EMAILS)
async def save_sales_email(body: TemplateBody, client: Client) -> TemplateResponse:
    template = clean_template(subject=body.subject, body=body.body)
    return TemplateResponse.of(
        await client.desk.save_template(client.actor, client.tenant_id, template)
    )


@router.get("/email/preview", **SEE_EMAILS)
async def preview_sales_email(
    client: Client, lead_id: UUID | None = None, template_id: UUID | None = None
) -> PreviewResponse:
    """The saved email with one lead's details filled in. `missing` lists merge fields
    that lead has no value for."""
    return PreviewResponse.of(
        await client.desk.preview(client.tenant_id, lead_id=lead_id, template_id=template_id)
    )
