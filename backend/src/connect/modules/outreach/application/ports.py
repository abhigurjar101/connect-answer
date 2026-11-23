"""What the outreach use cases need from storage."""

import builtins
from dataclasses import dataclass
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from connect.modules.outreach.domain.agent import SalesAgent
from connect.modules.outreach.domain.brain import Fact, FactKind, Source
from connect.modules.outreach.domain.crawl import Crawl, Profile
from connect.modules.outreach.domain.groups import Group, SavedTemplate
from connect.modules.outreach.domain.lead import Lead, LeadDetails, LeadStatus
from connect.modules.outreach.domain.mailbox import MailboxState, MailboxType, Provider
from connect.modules.outreach.domain.replies import Handoff, HandoffStatus, Reply
from connect.modules.outreach.domain.report import ReportRow, Totals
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
        """Real (not test) emails started in this window. One that is still `sending`
        counts, because it may have gone."""
        ...

    async def unsent_leads(
        self,
        tenant_id: UUID,
        *,
        limit: int,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
    ) -> list[Lead]:
        """Contactable leads with no real first email yet, oldest first. Optionally only
        those in one group, or only these leads."""
        ...

    async def count_unsent(
        self,
        tenant_id: UUID,
        *,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
    ) -> int: ...

    async def due_follow_ups(
        self, tenant_id: UUID, touch: int, *, sent_before: datetime, limit: int
    ) -> list[Lead]:
        """Contactable leads whose previous email went out before `sent_before` and who
        have no email for this step yet."""
        ...

    async def count_due_follow_ups(
        self, tenant_id: UUID, touch: int, *, sent_before: datetime
    ) -> int: ...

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
