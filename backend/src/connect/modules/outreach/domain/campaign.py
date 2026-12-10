"""Campaigns: who Sam writes to, with which approved emails, how often, and when it stops.

A campaign is one Campaign Plan (owner decision of 1 December 2026,
`AIDocs/04-Modules/outreach/campaigns-plan.md`): a purpose, an audience, ordered steps
that each name an exact template version, a sending policy, a content mode, and three
checkpoints a person approves before the fourth click, Launch.

Every organization that never opens Campaigns keeps sending exactly as before: its
settings and follow-ups are shown as its *default campaign* (`default_campaign`), which
is read only here and runs on the unchanged send pass.

Pure: no database, no web framework.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from connect.modules.outreach.domain.agent import DEFAULT_SEND_DAYS, Settings, clean_send_days
from connect.platform.common.errors import ValidationError

Purpose = Literal["sales", "partnership", "recruiting", "reengagement"]
ContentMode = Literal["exact", "fill", "ai_suggest", "ai_write"]
CampaignState = Literal["draft", "approved", "live", "paused", "completed"]
DelayUnit = Literal["business", "calendar"]
Checkpoint = Literal["audience", "message", "schedule"]
ApplyTo = Literal["new_only", "remaining_steps"]
Certainty = Literal["verified", "pattern", "guess", "unknown"]

PURPOSES: tuple[str, ...] = ("sales", "partnership", "recruiting", "reengagement")
CONTENT_MODES: tuple[str, ...] = ("exact", "fill", "ai_suggest", "ai_write")
CHECKPOINTS: tuple[Checkpoint, ...] = ("audience", "message", "schedule")
CERTAINTIES: tuple[Certainty, ...] = ("verified", "pattern", "guess", "unknown")
# The default minimum (owner decision 5): verified and pattern addresses; guesses held.
DEFAULT_MINIMUM: Certainty = "pattern"

PURPOSE_NAMES: dict[str, str] = {
    "sales": "Sales",
    "partnership": "Partnership",
    "recruiting": "Recruiting or advisory",
    "reengagement": "Re-engagement",
}
CHECKPOINT_NAMES: dict[str, str] = {
    "audience": "Audience",
    "message": "Message",
    "schedule": "Schedule",
}

MAX_STEPS = 10
MAX_DELAY = 60
MAX_NAME = 80
MAX_PER_DAY = 200
MAX_HOLIDAYS = 60
MAX_ORG_LIMIT = 50

# Policy fields, by the checkpoint a change to them reopens.
AUDIENCE_FIELDS = frozenset({"audience_rule", "org_limit", "minimum_certainty"})
SCHEDULE_FIELDS = frozenset(
    {
        "new_per_day",
        "total_per_day",
        "send_days",
        "holidays",
        "start_on",
        "end_on",
        "closure_wait",
        "closure_unit",
        "delays",
    }
)
MESSAGE_FIELDS = frozenset({"content_mode", "steps", "purpose", "thread_follow_ups"})


@dataclass(frozen=True, slots=True)
class Policy:
    """How much and when a campaign may send."""

    # First emails a day (new contacts started).
    new_per_day: int = 5
    # Every email of this campaign a day, follow-ups included.
    total_per_day: int = 25
    send_days: tuple[int, ...] = DEFAULT_SEND_DAYS
    holidays: tuple[date, ...] = ()
    start_on: date | None = None
    end_on: date | None = None
    # Active contacts at one organization (by email domain) at a time.
    org_limit: int = 1
    # The lowest address certainty that may be emailed.
    minimum_certainty: Certainty = DEFAULT_MINIMUM


@dataclass(frozen=True, slots=True)
class Step:
    """One email of the sequence. `delay` counts from the actual send of the previous
    step (for step 1, from launch or the start day)."""

    position: int
    template_key: UUID
    template_version: int
    delay: int = 0
    unit: DelayUnit = "business"


@dataclass(frozen=True, slots=True)
class Campaign:
    id: UUID
    tenant_id: UUID
    name: str
    purpose: Purpose
    # Who is in it, in words, e.g. 'campaign = "Hospitals that run a DME"'.
    audience_rule: str
    # The address it sends from. Empty: the organization's connected mailbox.
    mailbox: str
    policy: Policy
    content_mode: ContentMode
    state: CampaignState
    version: int
    second_approver_required: bool
    # After the last step, wait this long for a reply before closing as no reply.
    closure_wait: int
    closure_unit: DelayUnit
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None = None
    launched_at: datetime | None = None
    # Why it is held before anyone can approve it, such as "AI-written: check the
    # wording". Empty when nothing holds it.
    hold_reason: str = ""
    # Whether its emails were drafted by Sam rather than supplied by the client.
    ai_written: bool = False
    # For a later version: whether people already in the sequence move to it.
    apply_to: ApplyTo = "new_only"
    # The organization's default campaign: its settings and follow-ups, read only.
    is_default: bool = False
    # Follow-ups go as replies under the first email ("Re: <first subject>", same
    # conversation). Off for locked copy unless the client switches it on: each email
    # then keeps its own subject line, as written.
    thread_follow_ups: bool = False
    # The AI-assisted plan behind it (Level 2): purpose, audience, value, sequence and
    # success measure, as JSON. Empty for a campaign the client wrote.
    strategy: str = ""


@dataclass(frozen=True, slots=True)
class TemplateVersion:
    """One immutable version of a campaign email. Locked copy is sent byte-for-byte;
    any edit makes a new version."""

    id: UUID
    tenant_id: UUID
    template_key: UUID
    version: int
    name: str
    subject: str
    body: str
    locked: bool
    valid_until: date | None
    source_document: str
    created_at: datetime
    ai_written: bool = False
    created_by: UUID | None = None
    # The closing lines as written ("Sincerely, ..."), shown apart; they are also in the
    # body, which is what is sent.
    signature: str = ""


EnrolmentState = Literal[
    "staged",
    "eligible",
    "held",
    "approved",
    "scheduled",
    "in_sequence",
    "replied",
    "completed_no_reply",
    "stopped",
]
ENROLMENT_STATES: tuple[str, ...] = (
    "staged",
    "eligible",
    "held",
    "approved",
    "scheduled",
    "in_sequence",
    "replied",
    "completed_no_reply",
    "stopped",
)
# States in which a person counts as being in a campaign: one at a time per person.
ACTIVE_STATES = frozenset({"approved", "scheduled", "in_sequence"})
# States the send pass works on.
SENDING_STATES = frozenset({"scheduled", "in_sequence"})
FINISHED_STATES = frozenset({"replied", "completed_no_reply", "stopped"})


@dataclass(frozen=True, slots=True)
class Enrolment:
    """One person in one campaign."""

    id: UUID
    tenant_id: UUID
    campaign_id: UUID
    lead_id: UUID
    state: EnrolmentState
    # Why it is held or stopped, as a sentence; and which rule, as a key.
    reason: str
    rule: str
    # Steps sent so far. The next step is `current_step + 1`.
    current_step: int
    # The local day the next step is due, in the organization's time zone.
    next_due: date | None
    campaign_version: int
    # Order in which contacts start: the row order of the file.
    position: int
    created_at: datetime
    updated_at: datetime
    last_sent_at: datetime | None = None
    # Replies up to this time are dealt with: an "out of office" or "not now" the
    # sequence was paused for (t_0065). None: every reply since it began counts.
    replies_after: datetime | None = None
    # Filled in when listed.
    email: str = ""
    name: str = ""
    company: str = ""
    org_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Approval:
    id: UUID
    tenant_id: UUID
    campaign_id: UUID
    checkpoint: str
    approved_by: UUID
    approved_at: datetime
    campaign_version: int


# Cleaning what a person sends


def clean_campaign_name(value: str) -> str:
    cleaned = " ".join(value.split())
    if not cleaned:
        raise ValidationError("give the campaign a name")
    if len(cleaned) > MAX_NAME:
        raise ValidationError(f"a campaign name is at most {MAX_NAME} characters")
    return cleaned


def clean_purpose(value: str) -> Purpose:
    if value not in PURPOSES:
        raise ValidationError("choose the purpose from the list")
    return value  # type: ignore[return-value]


def clean_content_mode(value: str) -> ContentMode:
    if value not in CONTENT_MODES:
        raise ValidationError("choose how the emails are written from the list")
    return value  # type: ignore[return-value]


def clean_unit(value: str) -> DelayUnit:
    if value not in ("business", "calendar"):
        raise ValidationError("a wait is in business days or calendar days")
    return value  # type: ignore[return-value]


def threads_by_default(content_mode: str) -> bool:
    """Whether a new campaign sends follow-ups under its first email: yes for emails Sam
    writes or fills in, no for locked copy (it keeps every subject as written)."""
    return content_mode != "exact"


def clean_certainty(value: str) -> Certainty:
    if value not in CERTAINTIES:
        raise ValidationError("choose the lowest certainty from the list")
    return value  # type: ignore[return-value]


def clean_policy(
    *,
    new_per_day: int,
    total_per_day: int,
    send_days: tuple[int, ...] | list[int],
    holidays: tuple[date, ...] | list[date] = (),
    start_on: date | None = None,
    end_on: date | None = None,
    org_limit: int = 1,
    minimum_certainty: str = DEFAULT_MINIMUM,
) -> Policy:
    if not 1 <= new_per_day <= MAX_PER_DAY:
        raise ValidationError(f"new contacts a day must be between 1 and {MAX_PER_DAY}")
    if not 1 <= total_per_day <= MAX_PER_DAY:
        raise ValidationError(f"emails a day must be between 1 and {MAX_PER_DAY}")
    if new_per_day > total_per_day:
        raise ValidationError("new contacts a day cannot be more than emails a day")
    if not 1 <= org_limit <= MAX_ORG_LIMIT:
        raise ValidationError(f"contacts per organization must be between 1 and {MAX_ORG_LIMIT}")
    if len(holidays) > MAX_HOLIDAYS:
        raise ValidationError(f"add at most {MAX_HOLIDAYS} days off")
    if start_on is not None and end_on is not None and end_on < start_on:
        raise ValidationError("the campaign must end after it starts")
    return Policy(
        new_per_day=new_per_day,
        total_per_day=total_per_day,
        send_days=clean_send_days(send_days),
        holidays=tuple(sorted(set(holidays))),
        start_on=start_on,
        end_on=end_on,
        org_limit=org_limit,
        minimum_certainty=clean_certainty(minimum_certainty),
    )


def clean_steps(steps: list[Step]) -> tuple[Step, ...]:
    """Steps in order, numbered from 1. The first waits for nothing."""
    if len(steps) > MAX_STEPS:
        raise ValidationError(f"a campaign has at most {MAX_STEPS} emails")
    cleaned: list[Step] = []
    for index, step in enumerate(steps, start=1):
        if not 0 <= step.delay <= MAX_DELAY:
            raise ValidationError(f"a wait is between 0 and {MAX_DELAY} days")
        cleaned.append(
            replace(
                step,
                position=index,
                delay=0 if index == 1 else step.delay,
                unit=clean_unit(step.unit),
            )
        )
    return tuple(cleaned)


# Changes and approvals


def touched_checkpoints(changed: set[str]) -> tuple[Checkpoint, ...]:
    """Which checkpoints a change reopens: only the ones it touched."""
    found: list[Checkpoint] = []
    if changed & AUDIENCE_FIELDS:
        found.append("audience")
    if changed & MESSAGE_FIELDS:
        found.append("message")
    if changed & SCHEDULE_FIELDS:
        found.append("schedule")
    return tuple(found)


def changed_fields(before: Campaign, after: Campaign) -> set[str]:
    found: set[str] = set()
    for name in (
        "name",
        "purpose",
        "audience_rule",
        "mailbox",
        "content_mode",
        "thread_follow_ups",
    ):
        if getattr(before, name) != getattr(after, name):
            found.add(name)
    for name in ("closure_wait", "closure_unit"):
        if getattr(before, name) != getattr(after, name):
            found.add(name)
    for name in (
        "new_per_day",
        "total_per_day",
        "send_days",
        "holidays",
        "start_on",
        "end_on",
        "org_limit",
        "minimum_certainty",
    ):
        if getattr(before.policy, name) != getattr(after.policy, name):
            found.add(name)
    if before.second_approver_required != after.second_approver_required:
        found.add("second_approver_required")
    return found


@dataclass(frozen=True, slots=True)
class CheckpointState:
    checkpoint: str
    approved: bool
    approved_by: UUID | None = None
    approved_at: datetime | None = None


def checkpoint_states(approvals: list[Approval], *, version: int) -> tuple[CheckpointState, ...]:
    """Each checkpoint, green when someone approved it for this version and nothing
    reopened it since (reopening removes the approval)."""
    states: list[CheckpointState] = []
    for checkpoint in CHECKPOINTS:
        found = [
            item
            for item in approvals
            if item.checkpoint == checkpoint and item.campaign_version == version
        ]
        latest = max(found, key=lambda item: item.approved_at) if found else None
        states.append(
            CheckpointState(
                checkpoint=checkpoint,
                approved=latest is not None,
                approved_by=None if latest is None else latest.approved_by,
                approved_at=None if latest is None else latest.approved_at,
            )
        )
    return tuple(states)


@dataclass(frozen=True, slots=True)
class LaunchFacts:
    """What the launch check needs to know besides the campaign."""

    approvals: tuple[Approval, ...]
    steps: tuple[Step, ...]
    templates: dict[tuple[UUID, int], TemplateVersion]
    legal_gaps: tuple[str, ...]
    # Contacts that would start: eligible or approved.
    ready_contacts: int
    mailbox_problem: str
    today: date
    launcher: UUID | None = None
    test_mode: bool = False
    extra: tuple[str, ...] = field(default_factory=tuple)


def launch_gaps(campaign: Campaign, facts: LaunchFacts) -> tuple[str, ...]:
    """What is still missing before this campaign may launch, each as a sentence the
    person can act on. Empty: the Launch button is enabled."""
    found: list[str] = []
    if campaign.is_default:
        found.append("The default campaign starts from the Send tab.")
        return tuple(found)
    if campaign.state not in ("draft", "approved"):
        found.append("Only a campaign that has not started can be launched.")
    if campaign.hold_reason:
        found.append(campaign.hold_reason)
    states = checkpoint_states(list(facts.approvals), version=campaign.version)
    for state in states:
        if not state.approved:
            found.append(f"Approve the {CHECKPOINT_NAMES[state.checkpoint]} checkpoint.")
    if campaign.second_approver_required:
        people = {state.approved_by for state in states if state.approved_by is not None}
        if facts.launcher is not None:
            people.add(facts.launcher)
        if len(people) < 2:
            found.append("A second person must approve one of the checkpoints.")
    if not facts.steps:
        found.append("Add at least one email.")
    for step in facts.steps:
        template = facts.templates.get((step.template_key, step.template_version))
        if template is None:
            found.append(f"Email {step.position} is missing. Choose it again.")
        elif template.valid_until is not None and template.valid_until < facts.today:
            found.append(
                f"Email {step.position} was only valid until "
                f"{template.valid_until.isoformat()}. Update it or remove it."
            )
    if facts.ready_contacts == 0:
        found.append("No contacts are ready for this campaign yet.")
    if facts.mailbox_problem:
        found.append(facts.mailbox_problem)
    # The legal gate (Phase 0): no automatic email without these.
    found.extend(facts.legal_gaps)
    found.extend(facts.extra)
    return tuple(found)


# The default campaign


def default_campaign(
    tenant_id: UUID, settings: Settings, *, has_template: bool, now: datetime
) -> Campaign:
    """The organization's current settings and follow-ups, shown as its default campaign.
    Its id is the organization's own id; it has no row and cannot be edited here. The
    Settings and Email tabs change it, and the Send tab starts it, as before."""
    state: CampaignState = (
        "live"
        if settings.running and settings.mode == "automatic" and not settings.test_mode
        else "draft"
    )
    return Campaign(
        id=tenant_id,
        tenant_id=tenant_id,
        name="Default campaign",
        purpose="sales",
        audience_rule="Every active lead not in another campaign",
        mailbox="",
        policy=Policy(
            new_per_day=settings.daily_cap,
            total_per_day=settings.daily_cap,
            send_days=settings.send_days,
            minimum_certainty="unknown",
            org_limit=MAX_ORG_LIMIT,
        ),
        content_mode="fill",
        state=state,
        version=1,
        second_approver_required=False,
        closure_wait=0,
        closure_unit="calendar",
        created_at=now,
        updated_at=now,
        hold_reason="" if has_template else "Write the email on the Email tab first.",
        is_default=True,
        apply_to="new_only",
    )


def default_steps(settings: Settings, follow_up_touches: list[int]) -> list[tuple[int, int]]:
    """The default campaign's steps as (step, calendar days after the previous one): the
    first email, then each saved follow-up up to the emails-per-lead limit."""
    steps = [(1, 0)]
    for touch in range(2, settings.max_touches + 1):
        if touch not in follow_up_touches:
            break
        steps.append((touch, settings.follow_up_gap_days))
    return steps
