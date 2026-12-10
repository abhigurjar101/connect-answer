"""Sam's campaign routes: `/tenants/{id}/sales-agent/campaigns/...`.

Making and changing campaigns and the intake desk need `sales_agent.campaigns` (write);
approving a checkpoint needs `sales_agent.campaigns.approve`; launching and resuming also
need an owner or administrator. The default campaign (the organization's own id) is shown
read only; the existing Settings, Email and Send routes keep changing and running it.
"""

from __future__ import annotations

import base64
import binascii
from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from connect.modules.outreach.api.dependencies import ClientSales, get_paid_sales
from connect.modules.outreach.api.permissions import (
    APPROVE_CAMPAIGNS,
    CHANGE_CAMPAIGNS,
    SEE_CAMPAIGNS,
)
from connect.modules.outreach.application.campaign_intake import Material
from connect.modules.outreach.application.campaigns import CampaignView, StepInput, StepView
from connect.modules.outreach.application.ports import CampaignCounts
from connect.modules.outreach.domain.campaign import (
    DEFAULT_SEND_DAYS,
    Campaign,
    CheckpointState,
    Enrolment,
    Policy,
    clean_policy,
)
from connect.modules.outreach.domain.eligibility import RULE_NAMES
from connect.modules.outreach.domain.plan import PlannedCampaign, Proposal
from connect.modules.outreach.domain.simulation import Simulation
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/sales-agent/campaigns", tags=["sales-agent"])

Client = Annotated[ClientSales, Depends(get_paid_sales)]


class PolicyModel(BaseModel):
    new_per_day: int = 5
    total_per_day: int = 25
    send_days: list[int] = Field(default_factory=lambda: list(DEFAULT_SEND_DAYS), max_length=7)
    holidays: list[date] = Field(default_factory=list, max_length=60)
    start_on: date | None = None
    end_on: date | None = None
    org_limit: int = 1
    minimum_certainty: str = Field(default="pattern", max_length=20)

    @classmethod
    def of(cls, policy: Policy) -> PolicyModel:
        return cls(
            new_per_day=policy.new_per_day,
            total_per_day=policy.total_per_day,
            send_days=list(policy.send_days),
            holidays=list(policy.holidays),
            start_on=policy.start_on,
            end_on=policy.end_on,
            org_limit=policy.org_limit,
            minimum_certainty=policy.minimum_certainty,
        )

    def to_domain(self) -> Policy:
        return clean_policy(
            new_per_day=self.new_per_day,
            total_per_day=self.total_per_day,
            send_days=self.send_days,
            holidays=self.holidays,
            start_on=self.start_on,
            end_on=self.end_on,
            org_limit=self.org_limit,
            minimum_certainty=self.minimum_certainty,
        )


class CampaignResponse(BaseModel):
    id: UUID
    name: str
    purpose: str
    audience_rule: str
    state: str
    version: int
    content_mode: str
    policy: PolicyModel
    closure_wait: int
    closure_unit: str
    second_approver_required: bool
    hold_reason: str
    ai_written: bool
    apply_to: str
    is_default: bool
    launched_at: datetime | None
    # How many people are in each state.
    counts: dict[str, int]
    # Follow-ups go as replies under the first email (t_0065).
    thread_follow_ups: bool = False
    # Sam's strategy behind an AI-assisted campaign, as JSON, or "".
    strategy: str = ""
    # The mailbox it sends from: an extra mailbox's id, or "" for the main one (t_0066).
    mailbox: str = ""

    @classmethod
    def of(cls, campaign: Campaign, counts: CampaignCounts) -> CampaignResponse:
        return cls(
            id=campaign.id,
            name=campaign.name,
            purpose=campaign.purpose,
            audience_rule=campaign.audience_rule,
            state=campaign.state,
            version=campaign.version,
            content_mode=campaign.content_mode,
            policy=PolicyModel.of(campaign.policy),
            closure_wait=campaign.closure_wait,
            closure_unit=campaign.closure_unit,
            second_approver_required=campaign.second_approver_required,
            hold_reason=campaign.hold_reason,
            ai_written=campaign.ai_written,
            apply_to=campaign.apply_to,
            is_default=campaign.is_default,
            launched_at=campaign.launched_at,
            counts=dict(counts.by_state),
            thread_follow_ups=campaign.thread_follow_ups,
            strategy=campaign.strategy,
            mailbox=campaign.mailbox,
        )


class CampaignListResponse(BaseModel):
    items: list[CampaignResponse]


class StepResponse(BaseModel):
    position: int
    delay: int
    unit: str
    template_key: UUID
    template_version: int
    name: str
    subject: str
    # Exactly as it is sent, signature included.
    body: str
    signature: str
    locked: bool
    valid_until: date | None
    source_document: str
    ai_written: bool
    # Placeholders such as [First Name] still in the copy, and the same email with them
    # turned into merge fields, to show side by side.
    placeholders: list[str]
    merged_subject: str
    merged_body: str
    expired: bool

    @classmethod
    def of(cls, view: StepView) -> StepResponse:
        template = view.template
        return cls(
            position=view.step.position,
            delay=view.step.delay,
            unit=view.step.unit,
            template_key=view.step.template_key,
            template_version=view.step.template_version,
            name=template.name if template else "",
            subject=template.subject if template else "",
            body=template.body if template else "",
            signature=template.signature if template else "",
            locked=template.locked if template else True,
            valid_until=template.valid_until if template else None,
            source_document=template.source_document if template else "",
            ai_written=template.ai_written if template else False,
            placeholders=list(view.placeholders),
            merged_subject=view.merged_subject,
            merged_body=view.merged_body,
            expired=view.expired,
        )


class CheckpointResponse(BaseModel):
    checkpoint: str
    approved: bool
    approved_by: UUID | None
    approved_at: datetime | None

    @classmethod
    def of(cls, state: CheckpointState) -> CheckpointResponse:
        return cls(
            checkpoint=state.checkpoint,
            approved=state.approved,
            approved_by=state.approved_by,
            approved_at=state.approved_at,
        )


class HeldReason(BaseModel):
    reason: str
    count: int


class DefaultStep(BaseModel):
    step: int
    days_after: int
    subject: str


class CampaignDetailResponse(BaseModel):
    campaign: CampaignResponse
    steps: list[StepResponse]
    checkpoints: list[CheckpointResponse]
    # What is still missing before launch. Empty: Launch is enabled.
    launch_gaps: list[str]
    warnings: list[str]
    held_reasons: list[HeldReason]
    # For the default campaign only: its emails as the Email tab keeps them.
    default_steps: list[DefaultStep] = Field(default_factory=list)

    @classmethod
    def of(cls, view: CampaignView) -> CampaignDetailResponse:
        return cls(
            campaign=CampaignResponse.of(view.campaign, view.counts),
            steps=[StepResponse.of(item) for item in view.steps],
            checkpoints=[CheckpointResponse.of(item) for item in view.checkpoints],
            launch_gaps=list(view.launch_gaps),
            warnings=list(view.warnings),
            held_reasons=[
                HeldReason(reason=reason, count=count) for reason, count in view.held_reasons
            ],
        )


class CampaignBody(BaseModel):
    name: str = Field(max_length=200)
    purpose: str = Field(default="sales", max_length=20)
    audience_rule: str = Field(default="", max_length=600)
    policy: PolicyModel | None = None
    content_mode: str = Field(default="exact", max_length=20)
    closure_wait: int = 5
    closure_unit: str = Field(default="business", max_length=10)
    second_approver_required: bool = False


class CampaignUpdateBody(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    purpose: str | None = Field(default=None, max_length=20)
    audience_rule: str | None = Field(default=None, max_length=600)
    policy: PolicyModel | None = None
    content_mode: str | None = Field(default=None, max_length=20)
    closure_wait: int | None = None
    closure_unit: str | None = Field(default=None, max_length=10)
    second_approver_required: bool | None = None
    # Follow-ups go as replies under the first email (t_0065).
    thread_follow_ups: bool | None = None


class StepBody(BaseModel):
    delay: int = 0
    unit: str = Field(default="business", max_length=10)
    # An existing version, or new text (which makes a new locked version).
    template_key: UUID | None = None
    template_version: int | None = None
    name: str = Field(default="", max_length=200)
    subject: str = Field(default="", max_length=1000)
    body: str = Field(default="", max_length=20000)
    valid_until: date | None = None
    locked: bool = True

    def to_input(self) -> StepInput:
        return StepInput(
            delay=self.delay,
            unit=self.unit,
            template_key=self.template_key,
            template_version=self.template_version,
            subject=self.subject,
            body=self.body,
            name=self.name,
            valid_until=self.valid_until,
            locked=self.locked,
        )


class StepsBody(BaseModel):
    steps: list[StepBody] = Field(max_length=10)


class ApproveBody(BaseModel):
    checkpoint: str = Field(max_length=20)


class MergeFieldsBody(BaseModel):
    position: int


class ValidUntilBody(BaseModel):
    position: int
    valid_until: date | None = None


class ReplyWhatIf(BaseModel):
    enrolment_id: UUID
    after_step: int


class SimulateBody(BaseModel):
    days: int = Field(default=30, ge=1, le=60)
    replies: list[ReplyWhatIf] = Field(default_factory=list, max_length=50)


class DayResponse(BaseModel):
    day: date
    sending_day: bool
    first: int
    follow_up: int
    total: int


class SendDay(BaseModel):
    step: int
    day: date


class TimelineResponse(BaseModel):
    enrolment_id: UUID
    email: str
    name: str
    sends: list[SendDay]
    outcome: str
    finished_on: date | None


class SimulationResponse(BaseModel):
    days: list[DayResponse]
    timelines: list[TimelineResponse]
    peak: int
    peak_day: date | None
    total: int
    not_started: int
    notes: list[str]

    @classmethod
    def of(cls, result: Simulation, people: dict[UUID, Enrolment]) -> SimulationResponse:
        return cls(
            days=[
                DayResponse(
                    day=item.day,
                    sending_day=item.sending_day,
                    first=item.first,
                    follow_up=item.follow_up,
                    total=item.total,
                )
                for item in result.days
            ],
            timelines=[
                TimelineResponse(
                    enrolment_id=item.key,
                    email=people[item.key].email if item.key in people else "",
                    name=people[item.key].name if item.key in people else "",
                    sends=[SendDay(step=step, day=day) for step, day in item.sends],
                    outcome=item.outcome,
                    finished_on=item.finished_on,
                )
                for item in result.timelines
            ],
            peak=result.peak,
            peak_day=result.peak_day,
            total=result.total,
            not_started=result.not_started,
            notes=list(result.notes),
        )


class VersionBody(BaseModel):
    # "new_only": people already started keep their version. "remaining_steps": they move
    # to the new one for the steps they have not had.
    apply_to: str = Field(max_length=20)
    steps: list[StepBody] | None = Field(default=None, max_length=10)
    policy: PolicyModel | None = None
    name: str | None = Field(default=None, max_length=200)
    audience_rule: str | None = Field(default=None, max_length=600)
    closure_wait: int | None = None
    closure_unit: str | None = Field(default=None, max_length=10)


class EnrolmentResponse(BaseModel):
    id: UUID
    lead_id: UUID
    email: str
    name: str
    company: str
    state: str
    reason: str
    # The eligibility rule that held this person, and its name, or empty.
    rule: str
    rule_name: str
    current_step: int
    next_due: date | None
    last_sent_at: datetime | None
    campaign_version: int

    @classmethod
    def of(cls, item: Enrolment) -> EnrolmentResponse:
        return cls(
            id=item.id,
            lead_id=item.lead_id,
            email=item.email,
            name=item.name,
            company=item.company,
            state=item.state,
            reason=item.reason,
            rule=item.rule,
            rule_name=RULE_NAMES.get(item.rule, ""),
            current_step=item.current_step,
            next_due=item.next_due,
            last_sent_at=item.last_sent_at,
            campaign_version=item.campaign_version,
        )


class EnrolmentListResponse(BaseModel):
    items: list[EnrolmentResponse]


class TodayResponse(BaseModel):
    campaign: CampaignResponse
    sent_today: int
    first_today: int
    next_days: SimulationResponse
    replied: list[EnrolmentResponse]
    held: list[EnrolmentResponse]


# The intake desk


class MaterialBody(BaseModel):
    """A file the browser read, as base64. At most 5 MB before encoding."""

    filename: str = Field(max_length=255)
    content: str = Field(max_length=7_000_000)

    def to_material(self) -> Material:
        try:
            return Material(
                filename=self.filename, data=base64.b64decode(self.content, validate=True)
            )
        except (binascii.Error, ValueError) as exc:
            raise ValidationError("a file did not arrive whole. Try again") from exc


class IntakeBody(BaseModel):
    files: list[MaterialBody] = Field(default_factory=list, max_length=10)
    # Pasted text: a list, an email, or instructions.
    text: str = Field(default="", max_length=200_000)
    # What the person wants to do, in their words.
    goal: str = Field(default="", max_length=2000)
    # Answers to Sam's questions, by question key.
    answers: dict[str, str] = Field(default_factory=dict, max_length=40)
    # The column to group contacts by, when not the one Sam chose.
    group_column: str = Field(default="", max_length=120)
    # False: only propose. True: save the plan as draft campaigns.
    save: bool = False

    def materials(self) -> list[Material]:
        found = [item.to_material() for item in self.files]
        if self.text.strip():
            found.append(Material(filename="Pasted text", data=self.text.encode("utf-8")))
        return found


class QuestionResponse(BaseModel):
    key: str
    text: str
    suggestion: str


class PlannedEmailResponse(BaseModel):
    order: int
    subject: str
    body: str
    signature: str
    merged_subject: str
    merged_body: str
    placeholders: list[str]
    unknown_placeholders: list[str]
    dates: list[date]
    valid_until: date | None
    source_document: str


class PlannedContactResponse(BaseModel):
    row: int
    email: str
    name: str
    company: str
    title: str
    eligible: bool
    rule: str
    reason: str


class PlannedCampaignResponse(BaseModel):
    name: str
    purpose: str
    group: str
    audience_rule: str
    contacts: int
    eligible: int
    held: int
    held_reasons: list[HeldReason]
    backups: int
    emails: list[PlannedEmailResponse]
    needs_draft: bool
    hold_reason: str
    warnings: list[str]
    delay: int
    delay_unit: str
    sample: list[PlannedContactResponse]
    # From Sam's strategy: what this audience gets (the Brain's words) and how many
    # emails Sam will draft. Empty and 0 for a plan the client wrote.
    value: str = ""
    steps: int = 0

    @classmethod
    def of(cls, item: PlannedCampaign) -> PlannedCampaignResponse:
        reasons: dict[str, int] = {}
        for contact in item.contacts:
            if not contact.verdict.eligible:
                reasons[contact.verdict.reason] = reasons.get(contact.verdict.reason, 0) + 1
        return cls(
            name=item.name,
            purpose=item.purpose,
            group=item.group,
            audience_rule=item.audience_rule,
            contacts=len(item.contacts),
            eligible=item.eligible,
            held=item.held,
            held_reasons=[
                HeldReason(reason=reason, count=count)
                for reason, count in sorted(reasons.items(), key=lambda pair: -pair[1])
            ],
            backups=len(item.backups),
            emails=[
                PlannedEmailResponse(
                    order=email.order,
                    subject=email.subject,
                    body=email.body,
                    signature=email.signature,
                    merged_subject=email.merged_subject,
                    merged_body=email.merged_body,
                    placeholders=list(email.placeholders),
                    unknown_placeholders=list(email.unknown_placeholders),
                    dates=list(email.dates),
                    valid_until=email.valid_until,
                    source_document=email.source_document,
                )
                for email in item.emails
            ],
            needs_draft=item.needs_draft,
            hold_reason=item.hold_reason,
            warnings=list(item.warnings),
            delay=item.delay,
            delay_unit=item.delay_unit,
            value=item.value,
            steps=item.steps,
            sample=[
                PlannedContactResponse(
                    row=contact.person.row,
                    email=contact.person.email,
                    name=f"{contact.person.first_name} {contact.person.last_name}".strip(),
                    company=contact.person.company,
                    title=contact.person.title,
                    eligible=contact.verdict.eligible,
                    rule=contact.verdict.rule,
                    reason=contact.verdict.reason,
                )
                for contact in item.contacts[:200]
            ],
        )


class FileKind(BaseModel):
    name: str
    kind: str


class IntakeResponse(BaseModel):
    summary: str
    questions: list[QuestionResponse]
    warnings: list[str]
    files: list[FileKind]
    campaigns: list[PlannedCampaignResponse]
    new_per_day: int
    total_per_day: int
    saved: bool
    campaign_ids: list[UUID] = Field(default_factory=list)
    leads_added: int = 0
    notes: list[str] = Field(default_factory=list)
    # Sam's strategy (Level 2) as JSON, when it proposed one. Send it back in the answers
    # as `strategy` to keep it; it is checked again like the first time.
    strategy: str = ""

    @classmethod
    def of(cls, proposal: Proposal, *, saved: bool = False) -> IntakeResponse:
        return cls(
            summary=proposal.summary,
            questions=[
                QuestionResponse(key=item.key, text=item.text, suggestion=item.suggestion)
                for item in proposal.questions
            ],
            warnings=list(proposal.warnings),
            files=[FileKind(name=name, kind=kind) for name, kind in proposal.files],
            campaigns=[PlannedCampaignResponse.of(item) for item in proposal.campaigns],
            new_per_day=proposal.new_per_day,
            total_per_day=proposal.total_per_day,
            saved=saved,
            strategy=proposal.strategy,
        )


# Routes


async def _detail(client: ClientSales, campaign_id: UUID) -> CampaignDetailResponse:
    if campaign_id == client.tenant_id:
        return await _default_detail(client)
    return CampaignDetailResponse.of(
        await client.campaigns.view(client.tenant_id, campaign_id, launcher=client.actor.user_id)
    )


async def _default_detail(client: ClientSales) -> CampaignDetailResponse:
    found = next(
        (item for item in await client.campaigns.list(client.tenant_id) if item[0].is_default),
        None,
    )
    if found is None:
        raise ValidationError("set Sam up first")
    campaign, counts = found
    steps = await client.campaigns.default_steps(client.tenant_id)
    return CampaignDetailResponse(
        campaign=CampaignResponse.of(campaign, counts),
        steps=[],
        checkpoints=[],
        launch_gaps=["The default campaign starts and pauses on the Send tab."],
        warnings=[],
        held_reasons=[],
        default_steps=[
            DefaultStep(step=step, days_after=gap, subject=subject) for step, gap, subject in steps
        ],
    )


@router.get("", **SEE_CAMPAIGNS)
async def list_sales_campaigns(client: Client) -> CampaignListResponse:
    """The default campaign (today's settings and follow-ups) first, then the others."""
    return CampaignListResponse(
        items=[
            CampaignResponse.of(campaign, counts)
            for campaign, counts in await client.campaigns.list(client.tenant_id)
        ]
    )


@router.post("", status_code=201, **CHANGE_CAMPAIGNS)
async def create_sales_campaign(body: CampaignBody, client: Client) -> CampaignDetailResponse:
    campaign = await client.campaigns.create(
        client.tenant_id,
        name=body.name,
        purpose=body.purpose,
        by=client.actor.user_id,
        audience_rule=body.audience_rule,
        policy=body.policy.to_domain() if body.policy else None,
        content_mode=body.content_mode,
        closure_wait=body.closure_wait,
        closure_unit=body.closure_unit,
        second_approver_required=body.second_approver_required,
    )
    return await _detail(client, campaign.id)


@router.post("/intake", **CHANGE_CAMPAIGNS)
async def campaign_intake(body: IntakeBody, client: Client) -> IntakeResponse:
    """Read files and pasted text into a Campaign Plan. With `save` false nothing is
    kept; with `save` true the plan becomes draft campaigns, held until approved."""
    materials = body.materials()
    if not materials and not body.goal.strip():
        raise ValidationError("add a file, paste a list, or say what you want to do")
    if not body.save:
        proposal = await client.intake.propose(
            client.tenant_id,
            materials,
            goal=body.goal,
            answers=body.answers,
            group_column=body.group_column,
        )
        return IntakeResponse.of(proposal)
    applied = await client.intake.apply(
        client.tenant_id,
        materials,
        by=client.actor.user_id,
        administrator=client.actor.administrator,
        goal=body.goal,
        answers=body.answers,
        group_column=body.group_column,
    )
    response = IntakeResponse.of(applied.proposal, saved=True)
    response.campaign_ids = list(applied.campaign_ids)
    response.leads_added = applied.leads_added
    response.notes = list(applied.notes)
    return response


@router.get("/{campaign_id}", **SEE_CAMPAIGNS)
async def get_sales_campaign(campaign_id: UUID, client: Client) -> CampaignDetailResponse:
    return await _detail(client, campaign_id)


@router.put("/{campaign_id}", **CHANGE_CAMPAIGNS)
async def update_sales_campaign(
    campaign_id: UUID, body: CampaignUpdateBody, client: Client
) -> CampaignDetailResponse:
    """Change a campaign that has not started. Reopens only the checkpoints it touches."""
    await client.campaigns.update(
        client.tenant_id,
        campaign_id,
        by=client.actor.user_id,
        name=body.name,
        purpose=body.purpose,
        audience_rule=body.audience_rule,
        policy=body.policy.to_domain() if body.policy else None,
        content_mode=body.content_mode,
        closure_wait=body.closure_wait,
        closure_unit=body.closure_unit,
        second_approver_required=body.second_approver_required,
        thread_follow_ups=body.thread_follow_ups,
    )
    return await _detail(client, campaign_id)


@router.put("/{campaign_id}/steps", **CHANGE_CAMPAIGNS)
async def set_sales_campaign_steps(
    campaign_id: UUID, body: StepsBody, client: Client
) -> CampaignDetailResponse:
    await client.campaigns.set_steps(
        client.tenant_id,
        campaign_id,
        [item.to_input() for item in body.steps],
        by=client.actor.user_id,
    )
    return await _detail(client, campaign_id)


@router.post("/{campaign_id}/merge-fields", **CHANGE_CAMPAIGNS)
async def use_sales_campaign_merge_fields(
    campaign_id: UUID, body: MergeFieldsBody, client: Client
) -> CampaignDetailResponse:
    """Turn placeholders such as [First Name] in one email into merge fields, as the
    person approved after seeing both versions."""
    await client.campaigns.use_merge_fields(
        client.tenant_id, campaign_id, position=body.position, by=client.actor.user_id
    )
    return await _detail(client, campaign_id)


@router.post("/{campaign_id}/valid-until", **CHANGE_CAMPAIGNS)
async def set_sales_campaign_valid_until(
    campaign_id: UUID, body: ValidUntilBody, client: Client
) -> CampaignDetailResponse:
    await client.campaigns.set_valid_until(
        client.tenant_id,
        campaign_id,
        position=body.position,
        valid_until=body.valid_until,
        by=client.actor.user_id,
    )
    return await _detail(client, campaign_id)


@router.post("/{campaign_id}/approve", **APPROVE_CAMPAIGNS)
async def approve_sales_campaign(
    campaign_id: UUID, body: ApproveBody, client: Client
) -> CampaignDetailResponse:
    await client.campaigns.approve(
        client.tenant_id, campaign_id, body.checkpoint, by=client.actor.user_id
    )
    return await _detail(client, campaign_id)


@router.post("/{campaign_id}/simulate", **SEE_CAMPAIGNS)
async def simulate_sales_campaign(
    campaign_id: UUID, body: SimulateBody, client: Client
) -> SimulationResponse:
    """A dated dry run with the real sending rules. Nothing is saved or sent."""
    result, people = await client.campaigns.simulate(
        client.tenant_id,
        campaign_id,
        days=body.days,
        replies_after={item.enrolment_id: item.after_step for item in body.replies},
    )
    return SimulationResponse.of(result, people)


@router.post("/{campaign_id}/launch", **CHANGE_CAMPAIGNS)
async def launch_sales_campaign(campaign_id: UUID, client: Client) -> CampaignDetailResponse:
    await client.campaigns.launch(
        client.tenant_id,
        campaign_id,
        by=client.actor.user_id,
        administrator=client.actor.administrator,
    )
    return await _detail(client, campaign_id)


@router.post("/{campaign_id}/pause", **CHANGE_CAMPAIGNS)
async def pause_sales_campaign(campaign_id: UUID, client: Client) -> CampaignDetailResponse:
    await client.campaigns.pause(client.tenant_id, campaign_id, by=client.actor.user_id)
    return await _detail(client, campaign_id)


@router.post("/{campaign_id}/resume", **CHANGE_CAMPAIGNS)
async def resume_sales_campaign(campaign_id: UUID, client: Client) -> CampaignDetailResponse:
    await client.campaigns.resume(
        client.tenant_id,
        campaign_id,
        by=client.actor.user_id,
        administrator=client.actor.administrator,
    )
    return await _detail(client, campaign_id)


@router.post("/{campaign_id}/versions", **CHANGE_CAMPAIGNS)
async def version_sales_campaign(
    campaign_id: UUID, body: VersionBody, client: Client
) -> CampaignDetailResponse:
    """Change a running campaign as a new version. It pauses until the changed
    checkpoints are approved and it is resumed. Nobody gets a step twice."""
    await client.campaigns.new_version(
        client.tenant_id,
        campaign_id,
        by=client.actor.user_id,
        apply_to=body.apply_to,
        steps=[item.to_input() for item in body.steps] if body.steps is not None else None,
        policy=body.policy.to_domain() if body.policy else None,
        name=body.name,
        audience_rule=body.audience_rule,
        closure_wait=body.closure_wait,
        closure_unit=body.closure_unit,
    )
    return await _detail(client, campaign_id)


@router.get("/{campaign_id}/enrolments", **SEE_CAMPAIGNS)
async def list_sales_campaign_enrolments(
    campaign_id: UUID,
    client: Client,
    state: Annotated[str | None, Query(max_length=30)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> EnrolmentListResponse:
    """Everyone in the campaign, with the rule that held each held person."""
    items = await client.campaigns.enrolments(
        client.tenant_id, campaign_id, state=state, limit=limit, offset=offset
    )
    return EnrolmentListResponse(items=[EnrolmentResponse.of(item) for item in items])


@router.get("/{campaign_id}/today", **SEE_CAMPAIGNS)
async def sales_campaign_today(campaign_id: UUID, client: Client) -> TodayResponse:
    """The campaign page after launch: today, the next 7 days, replies, held people."""
    found = await client.campaigns.today(client.tenant_id, campaign_id)
    return TodayResponse(
        campaign=CampaignResponse.of(found.campaign, found.counts),
        sent_today=found.sent_today,
        first_today=found.first_today,
        next_days=SimulationResponse.of(found.next_days, {}),
        replied=[EnrolmentResponse.of(item) for item in found.replied],
        held=[EnrolmentResponse.of(item) for item in found.held],
    )
