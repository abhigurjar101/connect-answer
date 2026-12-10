"""Campaigns: making them, approving their three checkpoints, launching, pausing, and
editing a live one as a new version.

The checkpoints are Audience (who, and why some are held), Message (the exact emails) and
Schedule (caps, days and the simulation). Launch is a fourth click, enabled only when all
three are green, the legal launch gate passes and, when the organization asks for it, a
second person approved. An edit reopens only the checkpoint it touched.

The organization's existing settings and follow-ups are its default campaign. It is shown
here read only and keeps running on the unchanged send pass (Send tab).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from connect.modules.outreach.application.audit import SamAudit
from connect.modules.outreach.application.orgs import OrgDesk
from connect.modules.outreach.application.ports import (
    AgentStore,
    CampaignCounts,
    CampaignStore,
    FollowUpStore,
    LeadStore,
    MailboxDirectory,
    MailboxStore,
    ScaleStore,
    TemplateStore,
)
from connect.modules.outreach.domain.agent import SalesAgent, Settings, legal_gaps
from connect.modules.outreach.domain.campaign import (
    CHECKPOINTS,
    SENDING_STATES,
    ApplyTo,
    Approval,
    Campaign,
    CheckpointState,
    Enrolment,
    LaunchFacts,
    Policy,
    Step,
    TemplateVersion,
    changed_fields,
    checkpoint_states,
    clean_campaign_name,
    clean_content_mode,
    clean_purpose,
    clean_steps,
    clean_unit,
    default_campaign,
    default_steps,
    launch_gaps,
    threads_by_default,
    touched_checkpoints,
)
from connect.modules.outreach.domain.eligibility import (
    STICKY_RULES,
    Candidate,
    check,
    organization_key,
)
from connect.modules.outreach.domain.experiments import (
    ExperimentResult,
    Variant,
    clean_kind,
    judge,
    variant_copy,
)
from connect.modules.outreach.domain.lead import Lead
from connect.modules.outreach.domain.mailbox import mailbox_id_of, mailbox_key
from connect.modules.outreach.domain.materials import placeholders_in, with_merge_fields
from connect.modules.outreach.domain.pacing import Pace, next_send_day, spread
from connect.modules.outreach.domain.plan import AI_HOLD, RECRUITING_HOLD
from connect.modules.outreach.domain.sending import local_day
from connect.modules.outreach.domain.simulation import Simulation, simulate
from connect.modules.outreach.domain.template import clean_template
from connect.platform.audit import AuditLog
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

MAX_SIMULATION_DAYS = 60
MAX_TEMPLATE_NAME = 120
# States whose eligibility is looked at again when the audience is approved.
_RECHECKED = ("staged", "eligible", "held", "approved")


@dataclass(frozen=True, slots=True)
class StepView:
    step: Step
    template: TemplateVersion | None
    # Placeholders such as [First Name] still in the copy, and the merge-field version.
    placeholders: tuple[str, ...]
    merged_subject: str
    merged_body: str
    expired: bool


@dataclass(frozen=True, slots=True)
class CampaignView:
    campaign: Campaign
    steps: tuple[StepView, ...]
    checkpoints: tuple[CheckpointState, ...]
    # What is still missing before launch (empty: Launch is enabled).
    launch_gaps: tuple[str, ...]
    warnings: tuple[str, ...]
    counts: CampaignCounts
    # The held contacts' reasons, with how many each.
    held_reasons: tuple[tuple[str, int], ...]


# What the launch check asks about a mailbox's sending domain: (warnings, gaps).
DomainGate = Callable[[UUID, UUID | None], Awaitable[tuple[tuple[str, ...], tuple[str, ...]]]]


@dataclass(frozen=True, slots=True)
class StepInput:
    """One email of a campaign, as a person sets it: an existing template version, or new
    text (which makes a new, locked version)."""

    delay: int = 0
    unit: str = "business"
    template_key: UUID | None = None
    template_version: int | None = None
    subject: str = ""
    body: str = ""
    name: str = ""
    valid_until: date | None = None
    locked: bool = True


@dataclass(frozen=True, slots=True)
class Today:
    """The campaign page after launch."""

    campaign: Campaign
    sent_today: int
    first_today: int
    # The next seven days, from the simulation of the people in it now.
    next_days: Simulation
    replied: tuple[Enrolment, ...]
    held: tuple[Enrolment, ...]
    counts: CampaignCounts


class CampaignDesk:
    def __init__(
        self,
        *,
        agents: AgentStore,
        campaigns: CampaignStore,
        leads: LeadStore,
        templates: TemplateStore,
        follow_ups: FollowUpStore,
        mailboxes: MailboxStore,
        clock: Callable[[], datetime] | None = None,
        audit: AuditLog | None = None,
        orgs: OrgDesk | None = None,
        directory: MailboxDirectory | None = None,
        scale: ScaleStore | None = None,
        domain_gate: DomainGate | None = None,
    ) -> None:
        """`orgs` (living lists) counts the organization limit by Sam's organizations and
        holds people whose organization or domain is marked do not contact. `directory`
        lets a campaign send from an extra mailbox, `scale` adds the deliverability
        pause and experiments, and `domain_gate` the SPF, DKIM and DMARC launch check
        (t_0066)."""
        self._directory = directory
        self._scale = scale
        self._domain_gate = domain_gate
        self._agents = agents
        self._campaigns = campaigns
        self._leads = leads
        self._templates = templates
        self._follow_ups = follow_ups
        self._mailboxes = mailboxes
        self._clock = clock or utcnow
        self._audit = SamAudit(audit)
        self._orgs = orgs

    # Helpers

    def _now(self) -> datetime:
        return self._clock()

    async def _agent(self, tenant_id: UUID) -> SalesAgent:
        agent = await self._agents.get(tenant_id)
        if agent is None:
            raise ConflictError("set Sam up first")
        return agent

    def _today(self, settings: Settings) -> date:
        return self._now().astimezone(ZoneInfo(settings.time_zone)).date()

    async def _campaign(self, tenant_id: UUID, campaign_id: UUID) -> Campaign:
        if campaign_id == tenant_id:
            raise ConflictError(
                "The default campaign is your Settings and Email tabs. Change it there."
            )
        found = await self._campaigns.get(tenant_id, campaign_id)
        if found is None:
            raise NotFoundError("that campaign was not found")
        return found

    async def _default(self, tenant_id: UUID) -> Campaign | None:
        agent = await self._agents.get(tenant_id)
        if agent is None:
            return None
        return default_campaign(
            tenant_id,
            agent.settings,
            has_template=await self._templates.get(tenant_id) is not None,
            now=agent.hired_at,
        )

    async def _mailbox_problem(self, tenant_id: UUID, mailbox_id: UUID | None = None) -> str:
        if mailbox_id is None:
            stored = await self._mailboxes.get(tenant_id)
        else:
            stored = (
                None
                if self._directory is None
                else await self._directory.store(mailbox_id).get(tenant_id)
            )
            if stored is None or stored.state != "connected":
                return "Connect the mailbox this campaign sends from, or choose another."
        if stored is None or stored.state != "connected":
            return "Connect your mailbox first."
        return ""

    async def _paused_mailbox(self, tenant_id: UUID, mailbox_id: UUID | None) -> str:
        """Why Sam paused this mailbox's campaigns, or empty."""
        if self._scale is None:
            return ""
        health = (await self._scale.health(tenant_id)).get(mailbox_key(mailbox_id))
        return health.reason if health is not None and health.paused else ""

    # Looking

    async def list(self, tenant_id: UUID) -> list[tuple[Campaign, CampaignCounts]]:
        """The default campaign first, then the organization's campaigns, oldest first."""
        found: list[tuple[Campaign, CampaignCounts]] = []
        default = await self._default(tenant_id)
        if default is not None:
            waiting = await self._leads.count(tenant_id, query="", status="active")
            found.append((default, CampaignCounts(by_state={"in_sequence": waiting})))
        for campaign in await self._campaigns.list(tenant_id):
            found.append((campaign, await self._campaigns.counts(tenant_id, campaign.id)))
        return found

    async def default_steps(self, tenant_id: UUID) -> list[tuple[int, int, str]]:
        """The default campaign's emails: (step, calendar days after the previous, subject)."""
        agent = await self._agent(tenant_id)
        follow_ups = await self._follow_ups.all(tenant_id)
        first = await self._templates.get(tenant_id)
        steps = default_steps(agent.settings, sorted(follow_ups))
        subjects = {1: first.subject if first else ""} | {
            touch: item.subject for touch, item in follow_ups.items()
        }
        return [(step, gap, subjects.get(step, "")) for step, gap in steps]

    async def _step_views(
        self, tenant_id: UUID, campaign: Campaign, today: date
    ) -> tuple[StepView, ...]:
        views: list[StepView] = []
        for step in await self._campaigns.steps(tenant_id, campaign.id, campaign.version):
            template = await self._campaigns.template(
                tenant_id, step.template_key, step.template_version
            )
            text = f"{template.subject}\n{template.body}" if template else ""
            views.append(
                StepView(
                    step=step,
                    template=template,
                    placeholders=placeholders_in(text),
                    merged_subject=with_merge_fields(template.subject) if template else "",
                    merged_body=with_merge_fields(template.body) if template else "",
                    expired=template is not None
                    and template.valid_until is not None
                    and template.valid_until < today,
                )
            )
        return tuple(views)

    async def view(
        self, tenant_id: UUID, campaign_id: UUID, *, launcher: UUID | None = None
    ) -> CampaignView:
        agent = await self._agent(tenant_id)
        campaign = await self._campaign(tenant_id, campaign_id)
        today = self._today(agent.settings)
        steps = await self._step_views(tenant_id, campaign, today)
        approvals = await self._campaigns.approvals(tenant_id, campaign.id)
        counts = await self._campaigns.counts(tenant_id, campaign.id)
        warnings: list[str] = []
        extra: list[str] = []
        for item in steps:
            if item.expired and item.template is not None and item.template.valid_until:
                warnings.append(
                    f"Email {item.step.position} was valid until "
                    f"{item.template.valid_until.isoformat()}. People waiting for it are held "
                    "until you update it."
                )
            if item.placeholders:
                extra.append(
                    f"Email {item.step.position} still has blanks like {item.placeholders[0]}. "
                    "Approve turning them into merge fields, or edit them."
                )
        if agent.settings.test_mode:
            warnings.append(
                "Test mode is on, so this campaign sends nothing to contacts. Turn test mode "
                "off in Settings when you are ready."
            )
        mailbox_id = mailbox_id_of(campaign.mailbox)
        paused = await self._paused_mailbox(tenant_id, mailbox_id)
        if paused:
            warnings.append(
                f"Sam paused the campaigns on this mailbox: {paused} See Deliverability on "
                "the Mailboxes tab."
            )
        if self._domain_gate is not None:
            domain_warnings, domain_gaps = await self._domain_gate(tenant_id, mailbox_id)
            warnings.extend(domain_warnings)
            extra.extend(domain_gaps)
        gaps = launch_gaps(
            campaign,
            LaunchFacts(
                approvals=tuple(approvals),
                steps=tuple(item.step for item in steps),
                templates={
                    (item.step.template_key, item.step.template_version): item.template
                    for item in steps
                    if item.template is not None
                },
                legal_gaps=legal_gaps(agent.settings),
                ready_contacts=counts.of("eligible", "approved", "scheduled", "in_sequence"),
                mailbox_problem=await self._mailbox_problem(tenant_id, mailbox_id),
                today=today,
                launcher=launcher,
                extra=tuple(extra),
            ),
        )
        held = await self._campaigns.enrolments(
            tenant_id, campaign.id, states=("held", "stopped"), limit=100_000
        )
        reasons: dict[str, int] = {}
        for item in held:
            key = item.reason or "Held."
            reasons[key] = reasons.get(key, 0) + 1
        return CampaignView(
            campaign=campaign,
            steps=steps,
            checkpoints=checkpoint_states(approvals, version=campaign.version),
            launch_gaps=gaps,
            warnings=tuple(warnings),
            counts=counts,
            held_reasons=tuple(sorted(reasons.items(), key=lambda item: -item[1])),
        )

    async def enrolments(
        self, tenant_id: UUID, campaign_id: UUID, *, state: str | None, limit: int, offset: int
    ) -> list[Enrolment]:
        await self._campaign(tenant_id, campaign_id)
        return await self._campaigns.enrolments(
            tenant_id,
            campaign_id,
            states=None if not state else (state,),
            limit=min(max(limit, 1), 1000),
            offset=max(offset, 0),
        )

    # Making and changing

    async def create(
        self,
        tenant_id: UUID,
        *,
        name: str,
        purpose: str,
        by: UUID,
        audience_rule: str = "",
        policy: Policy | None = None,
        content_mode: str = "exact",
        closure_wait: int = 5,
        closure_unit: str = "business",
        second_approver_required: bool = False,
        hold_reason: str = "",
        ai_written: bool = False,
        strategy: str = "",
    ) -> Campaign:
        agent = await self._agent(tenant_id)
        now = self._now()
        campaign = Campaign(
            id=new_id(),
            tenant_id=tenant_id,
            name=clean_campaign_name(name),
            purpose=clean_purpose(purpose),
            audience_rule=" ".join(audience_rule.split())[:300],
            mailbox="",
            policy=policy
            or Policy(
                total_per_day=agent.settings.daily_cap,
                new_per_day=min(5, agent.settings.daily_cap),
                send_days=agent.settings.send_days,
            ),
            content_mode=clean_content_mode(content_mode),
            state="draft",
            version=1,
            second_approver_required=second_approver_required,
            closure_wait=max(0, min(closure_wait, 60)),
            closure_unit=clean_unit(closure_unit),
            created_at=now,
            updated_at=now,
            created_by=by,
            hold_reason=hold_reason,
            ai_written=ai_written,
            strategy=strategy,
            thread_follow_ups=threads_by_default(content_mode),
        )
        await self._campaigns.add(campaign)
        await self._audit(
            "campaign.create",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
            purpose=campaign.purpose,
        )
        return campaign

    async def update(
        self,
        tenant_id: UUID,
        campaign_id: UUID,
        *,
        by: UUID,
        name: str | None = None,
        purpose: str | None = None,
        audience_rule: str | None = None,
        policy: Policy | None = None,
        content_mode: str | None = None,
        closure_wait: int | None = None,
        closure_unit: str | None = None,
        second_approver_required: bool | None = None,
        thread_follow_ups: bool | None = None,
    ) -> Campaign:
        """Change a campaign that has not started. Only the checkpoints the change touched
        are reopened. A live or paused campaign is changed with a new version."""
        campaign = await self._campaign(tenant_id, campaign_id)
        if campaign.state not in ("draft", "approved"):
            raise ConflictError(
                "This campaign has started. Make a new version to change it, so nobody gets "
                "an email twice."
            )
        changed = self._changed(
            campaign,
            name=name,
            purpose=purpose,
            audience_rule=audience_rule,
            policy=policy,
            content_mode=content_mode,
            closure_wait=closure_wait,
            closure_unit=closure_unit,
            second_approver_required=second_approver_required,
            thread_follow_ups=thread_follow_ups,
        )
        fields = changed_fields(campaign, changed)
        if not fields:
            return campaign
        reopened = touched_checkpoints(fields)
        changed = replace(changed, state="draft" if reopened else changed.state)
        await self._campaigns.save(changed)
        await self._campaigns.reopen(tenant_id, campaign.id, reopened)
        if "audience" in reopened:
            await self._campaigns.move(
                tenant_id,
                campaign.id,
                from_states=("approved",),
                to_state="eligible",
                now=self._now(),
            )
            await self.recheck(tenant_id, changed)
        await self._audit(
            "campaign.edit",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
            fields=",".join(sorted(fields)),
            reopened=",".join(reopened),
        )
        return changed

    def _changed(
        self,
        campaign: Campaign,
        *,
        name: str | None,
        purpose: str | None,
        audience_rule: str | None,
        policy: Policy | None,
        content_mode: str | None,
        closure_wait: int | None,
        closure_unit: str | None,
        second_approver_required: bool | None,
        thread_follow_ups: bool | None = None,
    ) -> Campaign:
        return replace(
            campaign,
            name=clean_campaign_name(name) if name is not None else campaign.name,
            purpose=clean_purpose(purpose) if purpose is not None else campaign.purpose,
            audience_rule=" ".join(audience_rule.split())[:300]
            if audience_rule is not None
            else campaign.audience_rule,
            policy=policy or campaign.policy,
            content_mode=clean_content_mode(content_mode)
            if content_mode is not None
            else campaign.content_mode,
            closure_wait=max(0, min(closure_wait, 60))
            if closure_wait is not None
            else campaign.closure_wait,
            closure_unit=clean_unit(closure_unit)
            if closure_unit is not None
            else campaign.closure_unit,
            second_approver_required=second_approver_required
            if second_approver_required is not None
            else campaign.second_approver_required,
            thread_follow_ups=thread_follow_ups
            if thread_follow_ups is not None
            else campaign.thread_follow_ups,
            updated_at=self._now(),
        )

    async def add_template(
        self,
        tenant_id: UUID,
        *,
        by: UUID | None,
        name: str,
        subject: str,
        body: str,
        signature: str = "",
        valid_until: date | None = None,
        source_document: str = "",
        locked: bool = True,
        ai_written: bool = False,
        template_key: UUID | None = None,
    ) -> TemplateVersion:
        """Keep an email as a new immutable version. The text is kept exactly as given
        (only line endings are made the same); it is checked like any Sam email."""
        text = body.replace("\r\n", "\n").replace("\r", "\n")
        clean_template(subject=subject, body=text)
        key = template_key or new_id()
        latest = await self._campaigns.latest_template(tenant_id, key) if template_key else None
        version = TemplateVersion(
            id=new_id(),
            tenant_id=tenant_id,
            template_key=key,
            version=(latest.version + 1) if latest else 1,
            name=" ".join(name.split())[:MAX_TEMPLATE_NAME] or subject[:MAX_TEMPLATE_NAME],
            subject=" ".join(subject.split()),
            body=text.strip("\n"),
            locked=locked,
            valid_until=valid_until,
            source_document=source_document[:200],
            created_at=self._now(),
            ai_written=ai_written,
            created_by=by,
            signature=signature,
        )
        await self._campaigns.add_template(version)
        return version

    async def set_steps(
        self, tenant_id: UUID, campaign_id: UUID, steps: list[StepInput], *, by: UUID
    ) -> Campaign:
        """Set a campaign's emails. New text becomes a new locked version. Reopens the
        Message checkpoint, and the Schedule one when the waits changed."""
        campaign = await self._campaign(tenant_id, campaign_id)
        if campaign.state not in ("draft", "approved"):
            raise ConflictError("This campaign has started. Make a new version to change it.")
        built = await self._build_steps(tenant_id, steps, by=by)
        before = await self._campaigns.steps(tenant_id, campaign.id, campaign.version)
        await self._campaigns.set_steps(tenant_id, campaign.id, campaign.version, list(built))
        reopened: list[str] = []
        if [(item.template_key, item.template_version) for item in before] != [
            (item.template_key, item.template_version) for item in built
        ]:
            reopened.append("message")
        if [(item.delay, item.unit) for item in before[1:]] != [
            (item.delay, item.unit) for item in built[1:]
        ] or len(before) != len(built):
            reopened.append("schedule")
        if reopened:
            await self._campaigns.reopen(tenant_id, campaign.id, tuple(reopened))
            campaign = replace(campaign, state="draft", updated_at=self._now())
            await self._campaigns.save(campaign)
        await self._audit(
            "campaign.steps",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
            steps=len(built),
            reopened=",".join(reopened),
        )
        return campaign

    async def _build_steps(
        self, tenant_id: UUID, steps: list[StepInput], *, by: UUID
    ) -> tuple[Step, ...]:
        built: list[Step] = []
        for index, item in enumerate(steps, start=1):
            if (
                item.template_key is not None
                and item.template_version is not None
                and not (item.subject or item.body)
            ):
                found = await self._campaigns.template(
                    tenant_id, item.template_key, item.template_version
                )
                if found is None:
                    raise NotFoundError(f"email {index} was not found")
                key, version = found.template_key, found.version
            else:
                made = await self.add_template(
                    tenant_id,
                    by=by,
                    name=item.name or f"Email {index}",
                    subject=item.subject,
                    body=item.body,
                    valid_until=item.valid_until,
                    locked=item.locked,
                    template_key=item.template_key,
                )
                key, version = made.template_key, made.version
            built.append(
                Step(
                    position=index,
                    template_key=key,
                    template_version=version,
                    delay=item.delay,
                    unit=clean_unit(item.unit),
                )
            )
        return clean_steps(built)

    async def use_merge_fields(
        self, tenant_id: UUID, campaign_id: UUID, *, position: int, by: UUID
    ) -> Campaign:
        """The person approved turning placeholders such as [First Name] into Sam's merge
        fields in one email: a new version of it, with nothing else changed."""
        campaign = await self._campaign(tenant_id, campaign_id)
        if campaign.state not in ("draft", "approved"):
            raise ConflictError("This campaign has started. Make a new version to change it.")
        steps = await self._campaigns.steps(tenant_id, campaign.id, campaign.version)
        step = next((item for item in steps if item.position == position), None)
        if step is None:
            raise NotFoundError("that email was not found")
        template = await self._campaigns.template(
            tenant_id, step.template_key, step.template_version
        )
        if template is None:
            raise NotFoundError("that email was not found")
        subject = with_merge_fields(template.subject)
        body = with_merge_fields(template.body)
        if (subject, body) == (template.subject, template.body):
            return campaign
        made = await self.add_template(
            tenant_id,
            by=by,
            name=template.name,
            subject=subject,
            body=body,
            signature=template.signature,
            valid_until=template.valid_until,
            source_document=template.source_document,
            locked=template.locked,
            ai_written=template.ai_written,
            template_key=template.template_key,
        )
        changed = [
            replace(item, template_version=made.version) if item.position == position else item
            for item in steps
        ]
        await self._campaigns.set_steps(tenant_id, campaign.id, campaign.version, changed)
        await self._campaigns.reopen(tenant_id, campaign.id, ("message",))
        campaign = replace(campaign, state="draft", updated_at=self._now())
        await self._campaigns.save(campaign)
        await self._audit(
            "campaign.merge_fields",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
            step=position,
        )
        return campaign

    async def set_valid_until(
        self,
        tenant_id: UUID,
        campaign_id: UUID,
        *,
        position: int,
        valid_until: date | None,
        by: UUID,
    ) -> Campaign:
        """Set the last day one email may be sent: a new version with the same text."""
        campaign = await self._campaign(tenant_id, campaign_id)
        if campaign.state not in ("draft", "approved"):
            raise ConflictError("This campaign has started. Make a new version to change it.")
        steps = await self._campaigns.steps(tenant_id, campaign.id, campaign.version)
        step = next((item for item in steps if item.position == position), None)
        template = (
            None
            if step is None
            else await self._campaigns.template(tenant_id, step.template_key, step.template_version)
        )
        if step is None or template is None:
            raise NotFoundError("that email was not found")
        made = await self.add_template(
            tenant_id,
            by=by,
            name=template.name,
            subject=template.subject,
            body=template.body,
            signature=template.signature,
            valid_until=valid_until,
            source_document=template.source_document,
            locked=template.locked,
            ai_written=template.ai_written,
            template_key=template.template_key,
        )
        await self._campaigns.set_steps(
            tenant_id,
            campaign.id,
            campaign.version,
            [
                replace(item, template_version=made.version) if item.position == position else item
                for item in steps
            ],
        )
        await self._campaigns.reopen(tenant_id, campaign.id, ("message",))
        campaign = replace(campaign, state="draft", updated_at=self._now())
        await self._campaigns.save(campaign)
        return campaign

    # Who is in it

    async def recheck(self, tenant_id: UUID, campaign: Campaign) -> int:
        """Run the eligibility rules again for everyone not yet started, in start order.
        Holds from the source file (not ready, a backup) stay until a person changes
        them. Returns how many are eligible."""
        people = await self._campaigns.enrolments(
            tenant_id, campaign.id, states=_RECHECKED, limit=100_000
        )
        if not people:
            return 0
        lead_ids = [item.lead_id for item in people]
        elsewhere = await self._campaigns.active_elsewhere(
            tenant_id, lead_ids, campaign_id=campaign.id
        )
        emailed = await self._campaigns.emailed_by_default(tenant_id, lead_ids)
        running = await self._campaigns.enrolments(
            tenant_id, campaign.id, states=tuple(SENDING_STATES), limit=100_000
        )
        already: dict[str, int] = {}
        for item in running:
            key = organization_key(item.email, item.org_id)
            already[key] = already.get(key, 0) + 1
        candidates: list[Candidate] = []
        sticky: dict[UUID, Enrolment] = {}
        found: list[tuple[Enrolment, Lead]] = []
        for item in people:
            if item.rule in STICKY_RULES:
                sticky[item.id] = item
                continue
            lead = await self._leads.get(tenant_id, item.lead_id)
            if lead is None:
                continue
            found.append((item, lead))
        leads = [lead for _, lead in found]
        blocked = await self._orgs.blocked(tenant_id, leads) if self._orgs else {}
        names = (
            await self._orgs.names(
                tenant_id, [lead.org_id for lead in leads if lead.org_id is not None]
            )
            if self._orgs
            else {}
        )
        for item, lead in found:
            candidates.append(
                Candidate(
                    key=item.id,
                    email=lead.email,
                    status=lead.status,
                    certainty=lead.certainty,
                    notes=lead.notes,
                    is_backup=lead.backup_of is not None,
                    already_emailed=lead.id in emailed,
                    other_campaign=elsewhere.get(lead.id, ""),
                    organization=organization_key(lead.email, lead.org_id),
                    organization_name=names.get(lead.org_id, "") if lead.org_id else "",
                    blocked=blocked.get(lead.id, ""),
                )
            )
        verdicts = check(
            candidates,
            minimum=campaign.policy.minimum_certainty,
            org_limit=campaign.policy.org_limit,
            already_at=already,
        )
        by_id = {item.id: item for item in people}
        now = self._now()
        eligible = 0
        for verdict in verdicts:
            before = by_id[verdict.key]
            if verdict.eligible:
                eligible += 1
                if before.state in ("staged", "held"):
                    await self._campaigns.update_enrolment(
                        tenant_id, before.id, now=now, state="eligible", reason="", rule=""
                    )
            elif before.state != "held" or before.reason != verdict.reason:
                await self._campaigns.update_enrolment(
                    tenant_id,
                    before.id,
                    now=now,
                    state="held",
                    reason=verdict.reason,
                    rule=verdict.rule,
                )
        return eligible

    # Approving

    async def approve(
        self, tenant_id: UUID, campaign_id: UUID, checkpoint: str, *, by: UUID
    ) -> CampaignView:
        """Approve one checkpoint for the current version. Approving Audience runs the
        eligibility rules again and readies the eligible people; approving Message
        releases emails Sam wrote; approving Audience releases a recruiting hold."""
        if checkpoint not in CHECKPOINTS:
            raise ValidationError("choose audience, message or schedule")
        campaign = await self._campaign(tenant_id, campaign_id)
        if campaign.state not in ("draft", "approved", "paused"):
            raise ConflictError("Only a campaign that is not running can be approved.")
        now = self._now()
        if checkpoint == "audience":
            await self._campaigns.move(
                tenant_id, campaign.id, from_states=("approved",), to_state="eligible", now=now
            )
            if await self.recheck(tenant_id, campaign) == 0 and campaign.state != "paused":
                raise ConflictError("No contacts are eligible yet. See why each one is held.")
            await self._campaigns.move(
                tenant_id, campaign.id, from_states=("eligible",), to_state="approved", now=now
            )
            if campaign.hold_reason == RECRUITING_HOLD:
                campaign = replace(campaign, hold_reason="")
        if checkpoint == "message":
            steps = await self._campaigns.steps(tenant_id, campaign.id, campaign.version)
            if not steps:
                raise ConflictError("Add at least one email first.")
            if campaign.hold_reason == AI_HOLD:
                campaign = replace(campaign, hold_reason="")
        await self._campaigns.reopen(tenant_id, campaign.id, (checkpoint,))
        await self._campaigns.add_approval(
            Approval(
                id=new_id(),
                tenant_id=tenant_id,
                campaign_id=campaign.id,
                checkpoint=checkpoint,
                approved_by=by,
                approved_at=now,
                campaign_version=campaign.version,
            )
        )
        approvals = await self._campaigns.approvals(tenant_id, campaign.id)
        green = all(
            state.approved for state in checkpoint_states(approvals, version=campaign.version)
        )
        if campaign.state == "draft" and green:
            campaign = replace(campaign, state="approved")
        await self._campaigns.save(replace(campaign, updated_at=now))
        await self._audit(
            "campaign.approve",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
            checkpoint=checkpoint,
            version=campaign.version,
        )
        return await self.view(tenant_id, campaign.id)

    # Simulating

    async def simulate(
        self,
        tenant_id: UUID,
        campaign_id: UUID,
        *,
        days: int = 30,
        replies_after: dict[UUID, int] | None = None,
    ) -> tuple[Simulation, dict[UUID, Enrolment]]:
        """The dated dry run: everyone eligible or approved as if launched now, and
        everyone running from where they are."""
        agent = await self._agent(tenant_id)
        campaign = await self._campaign(tenant_id, campaign_id)
        settings = agent.settings
        today = self._today(settings)
        people = await self._campaigns.enrolments(
            tenant_id,
            campaign.id,
            states=("eligible", "approved", "scheduled", "in_sequence"),
            limit=100_000,
        )
        steps = await self._campaigns.steps(tenant_id, campaign.id, campaign.version)
        start = self._start_day(campaign, settings)
        expired: dict[int, date] = {}
        for step in steps:
            template = await self._campaigns.template(
                tenant_id, step.template_key, step.template_version
            )
            if template is not None and template.valid_until is not None:
                expired[step.position] = template.valid_until + timedelta(days=1)
        contacts = [
            Pace(
                id=item.id,
                state="scheduled" if item.state in ("eligible", "approved") else item.state,
                current_step=item.current_step,
                next_due=item.next_due if item.state in SENDING_STATES else start,
                position=item.position,
                steps=len(steps),
            )
            for item in people
        ]
        result = simulate(
            start=min(start, today) if campaign.state == "live" else start,
            days=max(1, min(days, MAX_SIMULATION_DAYS)),
            contacts=contacts,
            policy=campaign.policy,
            delays=[(item.delay, item.unit) for item in steps],
            closure_wait=campaign.closure_wait,
            closure_unit=campaign.closure_unit,
            daily_cap=settings.daily_cap,
            replies_after=replies_after,
            expired_from=expired,
        )
        return result, {item.id: item for item in people}

    def _start_day(self, campaign: Campaign, settings: Settings) -> date:
        """The first day a launch now would send on: today if the sending hours are not
        over, else the next sending day; never before the campaign's own start day."""
        now = self._now().astimezone(ZoneInfo(settings.time_zone))
        day = now.date()
        if now.strftime("%H:%M") >= settings.window_end:
            day += timedelta(days=1)
        if campaign.policy.start_on is not None and campaign.policy.start_on > day:
            day = campaign.policy.start_on
        return next_send_day(day, campaign.policy)

    # Launch, pause, resume

    async def launch(
        self, tenant_id: UUID, campaign_id: UUID, *, by: UUID, administrator: bool
    ) -> CampaignView:
        """Start sending. Only an owner or administrator, and only when nothing is
        missing (`launch_gaps`)."""
        if not administrator:
            raise PermissionDeniedError("only an owner or administrator can launch a campaign")
        agent = await self._agent(tenant_id)
        view = await self.view(tenant_id, campaign_id, launcher=by)
        if view.launch_gaps:
            raise ConflictError(" ".join(view.launch_gaps))
        campaign = view.campaign
        now = self._now()
        start = self._start_day(campaign, agent.settings)
        await self._campaigns.move(
            tenant_id,
            campaign.id,
            from_states=("approved", "eligible"),
            to_state="scheduled",
            now=now,
            next_due=start,
            version=campaign.version,
        )
        await self._campaigns.add_approval(
            Approval(
                id=new_id(),
                tenant_id=tenant_id,
                campaign_id=campaign.id,
                checkpoint="launch",
                approved_by=by,
                approved_at=now,
                campaign_version=campaign.version,
            )
        )
        await self._campaigns.save(replace(campaign, state="live", launched_at=now, updated_at=now))
        await self._audit(
            "campaign.launch",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
            version=campaign.version,
            contacts=view.counts.of("eligible", "approved"),
            test_mode=agent.settings.test_mode,
        )
        return await self.view(tenant_id, campaign.id)

    async def pause(self, tenant_id: UUID, campaign_id: UUID, *, by: UUID) -> Campaign:
        """Stop new sends. Everyone keeps their place."""
        campaign = await self._campaign(tenant_id, campaign_id)
        if campaign.state != "live":
            raise ConflictError("Only a running campaign can be paused.")
        paused = replace(campaign, state="paused", updated_at=self._now())
        await self._campaigns.save(paused)
        await self._audit(
            "campaign.pause",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
        )
        return paused

    async def resume(
        self, tenant_id: UUID, campaign_id: UUID, *, by: UUID, administrator: bool
    ) -> Campaign:
        """Start again. Follow-ups that fell due during the pause are spread over the next
        sending days under the caps, so the first day back is not a flood. A paused
        campaign whose checkpoints were reopened by a change needs them approved first."""
        if not administrator:
            raise PermissionDeniedError("only an owner or administrator can resume a campaign")
        agent = await self._agent(tenant_id)
        campaign = await self._campaign(tenant_id, campaign_id)
        if campaign.state != "paused":
            raise ConflictError("Only a paused campaign can be resumed.")
        approvals = await self._campaigns.approvals(tenant_id, campaign.id)
        missing = [
            state.checkpoint
            for state in checkpoint_states(approvals, version=campaign.version)
            if not state.approved
        ]
        if missing:
            raise ConflictError(
                "Approve the changed checkpoints first: " + ", ".join(missing) + "."
            )
        if legal_gaps(agent.settings):
            raise ConflictError(" ".join(legal_gaps(agent.settings)))
        paused = await self._paused_mailbox(tenant_id, mailbox_id_of(campaign.mailbox))
        if paused:
            raise ConflictError(
                f"Sam paused the campaigns on this mailbox: {paused} Fix it and clear the "
                "pause under Deliverability first, or move the campaign to another mailbox."
            )
        today = self._today(agent.settings)
        people = await self._campaigns.enrolments(
            tenant_id, campaign.id, states=tuple(SENDING_STATES), limit=100_000
        )
        steps = await self._campaigns.steps(tenant_id, campaign.id, campaign.version)
        moved = spread(
            today,
            [
                Pace(
                    id=item.id,
                    state=item.state,
                    current_step=item.current_step,
                    next_due=item.next_due,
                    position=item.position,
                    steps=len(steps),
                )
                for item in people
            ],
            policy=campaign.policy,
        )
        now = self._now()
        for enrolment_id, day in moved.items():
            await self._campaigns.update_enrolment(tenant_id, enrolment_id, now=now, next_due=day)
        # People approved by a new version's audience approval start from today.
        await self._campaigns.move(
            tenant_id,
            campaign.id,
            from_states=("approved",),
            to_state="scheduled",
            now=now,
            next_due=self._start_day(campaign, agent.settings),
            version=campaign.version,
        )
        resumed = replace(campaign, state="live", updated_at=now)
        await self._campaigns.save(resumed)
        await self._audit(
            "campaign.resume",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
            replanned=len(moved),
        )
        return resumed

    async def new_version(
        self,
        tenant_id: UUID,
        campaign_id: UUID,
        *,
        by: UUID,
        apply_to: str,
        steps: list[StepInput] | None = None,
        policy: Policy | None = None,
        name: str | None = None,
        audience_rule: str | None = None,
        closure_wait: int | None = None,
        closure_unit: str | None = None,
    ) -> Campaign:
        """Change a live or paused campaign. The change is a new version; the campaign
        pauses until the checkpoints it touched are approved again and it is resumed.
        "new_only": people already started keep the version they started on. "remaining_
        steps": they move to the new version for the steps they have not had. Steps are
        counted by number, so nobody gets a step twice."""
        if apply_to not in ("new_only", "remaining_steps"):
            raise ValidationError("choose new contacts only, or also the remaining steps")
        campaign = await self._campaign(tenant_id, campaign_id)
        if campaign.state not in ("live", "paused"):
            raise ConflictError("Only a campaign that has started gets versions. Edit it instead.")
        before_steps = await self._campaigns.steps(tenant_id, campaign.id, campaign.version)
        version = campaign.version + 1
        built = (
            await self._build_steps(tenant_id, steps, by=by) if steps is not None else before_steps
        )
        changed = self._changed(
            campaign,
            name=name,
            purpose=None,
            audience_rule=audience_rule,
            policy=policy,
            content_mode=None,
            closure_wait=closure_wait,
            closure_unit=closure_unit,
            second_approver_required=None,
        )
        fields = changed_fields(campaign, changed)
        if [(item.template_key, item.template_version) for item in before_steps] != [
            (item.template_key, item.template_version) for item in built
        ]:
            fields.add("steps")
        if [(item.delay, item.unit) for item in before_steps] != [
            (item.delay, item.unit) for item in built
        ]:
            fields.add("delays")
        if not fields:
            raise ValidationError("nothing changed")
        await self._campaigns.set_steps(tenant_id, campaign.id, version, list(built))
        # Approvals carry over to the new version for checkpoints the change did not touch.
        reopened = touched_checkpoints(fields)
        now = self._now()
        for approval in await self._campaigns.approvals(tenant_id, campaign.id):
            if (
                approval.campaign_version == campaign.version
                and approval.checkpoint in CHECKPOINTS
                and approval.checkpoint not in reopened
            ):
                await self._campaigns.add_approval(
                    replace(approval, id=new_id(), campaign_version=version, approved_at=now)
                )
        # Who moves to the new version.
        waiting = ("staged", "eligible", "held", "approved")
        for item in await self._campaigns.enrolments(
            tenant_id, campaign.id, states=None, limit=100_000
        ):
            starts_new = item.state in waiting or (
                item.state == "scheduled" and item.current_step == 0
            )
            if starts_new or (apply_to == "remaining_steps" and item.state in SENDING_STATES):
                await self._campaigns.update_enrolment(
                    tenant_id, item.id, now=now, campaign_version=version
                )
        apply: ApplyTo = "remaining_steps" if apply_to == "remaining_steps" else "new_only"
        updated = replace(
            changed,
            version=version,
            state="paused",
            apply_to=apply,
            updated_at=now,
        )
        await self._campaigns.save(updated)
        await self._audit(
            "campaign.version",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
            version=version,
            apply_to=apply,
            fields=",".join(sorted(fields)),
            reopened=",".join(reopened),
        )
        return updated

    # After launch

    async def today(self, tenant_id: UUID, campaign_id: UUID) -> Today:
        agent = await self._agent(tenant_id)
        campaign = await self._campaign(tenant_id, campaign_id)
        settings = agent.settings
        now = self._now()
        start, end = local_day(now, settings.time_zone)
        first, total = await self._campaigns.sent_between(tenant_id, campaign.id, start, end)
        week, _ = await self.simulate(tenant_id, campaign.id, days=7)
        replied = await self._campaigns.enrolments(
            tenant_id, campaign.id, states=("replied",), limit=50
        )
        held = await self._campaigns.enrolments(
            tenant_id, campaign.id, states=("held", "stopped"), limit=200
        )
        return Today(
            campaign=campaign,
            sent_today=total,
            first_today=first,
            next_days=week,
            replied=tuple(replied),
            held=tuple(held),
            counts=await self._campaigns.counts(tenant_id, campaign.id),
        )

    # The mailbox a campaign sends from (t_0066)

    async def set_mailbox(
        self,
        tenant_id: UUID,
        campaign_id: UUID,
        mailbox_id: UUID | None,
        *,
        by: UUID,
        administrator: bool,
    ) -> Campaign:
        """Send this campaign from another of the organization's mailboxes. Nobody gets
        an email twice: the send rules count each person's steps, whichever mailbox."""
        if not administrator:
            raise PermissionDeniedError("only an owner or administrator can change the mailbox")
        campaign = await self._campaign(tenant_id, campaign_id)
        if campaign.state == "completed":
            raise ConflictError("This campaign has finished.")
        if mailbox_id is not None and (
            self._directory is None or await self._directory.get(tenant_id, mailbox_id) is None
        ):
            raise NotFoundError("that mailbox was not found")
        value = "" if mailbox_id is None else str(mailbox_id)
        if value == campaign.mailbox:
            return campaign
        changed = replace(campaign, mailbox=value, updated_at=self._now())
        await self._campaigns.save(changed)
        await self._audit(
            "campaign.mailbox",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
            mailbox=mailbox_key(mailbox_id),
        )
        return changed

    async def auto_pause(self, tenant_id: UUID, mailbox_id: UUID | None, *, reason: str) -> int:
        """Pause every running campaign on this mailbox because of bounces or complaints.
        Each pause is audited. Returns how many were paused."""
        paused = 0
        for campaign in await self._campaigns.live(tenant_id):
            if mailbox_id_of(campaign.mailbox) != mailbox_id:
                continue
            await self._campaigns.save(replace(campaign, state="paused", updated_at=self._now()))
            await self._audit(
                "campaign.auto_pause",
                by=None,
                tenant_id=tenant_id,
                target_type="sales_campaign",
                target_id=str(campaign.id),
                mailbox=mailbox_key(mailbox_id),
            )
            paused += 1
        return paused

    # Experiments (t_0066)

    def _need_scale(self) -> ScaleStore:
        if self._scale is None:
            raise ConflictError("Experiments are not switched on here.")
        return self._scale

    async def variants(self, tenant_id: UUID, campaign_id: UUID) -> dict[int, Variant]:
        campaign = await self._campaign(tenant_id, campaign_id)
        if self._scale is None:
            return {}
        return await self._scale.variants(tenant_id, campaign.id, campaign.version)

    async def add_variant(
        self,
        tenant_id: UUID,
        campaign_id: UUID,
        *,
        position: int,
        kind: str,
        text: str,
        by: UUID,
    ) -> CampaignView:
        """A version B of one email: the same email with another subject or opening. It
        is a new template version, so the Message checkpoint must be approved again
        before it goes. Only while the campaign is not running: pause it first."""
        scale = self._need_scale()
        cleaned_kind = clean_kind(kind)
        campaign = await self._campaign(tenant_id, campaign_id)
        if campaign.state not in ("draft", "approved", "paused"):
            raise ConflictError("Pause the campaign first, then add the variant.")
        steps = await self._campaigns.steps(tenant_id, campaign.id, campaign.version)
        step = next((item for item in steps if item.position == position), None)
        if step is None:
            raise NotFoundError(f"email {position} was not found")
        base = await self._campaigns.template(tenant_id, step.template_key, step.template_version)
        if base is None:
            raise NotFoundError(f"email {position} was not found")
        subject, body = variant_copy(
            subject=base.subject, body=base.body, kind=cleaned_kind, text=text
        )
        made = await self.add_template(
            tenant_id,
            by=by,
            name=f"{base.name} (version B)",
            subject=subject,
            body=body,
            signature=base.signature,
            valid_until=base.valid_until,
            source_document=base.source_document,
            locked=base.locked,
            ai_written=base.ai_written,
            template_key=base.template_key,
        )
        await scale.set_variant(
            Variant(
                tenant_id=tenant_id,
                campaign_id=campaign.id,
                campaign_version=campaign.version,
                position=position,
                kind=cleaned_kind,
                template_key=made.template_key,
                template_version=made.version,
                created_at=self._now(),
                created_by=by,
            )
        )
        await self._reopen_message(tenant_id, campaign)
        await self._audit(
            "campaign.variant",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
            step=position,
            kind=cleaned_kind,
        )
        return await self.view(tenant_id, campaign.id)

    async def _reopen_message(self, tenant_id: UUID, campaign: Campaign) -> None:
        await self._campaigns.reopen(tenant_id, campaign.id, ("message",))
        if campaign.state == "approved":
            await self._campaigns.save(replace(campaign, state="draft", updated_at=self._now()))

    async def remove_variant(
        self, tenant_id: UUID, campaign_id: UUID, *, position: int, by: UUID
    ) -> CampaignView:
        """Stop the experiment on this email: everyone gets version A again."""
        scale = self._need_scale()
        campaign = await self._campaign(tenant_id, campaign_id)
        if position not in await scale.variants(tenant_id, campaign.id, campaign.version):
            raise NotFoundError("this email has no variant")
        await scale.delete_variant(tenant_id, campaign.id, campaign.version, position)
        await self._audit(
            "campaign.variant_removed",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
            step=position,
        )
        return await self.view(tenant_id, campaign.id)

    async def choose_variant(
        self, tenant_id: UUID, campaign_id: UUID, *, position: int, keep: str, by: UUID
    ) -> CampaignView:
        """The client picks the version to keep; Sam never does. Both versions were
        approved, so keeping either needs no new approval. Keeping B makes it the email
        everyone gets from now on."""
        if keep not in ("A", "B"):
            raise ValidationError("keep version A or version B")
        scale = self._need_scale()
        campaign = await self._campaign(tenant_id, campaign_id)
        variant = (await scale.variants(tenant_id, campaign.id, campaign.version)).get(position)
        if variant is None:
            raise NotFoundError("this email has no variant")
        if keep == "B":
            steps = await self._campaigns.steps(tenant_id, campaign.id, campaign.version)
            await self._campaigns.set_steps(
                tenant_id,
                campaign.id,
                campaign.version,
                [
                    replace(
                        item,
                        template_key=variant.template_key,
                        template_version=variant.template_version,
                    )
                    if item.position == position
                    else item
                    for item in steps
                ],
            )
        await scale.delete_variant(tenant_id, campaign.id, campaign.version, position)
        await self._audit(
            "campaign.variant_chosen",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_campaign",
            target_id=str(campaign.id),
            step=position,
            kept=keep,
        )
        return await self.view(tenant_id, campaign.id)

    async def experiments(self, tenant_id: UUID, campaign_id: UUID) -> list[ExperimentResult]:
        """Each experiment's result, shown only once both versions reached the minimum."""
        campaign = await self._campaign(tenant_id, campaign_id)
        if self._scale is None:
            return []
        found = await self._scale.variants(tenant_id, campaign.id, campaign.version)
        if not found:
            return []
        rules = await self._scale.rules(tenant_id)
        stats = await self._scale.arm_stats(tenant_id, campaign.id)
        results: list[ExperimentResult] = []
        for position, variant in sorted(found.items()):
            arms = {item.arm: item for item in stats if item.position == position}
            results.append(
                judge(
                    variant,
                    arms.get("A"),
                    arms.get("B"),
                    min_sends=rules.experiment_min_sends,
                )
            )
        return results

    async def template_version(
        self, tenant_id: UUID, template_key: UUID, version: int
    ) -> TemplateVersion | None:
        return await self._campaigns.template(tenant_id, template_key, version)

    def use_domain_gate(self, gate: DomainGate) -> None:
        """Add the sending-domain check to the launch gate. Set after construction
        because the deliverability desk itself simulates through this desk."""
        self._domain_gate = gate
