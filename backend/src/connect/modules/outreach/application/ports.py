"""What the outreach use cases need from storage."""

import builtins
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from connect.modules.outreach.domain.agent import SalesAgent
from connect.modules.outreach.domain.booking import BookingHook, Meeting
from connect.modules.outreach.domain.brain import Fact, FactKind, Source
from connect.modules.outreach.domain.campaign import (
    Approval,
    Campaign,
    Enrolment,
    Step,
    TemplateVersion,
)
from connect.modules.outreach.domain.conversation import Autonomy, Classification, Review
from connect.modules.outreach.domain.crawl import Crawl, Profile
from connect.modules.outreach.domain.deliverability import DomainAuth, Health, Rates, SendingRules
from connect.modules.outreach.domain.experiments import ArmStats, Variant
from connect.modules.outreach.domain.groups import Group, SavedTemplate
from connect.modules.outreach.domain.imports import (
    FieldSource,
    ImportBatch,
    MappingProfile,
)
from connect.modules.outreach.domain.insights import StepStats
from connect.modules.outreach.domain.lead import Lead, LeadDetails, LeadStatus
from connect.modules.outreach.domain.mailbox import (
    ExtraMailbox,
    MailboxState,
    MailboxType,
    Provider,
)
from connect.modules.outreach.domain.orgs import Org, OrgKey
from connect.modules.outreach.domain.replies import Handoff, HandoffStatus, Reply
from connect.modules.outreach.domain.report import ReportRow, Totals
from connect.modules.outreach.domain.retry import Tries
from connect.modules.outreach.domain.sending import Send, SendStatus
from connect.modules.outreach.domain.template import EmailTemplate
from connect.modules.outreach.domain.tracking import Event
from connect.modules.outreach.domain.weekly import EmailStats, WeeklyReport, WeekNumbers


class AgentStore(Protocol):
    async def get(self, tenant_id: UUID) -> SalesAgent | None: ...

    async def save(self, agent: SalesAgent, *, now: datetime) -> None: ...

    async def running_tenants(self) -> list[UUID]:
        """Organizations whose Sam is switched on to send by itself."""
        ...

    async def summary_tenants(self) -> list[UUID]:
        """Organizations that asked for a summary email."""
        ...

    async def mark_summary_sent(self, tenant_id: UUID, day: date, *, now: datetime) -> None: ...

    async def report_tenants(self) -> list[UUID]:
        """Organizations that get the weekly report email."""
        ...


class LeadStore(Protocol):
    async def get(self, tenant_id: UUID, lead_id: UUID) -> Lead | None: ...

    async def known_emails(self, tenant_id: UUID, emails: list[str]) -> dict[str, LeadStatus]:
        """Which of these addresses the tenant already has, with each one's status."""
        ...

    async def add(self, leads: list[Lead]) -> None: ...

    async def set_status(
        self, tenant_id: UUID, lead_id: UUID, status: LeadStatus, *, now: datetime
    ) -> None: ...

    async def list(
        self,
        tenant_id: UUID,
        *,
        query: str,
        status: str | None,
        limit: int,
        offset: int,
        group_id: UUID | None = None,
        needs: bool = False,
    ) -> list[Lead]:
        """`needs` keeps only leads missing a first name or company, or with a guessed
        detail to check."""
        ...

    async def count(
        self,
        tenant_id: UUID,
        *,
        query: str,
        status: str | None,
        group_id: UUID | None = None,
        needs: bool = False,
    ) -> int: ...

    async def update(
        self,
        tenant_id: UUID,
        lead_id: UUID,
        details: LeadDetails,
        *,
        template_id: UUID | None,
        now: datetime,
    ) -> None: ...

    async def first_active(self, tenant_id: UUID) -> Lead | None: ...

    async def ids_for(self, tenant_id: UUID, emails: builtins.list[str]) -> builtins.list[UUID]:
        """The leads with exactly these addresses."""
        ...


class TemplateStore(Protocol):
    async def get(self, tenant_id: UUID) -> EmailTemplate | None:
        """The default email."""
        ...

    async def save(
        self, tenant_id: UUID, template: EmailTemplate, *, by: UUID, now: datetime
    ) -> None:
        """Change the default email, or make it when there is none."""
        ...

    async def all(self, tenant_id: UUID) -> list[SavedTemplate]: ...

    async def by_id(self, tenant_id: UUID, template_id: UUID) -> SavedTemplate | None: ...

    async def add(self, template: SavedTemplate) -> None: ...

    async def update(
        self,
        tenant_id: UUID,
        template_id: UUID,
        *,
        name: str,
        subject: str,
        body: str,
        now: datetime,
    ) -> None: ...

    async def remove(self, tenant_id: UUID, template_id: UUID) -> None: ...

    async def make_default(self, tenant_id: UUID, template_id: UUID) -> None: ...


class GroupStore(Protocol):
    async def all(self, tenant_id: UUID) -> list[Group]: ...

    async def by_id(self, tenant_id: UUID, group_id: UUID) -> Group | None: ...

    async def add(self, group: Group) -> None: ...

    async def update(
        self, tenant_id: UUID, group_id: UUID, *, name: str, template_id: UUID | None
    ) -> None: ...

    async def remove(self, tenant_id: UUID, group_id: UUID) -> None: ...

    async def add_members(
        self, tenant_id: UUID, group_id: UUID, lead_ids: list[UUID], *, now: datetime
    ) -> int:
        """Add leads of this organization. Returns how many were new to the group."""
        ...

    async def remove_members(
        self, tenant_id: UUID, group_id: UUID, lead_ids: list[UUID]
    ) -> int: ...

    async def templates_for(self, tenant_id: UUID, lead_ids: list[UUID]) -> dict[UUID, UUID]:
        """For each lead in a group that has an email, that email. The oldest such
        group wins."""
        ...

    async def groups_of(self, tenant_id: UUID, lead_ids: list[UUID]) -> dict[UUID, list[UUID]]: ...


class FollowUpStore(Protocol):
    async def all(self, tenant_id: UUID) -> dict[int, EmailTemplate]:
        """The follow-up emails, by step number (2 and up)."""
        ...

    async def save(
        self, tenant_id: UUID, touch: int, template: EmailTemplate, *, now: datetime
    ) -> None: ...

    async def delete(self, tenant_id: UUID, touch: int) -> None: ...


@dataclass(frozen=True, slots=True)
class StoredMailbox:
    """The mailbox row as saved. The secrets are encrypted; only the use cases that call
    Google open them."""

    tenant_id: UUID
    client_id: str
    client_secret_sealed: str
    refresh_token_sealed: str
    # The connected mailbox's address. Empty until someone signs in.
    address: str
    state: MailboxState
    # A hash of the one-time value in the sign-in link now out with Google, so a link
    # works once and only for the person it was made for.
    pending_hash: str
    pending_expires: datetime | None
    connected_at: datetime | None
    # Whether the person also approved reading replies.
    can_read: bool = False
    # Replies up to this time have been looked at.
    replies_checked_at: datetime | None = None
    provider: Provider = "google"
    mailbox_type: MailboxType = "own"
    # Who signed in. For a shared mailbox this differs from `address`, which is the
    # shared mailbox email goes out from.
    connected_user: str = ""
    # A personal Outlook.com or Hotmail account.
    personal: bool = False
    # Whether reading replies was asked for at the last sign-in.
    wants_read: bool = True
    # An extra mailbox (t_0066): its id, name and own sending details. None, empty and
    # None for the organization's first mailbox, which uses Settings for them.
    mailbox_id: UUID | None = None
    label: str = ""
    from_name: str = ""
    signature: str = ""
    daily_cap: int | None = None


class MailboxStore(Protocol):
    async def get(self, tenant_id: UUID) -> StoredMailbox | None: ...

    async def save_app(
        self, tenant_id: UUID, *, client_id: str, client_secret_sealed: str, now: datetime
    ) -> None:
        """Keep a client id and secret. This forgets any earlier sign-in."""
        ...

    async def begin_connect(
        self, tenant_id: UUID, *, pending_hash: str, expires: datetime, now: datetime
    ) -> None: ...

    async def clear_pending(self, tenant_id: UUID) -> None: ...

    async def begin_microsoft(
        self,
        tenant_id: UUID,
        *,
        mailbox_type: MailboxType,
        address: str,
        wants_read: bool,
        pending_hash: str,
        expires: datetime,
        now: datetime,
    ) -> None:
        """Start a Microsoft sign-in. A Google client saved but never signed in to is
        replaced; an earlier Microsoft sign-in is kept until the new one finishes."""
        ...

    async def complete_connect(
        self,
        tenant_id: UUID,
        *,
        refresh_token_sealed: str,
        address: str,
        can_read: bool,
        now: datetime,
        connected_user: str = "",
        personal: bool = False,
        state: MailboxState = "connected",
    ) -> None: ...

    async def save_refresh(self, tenant_id: UUID, refresh_token_sealed: str) -> None:
        """Keep the newer refresh token the provider handed out."""
        ...

    async def set_state(self, tenant_id: UUID, state: MailboxState, *, now: datetime) -> None: ...

    async def set_can_read(self, tenant_id: UUID, value: bool, *, now: datetime) -> None: ...

    async def set_replies_checked(self, tenant_id: UUID, at: datetime) -> None: ...

    async def readable_tenants(self) -> list[UUID]:
        """Organizations whose mailbox is connected and may be read for replies."""
        ...

    async def mark_needs_reconnect(self, tenant_id: UUID, *, now: datetime) -> None: ...

    async def delete(self, tenant_id: UUID) -> None: ...


class MailboxDirectory(Protocol):
    """The organization's extra mailboxes (t_0066). Each one's sign-in is kept through
    `store(mailbox_id)`, which works exactly like the first mailbox's `MailboxStore`."""

    async def list(self, tenant_id: UUID) -> builtins.list[ExtraMailbox]: ...

    async def get(self, tenant_id: UUID, mailbox_id: UUID) -> ExtraMailbox | None: ...

    async def add(self, mailbox: ExtraMailbox) -> None: ...

    async def update(
        self,
        tenant_id: UUID,
        mailbox_id: UUID,
        *,
        label: str,
        from_name: str,
        signature: str,
        daily_cap: int,
        now: datetime,
    ) -> None: ...

    async def remove(self, tenant_id: UUID, mailbox_id: UUID) -> None: ...

    def store(self, mailbox_id: UUID) -> MailboxStore:
        """One extra mailbox's sign-in. `get` returns None until a provider is chosen."""
        ...

    async def readable(self, tenant_id: UUID) -> builtins.list[UUID]:
        """Extra mailboxes that are connected and may be read for replies."""
        ...


class SendStore(Protocol):
    async def begin(self, send: Send) -> bool:
        """Save a send as `sending`. False when this lead already has a real first email,
        which is what stops a second copy."""
        ...

    async def finish(
        self,
        send_id: UUID,
        *,
        status: SendStatus,
        message_id: str,
        error: str,
        now: datetime,
        thread_id: str = "",
    ) -> None: ...

    async def real_between(self, tenant_id: UUID, start: datetime, end: datetime) -> int:
        """Real (not test) emails started in this window. One that is still `sending`,
        or `unknown`, counts, because it may have gone."""
        ...

    async def real_from(
        self, tenant_id: UUID, start: datetime, end: datetime, mailbox_id: UUID | None
    ) -> int:
        """As `real_between`, for one mailbox: None is the first mailbox (t_0066)."""
        ...

    async def unsent_leads(
        self,
        tenant_id: UUID,
        *,
        limit: int,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
        now: datetime | None = None,
    ) -> list[Lead]:
        """Contactable leads with no real first email yet, oldest first. Optionally only
        those in one group, or only these leads. A lead whose tries stopped is left out,
        and, when `now` is given, one whose failed first email still waits for its next
        try. Without `now` a lead waiting for its next try still counts as waiting."""
        ...

    async def count_unsent(
        self,
        tenant_id: UUID,
        *,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
        now: datetime | None = None,
    ) -> int: ...

    async def due_follow_ups(
        self,
        tenant_id: UUID,
        touch: int,
        *,
        sent_before: datetime,
        limit: int,
        now: datetime | None = None,
    ) -> list[Lead]:
        """Contactable leads whose previous email went out before `sent_before` and who
        have no email for this step yet, leaving out those waiting for a next try or
        whose tries stopped, as for `unsent_leads`."""
        ...

    async def count_due_follow_ups(
        self, tenant_id: UUID, touch: int, *, sent_before: datetime, now: datetime | None = None
    ) -> int: ...

    # Stuck sends

    async def mark_unknown(self, tenant_id: UUID, *, started_before: datetime) -> int:
        """Turn sends still `sending` that started before this time into `unknown`.
        Returns how many."""
        ...

    async def unknown(
        self, tenant_id: UUID, *, checked_before: datetime, limit: int
    ) -> builtins.list[Send]:
        """`unknown` sends not looked at since `checked_before` (or never), oldest first."""
        ...

    async def mark_checked(self, send_id: UUID, *, now: datetime) -> None:
        """The Sent folder was looked at and could not settle it: look again later."""
        ...

    async def resolve(
        self,
        send_id: UUID,
        *,
        status: SendStatus,
        message_id: str,
        thread_id: str,
        error: str,
        finished_at: datetime,
    ) -> bool:
        """Settle an `unknown` send as `sent` or `failed`. False, and nothing changed, when
        it is no longer `unknown`."""
        ...

    # Failed tries

    async def tries(self, tenant_id: UUID, lead_id: UUID, touch: int) -> Tries | None: ...

    async def save_tries(self, tries: Tries, *, now: datetime) -> None: ...

    async def stopped_reasons(
        self, tenant_id: UUID, lead_ids: builtins.list[UUID]
    ) -> dict[UUID, str]:
        """For each of these leads that Sam stopped trying, why."""
        ...

    async def recent(self, tenant_id: UUID, *, limit: int) -> list[Send]: ...

    async def get(self, tenant_id: UUID, send_id: UUID) -> Send | None: ...

    async def by_thread(self, tenant_id: UUID, thread_id: str) -> Send | None:
        """The email to a lead sent in this conversation, if it was one of ours. It may be
        a test email; `is_test` says so."""
        ...

    async def has_message(self, tenant_id: UUID, message_id: str) -> bool:
        """Whether Sam sent the mail provider's message with this id."""
        ...

    async def first_sent_at(self, tenant_id: UUID) -> datetime | None:
        """When the first email went out, test emails included, or None if none has."""
        ...


class ReplyStore(Protocol):
    async def add(self, reply: Reply) -> bool:
        """Save a reply. False when this message is already saved."""
        ...

    async def list(self, tenant_id: UUID, *, kind: str | None, limit: int) -> list[Reply]: ...


class HandoffStore(Protocol):
    async def add(self, handoff: Handoff) -> None: ...

    async def get(self, tenant_id: UUID, handoff_id: UUID) -> Handoff | None: ...

    async def list(
        self, tenant_id: UUID, *, include_returned: bool, limit: int
    ) -> list[Handoff]: ...

    async def has_open(self, tenant_id: UUID, lead_id: UUID) -> bool: ...

    async def open_for(self, tenant_id: UUID, lead_id: UUID) -> Handoff | None: ...

    async def waiting(self, tenant_id: UUID, *, created_before: datetime) -> builtins.list[Handoff]:
        """New hot leads nobody has answered or been reminded about."""
        ...

    async def set_team_replied(self, tenant_id: UUID, handoff_id: UUID, at: datetime) -> None: ...

    async def set_reminded(self, tenant_id: UUID, handoff_id: UUID, at: datetime) -> None: ...

    async def set_notified(self, tenant_id: UUID, handoff_id: UUID, at: datetime) -> None: ...

    async def update(
        self,
        tenant_id: UUID,
        handoff_id: UUID,
        *,
        status: HandoffStatus,
        meeting_at: datetime | None,
        now: datetime,
    ) -> None: ...


class EventStore(Protocol):
    async def add(self, event: Event) -> None: ...


class ReportStore(Protocol):
    async def contacts(
        self,
        tenant_id: UUID,
        *,
        query: str,
        since: datetime | None,
        until: datetime | None,
        include_test: bool,
        include_scanners: bool,
        limit: int,
        offset: int,
    ) -> list[ReportRow]: ...

    async def count_contacts(
        self,
        tenant_id: UUID,
        *,
        query: str,
        since: datetime | None,
        until: datetime | None,
        include_test: bool,
    ) -> int: ...

    async def totals(
        self,
        tenant_id: UUID,
        start: datetime,
        end: datetime,
        *,
        include_scanners: bool,
        include_test: bool = False,
    ) -> Totals: ...

    async def week(
        self, tenant_id: UUID, start: datetime, end: datetime
    ) -> tuple[WeekNumbers, builtins.list[EmailStats], dict[str, int]]:
        """A week's numbers, each email's results, and replies by kind. Mail scanners
        are left out."""
        ...


class ArchiveStore(Protocol):
    """Weekly reports, kept."""

    async def add(self, report: WeeklyReport, *, now: datetime) -> bool:
        """False when that week's report already exists."""
        ...

    async def get(self, tenant_id: UUID, report_id: UUID) -> WeeklyReport | None: ...

    async def for_week(self, tenant_id: UUID, start: date) -> WeeklyReport | None: ...

    async def recent(self, tenant_id: UUID, *, limit: int) -> builtins.list[WeeklyReport]: ...

    async def mark_emailed(self, tenant_id: UUID, report_id: UUID, at: datetime) -> None: ...


class BrainStore(Protocol):
    async def facts(self, tenant_id: UUID) -> list[Fact]: ...

    async def get(self, tenant_id: UUID, fact_id: UUID) -> Fact | None: ...

    async def add_facts(self, facts: list[Fact]) -> None: ...

    async def update_fact(
        self,
        tenant_id: UUID,
        fact_id: UUID,
        *,
        kind: FactKind,
        text: str,
        pinned: bool,
        now: datetime,
    ) -> None: ...

    async def delete_fact(self, tenant_id: UUID, fact_id: UUID) -> None: ...

    async def sources(self, tenant_id: UUID) -> list[Source]: ...

    async def add_source(self, source: Source) -> None: ...

    async def delete_source(self, tenant_id: UUID, source_id: UUID) -> None:
        """Remove the source and every fact learned from it."""
        ...


class StyleStore(Protocol):
    async def get(self, tenant_id: UUID) -> str: ...

    async def save(self, tenant_id: UUID, rules: str, *, now: datetime) -> None: ...


class UsageStore(Protocol):
    async def use(self, tenant_id: UUID, period: str, kind: str, limit: int) -> bool:
        """Count one use. False, counting nothing, when `limit` is already reached."""
        ...

    async def count(self, tenant_id: UUID, period: str, kind: str) -> int: ...

    async def refund(self, tenant_id: UUID, period: str, kind: str) -> None:
        """Give back one use, for a call that failed through no fault of the customer."""
        ...


class CrawlStore(Protocol):
    async def add(self, crawl: Crawl) -> None: ...

    async def get(self, tenant_id: UUID, crawl_id: UUID) -> Crawl | None: ...

    async def active(self, tenant_id: UUID) -> Crawl | None:
        """A read that is queued or running, if any."""
        ...

    async def claim(self, tenant_id: UUID, crawl_id: UUID, *, now: datetime) -> bool:
        """Move a queued read to running. False if someone else already did."""
        ...

    async def progress(
        self, tenant_id: UUID, crawl_id: UUID, *, pages_found: int, pages_read: int
    ) -> None: ...

    async def heartbeat(self, tenant_id: UUID, crawl_id: UUID, *, now: datetime) -> None:
        """Say the read is still working."""
        ...

    async def finish(
        self,
        tenant_id: UUID,
        crawl_id: UUID,
        *,
        status: str,
        facts_added: int,
        error: str,
        now: datetime,
    ) -> None: ...

    async def recent(self, tenant_id: UUID, *, limit: int) -> builtins.list[Crawl]: ...


class PageStore(Protocol):
    async def hash_of(self, tenant_id: UUID, url: str) -> str | None: ...

    async def clear(self, tenant_id: UUID) -> None:
        """Forget which pages were read, so the next read learns them all again."""
        ...

    async def save(
        self, tenant_id: UUID, url: str, *, digest: str, title: str, now: datetime
    ) -> None: ...


class ProfileStore(Protocol):
    async def get(self, tenant_id: UUID) -> Profile | None: ...

    async def save(
        self, tenant_id: UUID, profile: Profile, *, source_url: str, now: datetime
    ) -> None: ...


class Notifier(Protocol):
    def email(self, *, tenant_id: UUID, to: str, subject: str, body: str) -> None:
        """Queue a notice email from Connect Answer's own address."""
        ...


class WriterError(Exception):
    """The model could not answer. `str(error)` is a sentence for the customer."""


class Writer(Protocol):
    def complete(self, *, system: str, user: str) -> str:
        """One answer from a language model that can call no tools."""
        ...


class Secrets(Protocol):
    """Encrypts what we store, and signs the links we hand out."""

    def encrypt(self, plain: str) -> str: ...

    def decrypt(self, sealed: str) -> str: ...

    def sign(self, purpose: str, message: str) -> str: ...

    def verify(self, purpose: str, message: str, signature: str) -> bool: ...


# Campaigns (t_0063)


@dataclass(frozen=True, slots=True)
class CampaignCounts:
    """How many people a campaign has in each state."""

    by_state: dict[str, int]

    def of(self, *states: str) -> int:
        return sum(self.by_state.get(state, 0) for state in states)


class CampaignStore(Protocol):
    # Campaigns

    async def list(self, tenant_id: UUID) -> builtins.list[Campaign]: ...

    async def get(self, tenant_id: UUID, campaign_id: UUID) -> Campaign | None: ...

    async def add(self, campaign: Campaign) -> None: ...

    async def save(self, campaign: Campaign) -> None:
        """Write every field of an existing campaign."""
        ...

    async def live(self, tenant_id: UUID) -> builtins.list[Campaign]: ...

    async def live_tenants(self) -> builtins.list[UUID]:
        """Organizations (in this database) with at least one live campaign."""
        ...

    # Steps and template versions

    async def steps(
        self, tenant_id: UUID, campaign_id: UUID, version: int
    ) -> builtins.list[Step]: ...

    async def set_steps(
        self, tenant_id: UUID, campaign_id: UUID, version: int, steps: builtins.list[Step]
    ) -> None:
        """Replace the steps of one campaign version."""
        ...

    async def add_template(self, template: TemplateVersion) -> None: ...

    async def template(
        self, tenant_id: UUID, template_key: UUID, version: int
    ) -> TemplateVersion | None: ...

    async def latest_template(
        self, tenant_id: UUID, template_key: UUID
    ) -> TemplateVersion | None: ...

    # Enrolments

    async def add_enrolments(self, enrolments: builtins.list[Enrolment]) -> int:
        """Add people to a campaign. Someone already in it is skipped. Returns how many
        were added."""
        ...

    async def enrolments(
        self,
        tenant_id: UUID,
        campaign_id: UUID,
        *,
        states: tuple[str, ...] | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> builtins.list[Enrolment]:
        """In start order, with each person's address, name and company filled in."""
        ...

    async def counts(self, tenant_id: UUID, campaign_id: UUID) -> CampaignCounts: ...

    async def update_enrolment(
        self, tenant_id: UUID, enrolment_id: UUID, *, now: datetime, **changes: object
    ) -> bool:
        """Change an enrolment. Moving into an active state is refused (False) when the
        person is already active in another campaign."""
        ...

    async def move(
        self,
        tenant_id: UUID,
        campaign_id: UUID,
        *,
        from_states: tuple[str, ...],
        to_state: str,
        now: datetime,
        next_due: date | None = None,
        version: int | None = None,
    ) -> int:
        """Move everyone in these states to another. Into an active state, a person active
        in another campaign is left where they are. Returns how many moved."""
        ...

    async def active_elsewhere(
        self, tenant_id: UUID, lead_ids: builtins.list[UUID], *, campaign_id: UUID | None
    ) -> dict[UUID, str]:
        """For each of these people active in a campaign other than this one, its name."""
        ...

    async def emailed_by_default(self, tenant_id: UUID, lead_ids: builtins.list[UUID]) -> set[UUID]:
        """Which of these people Sam's main sequence already sent a real email to."""
        ...

    async def replied_since(self, tenant_id: UUID, lead_id: UUID, since: datetime) -> bool:
        """Whether this person sent a real reply (not an out-of-office) since then."""
        ...

    async def settle_replies(self, tenant_id: UUID, campaign_id: UUID, *, now: datetime) -> int:
        """Stop everyone still running in this campaign who replied (a real reply, not
        an out-of-office) or may no longer be emailed (unsubscribed, bounced, do not
        contact). Returns how many stopped."""
        ...

    async def sent_between(
        self, tenant_id: UUID, campaign_id: UUID, start: datetime, end: datetime
    ) -> tuple[int, int]:
        """This campaign's real emails started in the window that went or may have gone:
        (first emails, all emails)."""
        ...

    async def leads_by_email(self, tenant_id: UUID, emails: builtins.list[str]) -> dict[str, Lead]:
        """The organization's leads with these addresses, by address."""
        ...

    async def campaign_lead_ids(self, tenant_id: UUID) -> set[UUID]:
        """Everyone in any campaign, in any state."""
        ...

    async def enrolments_of(
        self, tenant_id: UUID, lead_ids: builtins.list[UUID]
    ) -> builtins.list[Enrolment]:
        """Every enrolment of these people, in any campaign and state (t_0064)."""
        ...

    async def first_send(self, tenant_id: UUID, enrolment_id: UUID) -> Send | None:
        """An enrolment's first email that went, so follow-ups can go under it
        (t_0065). None when it has none."""
        ...

    async def emailed(self, tenant_id: UUID, lead_ids: builtins.list[UUID]) -> set[UUID]:
        """Which of these people Sam sent a real email that went or may have gone, by any
        sequence (t_0064)."""
        ...

    # Approvals

    async def approvals(self, tenant_id: UUID, campaign_id: UUID) -> builtins.list[Approval]: ...

    async def add_approval(self, approval: Approval) -> None: ...

    async def reopen(
        self, tenant_id: UUID, campaign_id: UUID, checkpoints: tuple[str, ...]
    ) -> None:
        """Remove the approvals of these checkpoints."""
        ...


# Living lists (t_0064)


class OrgStore(Protocol):
    async def find(self, tenant_id: UUID, keys: builtins.list[OrgKey]) -> dict[str, Org]:
        """The organizations with these keys, by `OrgKey.key`."""
        ...

    async def add(self, orgs: builtins.list[Org]) -> None:
        """Add organizations. One that already exists (same key) is left as it is."""
        ...

    async def get(self, tenant_id: UUID, org_id: UUID) -> Org | None: ...

    async def by_ids(self, tenant_id: UUID, org_ids: builtins.list[UUID]) -> dict[UUID, Org]: ...

    async def list(
        self, tenant_id: UUID, *, query: str, limit: int, offset: int
    ) -> builtins.list[Org]:
        """Organizations with how many people Sam has at each, most people first."""
        ...

    async def count(self, tenant_id: UUID, *, query: str) -> int: ...

    async def people(self, tenant_id: UUID, org_id: UUID, *, limit: int) -> builtins.list[Lead]: ...

    async def set_do_not_contact(
        self, tenant_id: UUID, org_id: UUID, stop: bool, *, now: datetime
    ) -> None: ...

    async def blocked_domains(self, tenant_id: UUID) -> set[str]: ...

    async def block_domain(
        self, tenant_id: UUID, domain: str, *, by: UUID | None, now: datetime
    ) -> None: ...

    async def unblock_domain(self, tenant_id: UUID, domain: str) -> None: ...

    async def link(self, tenant_id: UUID, links: dict[UUID, UUID], *, now: datetime) -> None:
        """Set each lead's organization."""
        ...


class ImportStore(Protocol):
    async def add_batch(self, batch: ImportBatch) -> None: ...

    async def save_batch(self, batch: ImportBatch) -> None:
        """Write every field of an existing batch."""
        ...

    async def batch(self, tenant_id: UUID, batch_id: UUID) -> ImportBatch | None: ...

    async def batches(
        self, tenant_id: UUID, *, limit: int, offset: int = 0
    ) -> builtins.list[ImportBatch]:
        """Newest first, without their comparison (`diff` is empty)."""
        ...

    async def previous(
        self, tenant_id: UUID, *, source_name: str, signature: str
    ) -> ImportBatch | None:
        """The latest applied batch from the same source: the same source name when there
        is one, else the same header signature."""
        ...

    async def leads_of(self, tenant_id: UUID, batch_id: UUID) -> builtins.list[Lead]:
        """The people a batch gave details for."""
        ...

    async def add_sources(
        self, tenant_id: UUID, sources: builtins.list[FieldSource], *, now: datetime
    ) -> None: ...

    async def sources(self, tenant_id: UUID, lead_id: UUID) -> builtins.list[FieldSource]: ...

    async def profile(self, tenant_id: UUID, name: str) -> MappingProfile | None: ...

    async def profile_by_signature(self, tenant_id: UUID, signature: str) -> MappingProfile | None:
        """The most recently used profile with this header signature."""
        ...

    async def profiles(self, tenant_id: UUID) -> builtins.list[MappingProfile]: ...

    async def save_profile(self, profile: MappingProfile) -> MappingProfile:
        """Add a profile, or replace the one with the same name. Returns the saved one."""
        ...

    async def leads_by_name(
        self, tenant_id: UUID, keys: builtins.list[str]
    ) -> dict[str, builtins.list[Lead]]:
        """Leads by `orgs.person_key` of their first and last name."""
        ...

    async def update_lead(
        self, tenant_id: UUID, lead_id: UUID, changes: dict[str, str], *, now: datetime
    ) -> None:
        """Change a lead's details (never its status). Only `IMPORTED_DETAILS` fields."""
        ...


class DomainCheck(Protocol):
    """Whether a domain accepts email (an MX record, or an address record to fall back
    on). None when it could not be told, which never holds anyone."""

    def accepts_mail(self, domain: str) -> bool | None: ...


class DomainCheckStore(Protocol):
    async def get(self, tenant_id: UUID, domain: str, day: date) -> bool | None: ...

    async def save(self, tenant_id: UUID, domain: str, day: date, accepts: bool) -> None: ...


# Scale and agencies (t_0066)


class TxtLookup(Protocol):
    """DNS TXT records of a name. None when they could not be looked up just now; an
    empty list when the name has none."""

    def txt(self, name: str) -> list[str] | None: ...


class BookingSecrets(Protocol):
    """Each organization's booking-webhook secret, in the platform's secret store. Never
    in a tenant table. Calls may block; the use case runs them in a worker thread."""

    def get(self, tenant_id: UUID) -> str | None: ...

    def put(self, tenant_id: UUID, secret: str) -> None: ...


class ScaleStore(Protocol):
    # Mailbox health
    async def health(self, tenant_id: UUID) -> dict[str, Health]:
        """By mailbox key (`default` or the extra mailbox's id)."""
        ...

    async def pause_mailbox(
        self, tenant_id: UUID, key: str, *, reason: str, now: datetime
    ) -> None: ...

    async def clear_mailbox(
        self, tenant_id: UUID, key: str, *, by: UUID | None, now: datetime
    ) -> None: ...

    async def rates(self, tenant_id: UUID, mailbox_id: UUID | None, *, since: datetime) -> Rates:
        """Real emails sent from this mailbox since then, and the bounces, complaints and
        unsubscribes that followed them."""
        ...

    # Sending domains
    async def domain_auth(self, tenant_id: UUID, domain: str, day: date) -> DomainAuth | None: ...

    async def save_domain_auth(
        self, tenant_id: UUID, domain: str, day: date, auth: DomainAuth
    ) -> None: ...

    # Rules
    async def rules(self, tenant_id: UUID) -> SendingRules: ...

    async def save_rules(
        self, tenant_id: UUID, rules: SendingRules, *, by: UUID | None, now: datetime
    ) -> None: ...

    # Booking
    async def hook(self, tenant_id: UUID) -> BookingHook | None: ...

    async def save_hook(self, tenant_id: UUID, *, by: UUID | None, now: datetime) -> None: ...

    async def add_meeting(self, meeting: Meeting) -> bool:
        """False when this booking tool event was recorded before."""
        ...

    async def meetings(self, tenant_id: UUID, lead_ids: builtins.list[UUID]) -> set[UUID]:
        """Which of these leads have a confirmed meeting."""
        ...

    # Experiments
    async def variants(
        self, tenant_id: UUID, campaign_id: UUID, version: int
    ) -> dict[int, Variant]: ...

    async def set_variant(self, variant: Variant) -> None: ...

    async def delete_variant(
        self, tenant_id: UUID, campaign_id: UUID, version: int, position: int
    ) -> None: ...

    async def arm_stats(self, tenant_id: UUID, campaign_id: UUID) -> builtins.list[ArmStats]:
        """Per step and version (A or B): real sends, replies, positive replies and
        meetings. Each reply and meeting counts for the last email before it."""
        ...

    # The agency overview
    async def needs_person(self, tenant_id: UUID) -> int:
        """Hot leads nobody has taken and replies Sam is waiting on a person for."""
        ...


# Conversations (t_0065)


class ReplyClassifier(Protocol):
    async def classify(
        self, tenant_id: UUID, *, subject: str, text: str, from_address: str, today: date
    ) -> Classification | None:
        """What a reply means, checked strictly. None when there is no AI, this month's
        allowance is used, the model could not answer, or its answer was refused: the
        reply is then handled by today's rules."""
        ...


class ConversationStore(Protocol):
    async def add_review(self, review: Review) -> bool:
        """Save what Sam made of a reply. False when that reply already has one."""
        ...

    async def review(self, tenant_id: UUID, review_id: UUID) -> Review | None: ...

    async def reviews(
        self, tenant_id: UUID, *, states: tuple[str, ...] | None, limit: int
    ) -> builtins.list[Review]:
        """Newest first, with the lead and the reply filled in."""
        ...

    async def reviews_for(
        self, tenant_id: UUID, reply_ids: builtins.list[UUID]
    ) -> dict[UUID, Review]: ...

    async def update_review(
        self, tenant_id: UUID, review_id: UUID, *, now: datetime, **changes: object
    ) -> None: ...

    async def agreement(self, tenant_id: UUID) -> dict[str, tuple[int, int]]:
        """Per kind: (compared, agreed) over AI classifications made in Shadow that a
        person has checked."""
        ...

    async def levels(self, tenant_id: UUID) -> dict[str, Autonomy]:
        """The level of each kind someone changed. A kind not listed is in Shadow."""
        ...

    async def set_level(
        self, tenant_id: UUID, kind: str, level: Autonomy, *, by: UUID | None, now: datetime
    ) -> None: ...

    async def complained(self, tenant_id: UUID, lead_id: UUID) -> bool:
        """Whether this person ever complained, by today's rules or Sam's reading."""
        ...

    async def reply_thread(self, tenant_id: UUID, reply_id: UUID) -> tuple[str, str, str]:
        """A reply's conversation id at the provider, its own `Message-ID`, and its
        subject; empty strings when it is not known."""
        ...

    async def answers_sent(self, tenant_id: UUID, lead_id: UUID) -> int:
        """How many answers Sam sent this person (sends numbered from `ANSWER_TOUCH`)."""
        ...

    async def set_handoff_summary(
        self, tenant_id: UUID, handoff_id: UUID, summary: str
    ) -> None: ...

    async def campaign_steps(
        self, tenant_id: UUID, campaign_id: UUID, *, booking_url: str
    ) -> builtins.list[StepStats]:
        """Per step of a campaign: sends, replies, positive replies, booking-link clicks
        and opens (signals). Test emails and likely scanners are left out."""
        ...


class Conversations(Protocol):
    async def handle(self, reply: Reply, *, snippet: str) -> None:
        """Sam's own reading of a new reply, after today's rules have acted on it. Never
        raises: trouble is logged and the reply stays as the rules left it."""
        ...


class FactRecall(Protocol):
    """The Brain facts nearest a question, by vector search (final parity). None in the
    desk keeps the word-overlap choice."""

    async def rank(
        self, tenant_id: UUID, query: str, facts: list[Fact], limit: int
    ) -> list[Fact]: ...
