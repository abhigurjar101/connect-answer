"""In-memory ports for outreach tests."""

import builtins
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from urllib.parse import parse_qs, urlparse
from uuid import UUID, uuid4

from connect.integrations.ports import (
    GoogleConnection,
    InboxMessage,
    MailboxAuthError,
    MicrosoftConnection,
    PageError,
    PageText,
    SentMail,
)
from connect.modules.outreach.application.brain import BrainDesk
from connect.modules.outreach.application.crawler import CrawlDesk
from connect.modules.outreach.application.desk import Actor, SalesDesk
from connect.modules.outreach.application.hot import HotLeads
from connect.modules.outreach.application.mailbox import MailboxDesk
from connect.modules.outreach.application.ports import StoredMailbox, WriterError
from connect.modules.outreach.application.replies import ReplyDesk
from connect.modules.outreach.application.report import ReportDesk, SummaryDesk, WeeklyDesk
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.application.tracking import TrackingDesk
from connect.modules.outreach.application.unsubscribe import UnsubscribeDesk
from connect.modules.outreach.domain.agent import SalesAgent
from connect.modules.outreach.domain.brain import Fact, FactKind, Source
from connect.modules.outreach.domain.crawl import Crawl, Profile
from connect.modules.outreach.domain.groups import Group, SavedTemplate
from connect.modules.outreach.domain.lead import Lead, LeadDetails, LeadStatus
from connect.modules.outreach.domain.mailbox import MailboxState, MailboxType
from connect.modules.outreach.domain.replies import Handoff, HandoffStatus, Reply
from connect.modules.outreach.domain.report import ReportRow, Totals
from connect.modules.outreach.domain.sending import Send, SendStatus
from connect.modules.outreach.domain.template import EmailTemplate
from connect.modules.outreach.domain.tracking import Event
from connect.modules.outreach.domain.weekly import EmailStats, WeeklyReport, WeekNumbers
from connect.modules.outreach.infrastructure.files import read_table
from connect.platform.security.secrets import SecretBox, generate_key

NOW = datetime(2026, 11, 17, 15, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
OWNER = Actor(user_id=UUID("33333333-3333-4333-8333-333333333333"), administrator=True)
MEMBER = Actor(user_id=UUID("44444444-4444-4444-8444-444444444444"), administrator=False)

API = "https://api.example.test"
CLIENT_ID = "123-abc.apps.googleusercontent.com"
CLIENT_SECRET = "GOCSPX-test-client-secret"


class MemoryAgents:
    def __init__(self) -> None:
        self.rows: dict[UUID, SalesAgent] = {}

    async def get(self, tenant_id: UUID) -> SalesAgent | None:
        return self.rows.get(tenant_id)

    async def save(self, agent: SalesAgent, *, now: datetime) -> None:
        self.rows[agent.tenant_id] = agent

    async def summary_tenants(self) -> list[UUID]:
        return [
            tenant_id for tenant_id, agent in self.rows.items() if agent.settings.summary != "off"
        ]

    async def mark_summary_sent(self, tenant_id: UUID, day: date, *, now: datetime) -> None:
        agent = self.rows[tenant_id]
        self.rows[tenant_id] = replace(agent, settings=replace(agent.settings, summary_sent_on=day))

    async def report_tenants(self) -> list[UUID]:
        return [
            tenant_id
            for tenant_id, agent in self.rows.items()
            if agent.settings.weekly_report and agent.settings.report_emails
        ]

    async def running_tenants(self) -> list[UUID]:
        return [
            tenant_id
            for tenant_id, agent in self.rows.items()
            if agent.settings.running and agent.settings.mode == "automatic"
        ]


class MemoryLeads:
    def __init__(self) -> None:
        self.rows: dict[UUID, Lead] = {}

    async def get(self, tenant_id: UUID, lead_id: UUID) -> Lead | None:
        lead = self.rows.get(lead_id)
        return lead if lead is not None and lead.tenant_id == tenant_id else None

    async def known_emails(self, tenant_id: UUID, emails: list[str]) -> dict[str, LeadStatus]:
        wanted = set(emails)
        return {
            lead.email: lead.status
            for lead in self.rows.values()
            if lead.tenant_id == tenant_id and lead.email in wanted
        }

    async def add(self, leads: list[Lead]) -> None:
        for lead in leads:
            self.rows[lead.id] = lead

    async def set_status(
        self, tenant_id: UUID, lead_id: UUID, status: LeadStatus, *, now: datetime
    ) -> None:
        lead = await self.get(tenant_id, lead_id)
        if lead is not None:
            self.rows[lead_id] = replace(lead, status=status)

    groups: MemoryGroups | None = None

    def _matching(
        self,
        tenant_id: UUID,
        query: str,
        status: str | None,
        group_id: UUID | None = None,
        needs: bool = False,
    ) -> list[Lead]:
        text = query.lower()
        members = (
            None
            if group_id is None or self.groups is None
            else set(self.groups.members.get(group_id, []))
        )
        return [
            lead
            for lead in self.rows.values()
            if lead.tenant_id == tenant_id
            and (status is None or lead.status == status)
            and (members is None or lead.id in members)
            and (not needs or not lead.first_name or not lead.company or bool(lead.guessed))
            and (
                not text
                or text in f"{lead.email} {lead.first_name} {lead.last_name} {lead.company}".lower()
            )
        ]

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
        return self._matching(tenant_id, query, status, group_id, needs)[offset : offset + limit]

    async def count(
        self,
        tenant_id: UUID,
        *,
        query: str,
        status: str | None,
        group_id: UUID | None = None,
        needs: bool = False,
    ) -> int:
        return len(self._matching(tenant_id, query, status, group_id, needs))

    async def update(
        self,
        tenant_id: UUID,
        lead_id: UUID,
        details: LeadDetails,
        *,
        template_id: UUID | None,
        now: datetime,
    ) -> None:
        lead = self.rows[lead_id]
        self.rows[lead_id] = replace(
            lead,
            first_name=details.first_name,
            last_name=details.last_name,
            company=details.company,
            title=details.title,
            phone=details.phone,
            website=details.website,
            city=details.city,
            industry=details.industry,
            notes=details.notes,
            guessed=details.guessed,
            template_id=template_id,
        )

    async def ids_for(self, tenant_id: UUID, emails: builtins.list[str]) -> builtins.list[UUID]:
        return [
            lead.id
            for lead in self.rows.values()
            if lead.tenant_id == tenant_id and lead.email in emails
        ]

    async def first_active(self, tenant_id: UUID) -> Lead | None:
        return next(iter(self._matching(tenant_id, "", "active")), None)


class MemoryTemplates:
    def __init__(self) -> None:
        self.saved: dict[UUID, SavedTemplate] = {}

    def _default(self, tenant_id: UUID) -> SavedTemplate | None:
        return next(
            (
                item
                for item in self.saved.values()
                if item.tenant_id == tenant_id and item.is_default
            ),
            None,
        )

    async def get(self, tenant_id: UUID) -> EmailTemplate | None:
        found = self._default(tenant_id)
        return None if found is None else EmailTemplate(subject=found.subject, body=found.body)

    async def save(
        self, tenant_id: UUID, template: EmailTemplate, *, by: UUID, now: datetime
    ) -> None:
        found = self._default(tenant_id)
        if found is not None:
            self.saved[found.id] = replace(found, subject=template.subject, body=template.body)
            return
        await self.add(
            SavedTemplate(
                id=uuid4(),
                tenant_id=tenant_id,
                name="Main email",
                subject=template.subject,
                body=template.body,
                is_default=True,
                created_at=now,
                updated_at=now,
            )
        )

    async def all(self, tenant_id: UUID) -> list[SavedTemplate]:
        found = [item for item in self.saved.values() if item.tenant_id == tenant_id]
        return sorted(found, key=lambda item: (not item.is_default, item.created_at))

    async def by_id(self, tenant_id: UUID, template_id: UUID) -> SavedTemplate | None:
        found = self.saved.get(template_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add(self, template: SavedTemplate) -> None:
        self.saved[template.id] = template

    async def update(
        self,
        tenant_id: UUID,
        template_id: UUID,
        *,
        name: str,
        subject: str,
        body: str,
        now: datetime,
    ) -> None:
        self.saved[template_id] = replace(
            self.saved[template_id], name=name, subject=subject, body=body, updated_at=now
        )

    async def remove(self, tenant_id: UUID, template_id: UUID) -> None:
        self.saved.pop(template_id, None)

    async def make_default(self, tenant_id: UUID, template_id: UUID) -> None:
        for key, item in list(self.saved.items()):
            if item.tenant_id == tenant_id:
                self.saved[key] = replace(item, is_default=key == template_id)


class MemoryGroups:
    def __init__(self, templates: MemoryTemplates) -> None:
        self.rows: dict[UUID, Group] = {}
        self.members: dict[UUID, list[UUID]] = {}
        self._templates = templates

    async def all(self, tenant_id: UUID) -> list[Group]:
        return [
            replace(item, size=len(self.members.get(item.id, [])))
            for item in sorted(self.rows.values(), key=lambda item: item.created_at)
            if item.tenant_id == tenant_id
        ]

    async def by_id(self, tenant_id: UUID, group_id: UUID) -> Group | None:
        found = self.rows.get(group_id)
        if found is None or found.tenant_id != tenant_id:
            return None
        template = found.template_id
        if template is not None and template not in self._templates.saved:
            template = None
        return replace(found, template_id=template, size=len(self.members.get(group_id, [])))

    async def add(self, group: Group) -> None:
        self.rows[group.id] = group
        self.members[group.id] = []

    async def update(
        self, tenant_id: UUID, group_id: UUID, *, name: str, template_id: UUID | None
    ) -> None:
        self.rows[group_id] = replace(self.rows[group_id], name=name, template_id=template_id)

    async def remove(self, tenant_id: UUID, group_id: UUID) -> None:
        self.rows.pop(group_id, None)
        self.members.pop(group_id, None)

    async def add_members(
        self, tenant_id: UUID, group_id: UUID, lead_ids: list[UUID], *, now: datetime
    ) -> int:
        current = self.members.setdefault(group_id, [])
        added = [lead for lead in lead_ids if lead not in current]
        current.extend(added)
        return len(added)

    async def remove_members(self, tenant_id: UUID, group_id: UUID, lead_ids: list[UUID]) -> int:
        current = self.members.get(group_id, [])
        gone = [lead for lead in current if lead in lead_ids]
        self.members[group_id] = [lead for lead in current if lead not in lead_ids]
        return len(gone)

    async def templates_for(self, tenant_id: UUID, lead_ids: list[UUID]) -> dict[UUID, UUID]:
        found: dict[UUID, UUID] = {}
        for group in sorted(self.rows.values(), key=lambda item: item.created_at):
            if group.tenant_id != tenant_id or group.template_id is None:
                continue
            if group.template_id not in self._templates.saved:
                continue
            for lead in self.members.get(group.id, []):
                if lead in lead_ids and lead not in found:
                    found[lead] = group.template_id
        return found

    async def groups_of(self, tenant_id: UUID, lead_ids: list[UUID]) -> dict[UUID, list[UUID]]:
        found: dict[UUID, list[UUID]] = {}
        for group_id, members in self.members.items():
            for lead in members:
                if lead in lead_ids:
                    found.setdefault(lead, []).append(group_id)
        return found


class MemoryFollowUps:
    def __init__(self) -> None:
        self.rows: dict[tuple[UUID, int], EmailTemplate] = {}

    async def all(self, tenant_id: UUID) -> dict[int, EmailTemplate]:
        return {touch: value for (tenant, touch), value in self.rows.items() if tenant == tenant_id}

    async def save(
        self, tenant_id: UUID, touch: int, template: EmailTemplate, *, now: datetime
    ) -> None:
        self.rows[(tenant_id, touch)] = template

    async def delete(self, tenant_id: UUID, touch: int) -> None:
        self.rows.pop((tenant_id, touch), None)


class MemoryMailboxes:
    def __init__(self) -> None:
        self.rows: dict[UUID, StoredMailbox] = {}

    async def get(self, tenant_id: UUID) -> StoredMailbox | None:
        return self.rows.get(tenant_id)

    async def save_app(
        self, tenant_id: UUID, *, client_id: str, client_secret_sealed: str, now: datetime
    ) -> None:
        self.rows[tenant_id] = StoredMailbox(
            tenant_id=tenant_id,
            client_id=client_id,
            client_secret_sealed=client_secret_sealed,
            refresh_token_sealed="",
            address="",
            state="app_saved",
            pending_hash="",
            pending_expires=None,
            connected_at=None,
        )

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
        current = self.rows.get(tenant_id)
        if current is not None and current.provider == "microsoft":
            self._change(
                tenant_id,
                mailbox_type=mailbox_type,
                address=address or current.address,
                wants_read=wants_read,
                pending_hash=pending_hash,
                pending_expires=expires,
            )
            return
        self.rows[tenant_id] = StoredMailbox(
            tenant_id=tenant_id,
            client_id="",
            client_secret_sealed="",
            refresh_token_sealed="",
            address=address,
            state="app_saved",
            pending_hash=pending_hash,
            pending_expires=expires,
            connected_at=None,
            provider="microsoft",
            mailbox_type=mailbox_type,
            wants_read=wants_read,
        )

    async def save_refresh(self, tenant_id: UUID, refresh_token_sealed: str) -> None:
        self._change(tenant_id, refresh_token_sealed=refresh_token_sealed)

    async def set_state(self, tenant_id: UUID, state: MailboxState, *, now: datetime) -> None:
        self._change(tenant_id, state=state)

    def _change(self, tenant_id: UUID, **values: object) -> None:
        self.rows[tenant_id] = replace(self.rows[tenant_id], **values)  # type: ignore[arg-type]

    async def begin_connect(
        self, tenant_id: UUID, *, pending_hash: str, expires: datetime, now: datetime
    ) -> None:
        self._change(tenant_id, pending_hash=pending_hash, pending_expires=expires)

    async def clear_pending(self, tenant_id: UUID) -> None:
        self._change(tenant_id, pending_hash="", pending_expires=None)

    async def set_can_read(self, tenant_id: UUID, value: bool, *, now: datetime) -> None:
        self._change(tenant_id, can_read=value)

    async def set_replies_checked(self, tenant_id: UUID, at: datetime) -> None:
        self._change(tenant_id, replies_checked_at=at)

    async def readable_tenants(self) -> list[UUID]:
        return [
            tenant_id
            for tenant_id, row in self.rows.items()
            if row.state == "connected" and row.can_read
        ]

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
    ) -> None:
        self._change(
            tenant_id,
            refresh_token_sealed=refresh_token_sealed,
            address=address,
            can_read=can_read,
            replies_checked_at=None,
            state=state,
            connected_user=connected_user,
            personal=personal,
            pending_hash="",
            pending_expires=None,
            connected_at=now,
        )

    async def mark_needs_reconnect(self, tenant_id: UUID, *, now: datetime) -> None:
        self._change(tenant_id, state="needs_reconnect")

    async def delete(self, tenant_id: UUID) -> None:
        self.rows.pop(tenant_id, None)


class MemorySends:
    def __init__(self, leads: MemoryLeads) -> None:
        self.rows: dict[UUID, Send] = {}
        self._leads = leads

    async def begin(self, send: Send) -> bool:
        if not send.is_test and send.lead_id is not None:
            for item in self.rows.values():
                if (
                    item.tenant_id == send.tenant_id
                    and item.lead_id == send.lead_id
                    and item.touch == send.touch
                    and not item.is_test
                    and item.status != "failed"
                ):
                    return False
        self.rows[send.id] = send
        return True

    async def finish(
        self,
        send_id: UUID,
        *,
        status: SendStatus,
        message_id: str,
        error: str,
        now: datetime,
        thread_id: str = "",
    ) -> None:
        self.rows[send_id] = replace(
            self.rows[send_id],
            status=status,
            provider_message_id=message_id,
            thread_id=thread_id,
            error=error,
            finished_at=now,
        )

    async def real_between(self, tenant_id: UUID, start: datetime, end: datetime) -> int:
        return sum(
            1
            for item in self.rows.values()
            if item.tenant_id == tenant_id
            and not item.is_test
            and item.status in ("sending", "sent")
            and start <= item.created_at < end
        )

    groups: MemoryGroups | None = None

    def _unsent(
        self,
        tenant_id: UUID,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
    ) -> list[Lead]:
        members = (
            None
            if group_id is None or self.groups is None
            else set(self.groups.members.get(group_id, []))
        )
        reached = {
            item.lead_id
            for item in self.rows.values()
            if item.tenant_id == tenant_id
            and not item.is_test
            and item.touch == 1
            and item.status != "failed"
        }
        return [
            lead
            for lead in self._leads.rows.values()
            if lead.tenant_id == tenant_id
            and lead.status == "active"
            and lead.id not in reached
            and (members is None or lead.id in members)
            and (lead_ids is None or lead.id in lead_ids)
        ]

    async def unsent_leads(
        self,
        tenant_id: UUID,
        *,
        limit: int,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
    ) -> list[Lead]:
        return self._unsent(tenant_id, group_id, lead_ids)[:limit]

    async def count_unsent(
        self,
        tenant_id: UUID,
        *,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
    ) -> int:
        return len(self._unsent(tenant_id, group_id, lead_ids))

    def _due(self, tenant_id: UUID, touch: int, sent_before: datetime) -> list[Lead]:
        went = {
            item.lead_id
            for item in self.rows.values()
            if item.tenant_id == tenant_id
            and not item.is_test
            and item.touch == touch - 1
            and item.status == "sent"
            and item.created_at <= sent_before
        }
        reached = {
            item.lead_id
            for item in self.rows.values()
            if item.tenant_id == tenant_id
            and not item.is_test
            and item.touch == touch
            and item.status != "failed"
        }
        return [
            lead
            for lead in self._leads.rows.values()
            if lead.tenant_id == tenant_id
            and lead.status == "active"
            and lead.id in went
            and lead.id not in reached
        ]

    async def due_follow_ups(
        self, tenant_id: UUID, touch: int, *, sent_before: datetime, limit: int
    ) -> list[Lead]:
        return self._due(tenant_id, touch, sent_before)[:limit]

    async def count_due_follow_ups(
        self, tenant_id: UUID, touch: int, *, sent_before: datetime
    ) -> int:
        return len(self._due(tenant_id, touch, sent_before))

    async def recent(self, tenant_id: UUID, *, limit: int) -> list[Send]:
        found = [item for item in self.rows.values() if item.tenant_id == tenant_id]
        return sorted(found, key=lambda item: item.created_at, reverse=True)[:limit]

    async def get(self, tenant_id: UUID, send_id: UUID) -> Send | None:
        row = self.rows.get(send_id)
        return row if row is not None and row.tenant_id == tenant_id else None

    async def by_thread(self, tenant_id: UUID, thread_id: str) -> Send | None:
        for item in self.rows.values():
            if (
                item.tenant_id == tenant_id
                and item.thread_id == thread_id
                and thread_id
                and item.status == "sent"
                and item.lead_id is not None
            ):
                return item
        return None

    async def has_message(self, tenant_id: UUID, message_id: str) -> bool:
        return any(
            item.tenant_id == tenant_id and item.provider_message_id == message_id
            for item in self.rows.values()
        )

    async def first_sent_at(self, tenant_id: UUID) -> datetime | None:
        times = [
            item.created_at
            for item in self.rows.values()
            if item.tenant_id == tenant_id and item.status == "sent"
        ]
        return min(times) if times else None


class MemoryBrain:
    def __init__(self) -> None:
        self.rows: dict[UUID, Fact] = {}
        self.source_rows: dict[UUID, Source] = {}

    async def facts(self, tenant_id: UUID) -> list[Fact]:
        return sorted(
            (item for item in self.rows.values() if item.tenant_id == tenant_id),
            key=lambda item: item.created_at,
        )

    async def get(self, tenant_id: UUID, fact_id: UUID) -> Fact | None:
        row = self.rows.get(fact_id)
        return row if row is not None and row.tenant_id == tenant_id else None

    async def add_facts(self, facts: list[Fact]) -> None:
        known = {(item.tenant_id, item.text.lower()) for item in self.rows.values()}
        for fact in facts:
            if (fact.tenant_id, fact.text.lower()) in known:
                continue
            known.add((fact.tenant_id, fact.text.lower()))
            self.rows[fact.id] = fact

    async def update_fact(
        self,
        tenant_id: UUID,
        fact_id: UUID,
        *,
        kind: FactKind,
        text: str,
        pinned: bool,
        now: datetime,
    ) -> None:
        self.rows[fact_id] = replace(self.rows[fact_id], kind=kind, text=text, pinned=pinned)

    async def delete_fact(self, tenant_id: UUID, fact_id: UUID) -> None:
        self.rows.pop(fact_id, None)

    async def sources(self, tenant_id: UUID) -> list[Source]:
        return [item for item in self.source_rows.values() if item.tenant_id == tenant_id]

    async def add_source(self, source: Source) -> None:
        self.source_rows[source.id] = source

    async def delete_source(self, tenant_id: UUID, source_id: UUID) -> None:
        self.source_rows.pop(source_id, None)
        for fact_id in [k for k, v in self.rows.items() if v.source_id == source_id]:
            del self.rows[fact_id]


class MemoryCrawls:
    def __init__(self) -> None:
        self.rows: dict[UUID, Crawl] = {}

    async def add(self, crawl: Crawl) -> None:
        self.rows[crawl.id] = crawl

    async def get(self, tenant_id: UUID, crawl_id: UUID) -> Crawl | None:
        row = self.rows.get(crawl_id)
        return row if row is not None and row.tenant_id == tenant_id else None

    async def active(self, tenant_id: UUID) -> Crawl | None:
        return next(
            (
                row
                for row in self.rows.values()
                if row.tenant_id == tenant_id and row.status in ("queued", "running")
            ),
            None,
        )

    async def claim(self, tenant_id: UUID, crawl_id: UUID, *, now: datetime) -> bool:
        row = await self.get(tenant_id, crawl_id)
        if row is None or row.status != "queued":
            return False
        self.rows[crawl_id] = replace(row, status="running", started_at=now)
        return True

    async def progress(
        self, tenant_id: UUID, crawl_id: UUID, *, pages_found: int, pages_read: int
    ) -> None:
        self.rows[crawl_id] = replace(
            self.rows[crawl_id], pages_found=pages_found, pages_read=pages_read
        )

    async def heartbeat(self, tenant_id: UUID, crawl_id: UUID, *, now: datetime) -> None:
        return None

    async def finish(
        self,
        tenant_id: UUID,
        crawl_id: UUID,
        *,
        status: str,
        facts_added: int,
        error: str,
        now: datetime,
    ) -> None:
        self.rows[crawl_id] = replace(
            self.rows[crawl_id],
            status=status,  # type: ignore[arg-type]
            facts_added=facts_added,
            error=error,
            finished_at=now,
        )

    async def recent(self, tenant_id: UUID, *, limit: int) -> builtins.list[Crawl]:
        found = [row for row in self.rows.values() if row.tenant_id == tenant_id]
        return sorted(found, key=lambda row: row.created_at, reverse=True)[:limit]


class MemorySeen:
    def __init__(self) -> None:
        self.rows: dict[tuple[UUID, str], str] = {}

    async def hash_of(self, tenant_id: UUID, url: str) -> str | None:
        return self.rows.get((tenant_id, url))

    async def clear(self, tenant_id: UUID) -> None:
        for key in [key for key in self.rows if key[0] == tenant_id]:
            del self.rows[key]

    async def save(
        self, tenant_id: UUID, url: str, *, digest: str, title: str, now: datetime
    ) -> None:
        self.rows[(tenant_id, url)] = digest


class MemoryProfiles:
    def __init__(self) -> None:
        self.rows: dict[UUID, Profile] = {}

    async def get(self, tenant_id: UUID) -> Profile | None:
        return self.rows.get(tenant_id)

    async def save(
        self, tenant_id: UUID, profile: Profile, *, source_url: str, now: datetime
    ) -> None:
        self.rows[tenant_id] = profile


class MemoryStyle:
    def __init__(self) -> None:
        self.rows: dict[UUID, str] = {}

    async def get(self, tenant_id: UUID) -> str:
        return self.rows.get(tenant_id, "")

    async def save(self, tenant_id: UUID, rules: str, *, now: datetime) -> None:
        self.rows[tenant_id] = rules


class MemoryUsage:
    def __init__(self) -> None:
        self.rows: dict[tuple[UUID, str, str], int] = {}

    async def use(self, tenant_id: UUID, period: str, kind: str, limit: int) -> bool:
        key = (tenant_id, period, kind)
        if self.rows.get(key, 0) >= limit:
            return False
        self.rows[key] = self.rows.get(key, 0) + 1
        return True

    async def count(self, tenant_id: UUID, period: str, kind: str) -> int:
        return self.rows.get((tenant_id, period, kind), 0)

    async def refund(self, tenant_id: UUID, period: str, kind: str) -> None:
        key = (tenant_id, period, kind)
        self.rows[key] = max(self.rows.get(key, 0) - 1, 0)


@dataclass
class FakeWriter:
    """A language model that answers from a queue, and remembers what it was asked."""

    answers: list[str] = field(default_factory=lambda: [])
    error: str = ""
    asked: list[tuple[str, str]] = field(default_factory=lambda: [])

    def complete(self, *, system: str, user: str) -> str:
        self.asked.append((system, user))
        if self.error:
            raise WriterError(self.error)
        return self.answers.pop(0) if self.answers else ""


@dataclass
class FakePages:
    pages: dict[str, PageText] = field(default_factory=lambda: {})
    read_urls: list[str] = field(default_factory=lambda: [])

    def read(self, url: str, *, raw: bool = False) -> PageText:
        self.read_urls.append(url)
        if url not in self.pages:
            raise PageError("We could not open that page. Check the address.")
        return self.pages[url]


class MemoryEvents:
    def __init__(self) -> None:
        self.rows: list[Event] = []

    async def add(self, event: Event) -> None:
        self.rows.append(event)


class MemoryReports:
    """Just enough of the report store for the desks' own tests. The real queries are
    tested against PostgreSQL."""

    def __init__(self, sends: MemorySends, events: MemoryEvents, replies: MemoryReplies) -> None:
        self._sends = sends
        self._events = events
        self._replies = replies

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
    ) -> list[ReportRow]:
        return []

    async def count_contacts(
        self,
        tenant_id: UUID,
        *,
        query: str,
        since: datetime | None,
        until: datetime | None,
        include_test: bool,
    ) -> int:
        return 0

    async def week(
        self, tenant_id: UUID, start: datetime, end: datetime
    ) -> tuple[WeekNumbers, builtins.list[EmailStats], dict[str, int]]:
        totals = await self.totals(tenant_id, start, end, include_scanners=False)
        sends = [
            item
            for item in self._sends.rows.values()
            if item.tenant_id == tenant_id
            and not item.is_test
            and item.status == "sent"
            and start <= item.created_at < end
        ]
        kinds: dict[str, int] = {}
        for reply in self._replies.rows.values():
            if (
                reply.tenant_id == tenant_id
                and not reply.is_test
                and reply.kind != "team"
                and start <= reply.received_at < end
            ):
                kinds[reply.kind] = kinds.get(reply.kind, 0) + 1
        numbers = WeekNumbers(
            sent=totals.sent,
            first_emails=sum(1 for item in sends if item.touch == 1),
            follow_ups=sum(1 for item in sends if item.touch > 1),
            opened=totals.opened,
            clicked=totals.clicked,
            replies=totals.replies,
            failed=totals.failed,
        )
        emails = (
            [
                EmailStats(
                    name="Main email", sent=len(sends), opened=totals.opened, replied=totals.replies
                )
            ]
            if sends
            else []
        )
        return numbers, emails, kinds

    async def totals(
        self,
        tenant_id: UUID,
        start: datetime,
        end: datetime,
        *,
        include_scanners: bool,
        include_test: bool = False,
    ) -> Totals:
        sends = [
            item
            for item in self._sends.rows.values()
            if item.tenant_id == tenant_id
            and (include_test or not item.is_test)
            and start <= item.created_at < end
        ]
        visits = [
            event
            for event in self._events.rows
            if event.tenant_id == tenant_id
            and (include_test or not event.is_test)
            and start <= event.created_at < end
            and (include_scanners or not event.likely_scanner)
        ]
        return Totals(
            sent=sum(1 for item in sends if item.status == "sent"),
            opened=len({event.send_id for event in visits if event.kind == "open"}),
            clicked=len({event.send_id for event in visits if event.kind == "click"}),
            replies=sum(
                1
                for reply in self._replies.rows.values()
                if reply.tenant_id == tenant_id
                and (include_test or not reply.is_test)
                and reply.kind not in ("out_of_office", "auto_reply")
                and start <= reply.received_at < end
            ),
            hot=0,
            failed=sum(1 for item in sends if item.status == "failed"),
        )


class MemoryArchive:
    def __init__(self) -> None:
        self.rows: dict[UUID, WeeklyReport] = {}

    async def add(self, report: WeeklyReport, *, now: datetime) -> bool:
        if await self.for_week(report.tenant_id, report.period_start) is not None:
            return False
        self.rows[report.id] = replace(report, created_at=now)
        return True

    async def get(self, tenant_id: UUID, report_id: UUID) -> WeeklyReport | None:
        row = self.rows.get(report_id)
        return row if row is not None and row.tenant_id == tenant_id else None

    async def for_week(self, tenant_id: UUID, start: date) -> WeeklyReport | None:
        return next(
            (
                row
                for row in self.rows.values()
                if row.tenant_id == tenant_id and row.period_start == start
            ),
            None,
        )

    async def recent(self, tenant_id: UUID, *, limit: int) -> builtins.list[WeeklyReport]:
        found = [row for row in self.rows.values() if row.tenant_id == tenant_id]
        return sorted(found, key=lambda row: row.period_start, reverse=True)[:limit]

    async def mark_emailed(self, tenant_id: UUID, report_id: UUID, at: datetime) -> None:
        self.rows[report_id] = replace(self.rows[report_id], emailed_at=at)


class MemoryReplies:
    def __init__(self, leads: MemoryLeads) -> None:
        self.rows: dict[UUID, Reply] = {}
        self._leads = leads

    async def add(self, reply: Reply) -> bool:
        if reply.message_id and any(
            item.tenant_id == reply.tenant_id and item.message_id == reply.message_id
            for item in self.rows.values()
        ):
            return False
        self.rows[reply.id] = reply
        return True

    async def list(self, tenant_id: UUID, *, kind: str | None, limit: int) -> list[Reply]:
        found = [
            item
            for item in self.rows.values()
            if item.tenant_id == tenant_id and (kind is None or item.kind == kind)
        ]
        return sorted(found, key=lambda item: item.received_at, reverse=True)[:limit]


class MemoryHandoffs:
    def __init__(self) -> None:
        self.rows: dict[UUID, Handoff] = {}

    async def add(self, handoff: Handoff) -> None:
        self.rows[handoff.id] = handoff

    async def get(self, tenant_id: UUID, handoff_id: UUID) -> Handoff | None:
        row = self.rows.get(handoff_id)
        return row if row is not None and row.tenant_id == tenant_id else None

    async def list(self, tenant_id: UUID, *, include_returned: bool, limit: int) -> list[Handoff]:
        return [
            item
            for item in self.rows.values()
            if item.tenant_id == tenant_id and (include_returned or item.status != "returned")
        ][:limit]

    async def open_for(self, tenant_id: UUID, lead_id: UUID) -> Handoff | None:
        return next(
            (
                item
                for item in self.rows.values()
                if item.tenant_id == tenant_id
                and item.lead_id == lead_id
                and item.status in ("new", "accepted", "scheduled")
            ),
            None,
        )

    async def waiting(self, tenant_id: UUID, *, created_before: datetime) -> builtins.list[Handoff]:
        return [
            item
            for item in self.rows.values()
            if item.tenant_id == tenant_id
            and item.status == "new"
            and item.team_replied_at is None
            and item.reminded_at is None
            and item.created_at <= created_before
        ]

    async def set_team_replied(self, tenant_id: UUID, handoff_id: UUID, at: datetime) -> None:
        self.rows[handoff_id] = replace(self.rows[handoff_id], team_replied_at=at)

    async def set_reminded(self, tenant_id: UUID, handoff_id: UUID, at: datetime) -> None:
        self.rows[handoff_id] = replace(self.rows[handoff_id], reminded_at=at)

    async def set_notified(self, tenant_id: UUID, handoff_id: UUID, at: datetime) -> None:
        self.rows[handoff_id] = replace(self.rows[handoff_id], notified_at=at)

    async def has_open(self, tenant_id: UUID, lead_id: UUID) -> bool:
        return any(
            item.tenant_id == tenant_id
            and item.lead_id == lead_id
            and item.status in ("new", "accepted", "scheduled")
            for item in self.rows.values()
        )

    async def update(
        self,
        tenant_id: UUID,
        handoff_id: UUID,
        *,
        status: HandoffStatus,
        meeting_at: datetime | None,
        now: datetime,
    ) -> None:
        self.rows[handoff_id] = replace(
            self.rows[handoff_id], status=status, meeting_at=meeting_at, updated_at=now
        )


@dataclass
class FakeNotifier:
    """Notice emails, kept instead of sent."""

    sent: list[tuple[str, str, str]] = field(default_factory=lambda: [])

    def email(self, *, tenant_id: UUID, to: str, subject: str, body: str) -> None:
        self.sent.append((to, subject, body))


@dataclass
class FakeGoogle:
    """Google, in memory. Queue errors in `send_errors`, one per send, to make sends fail."""

    connection: GoogleConnection = field(
        default_factory=lambda: GoogleConnection(
            refresh_token="1//refresh", address="pat@mailbox.example.test", can_read=True
        )
    )
    connect_error: Exception | None = None
    send_errors: list[Exception | None] = field(default_factory=lambda: [])
    sent: list[bytes] = field(default_factory=lambda: [])
    # What is in the mailbox's inbox, for reading replies.
    inbox: list[InboxMessage] = field(default_factory=lambda: [])
    # What the mailbox sent, for the team's own replies.
    sent_box: list[InboxMessage] = field(default_factory=lambda: [])
    read_error: Exception | None = None
    connects: list[dict[str, str]] = field(default_factory=lambda: [])

    def consent_url(
        self, *, client_id: str, redirect_uri: str, state: str, login_hint: str = ""
    ) -> str:
        return f"https://accounts.example.test/consent?client_id={client_id}&state={state}"

    def connect(
        self, *, client_id: str, client_secret: str, redirect_uri: str, code: str
    ) -> GoogleConnection:
        self.connects.append({"client_id": client_id, "client_secret": client_secret, "code": code})
        if self.connect_error is not None:
            raise self.connect_error
        return self.connection

    def inbox_since(
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        after: datetime,
        limit: int,
        folder: Literal["inbox", "sent"] = "inbox",
    ) -> list[InboxMessage]:
        if self.read_error is not None:
            raise self.read_error
        box = self.inbox if folder == "inbox" else self.sent_box
        return [item for item in box if item.received_at >= after][:limit]

    def send(
        self, *, client_id: str, client_secret: str, refresh_token: str, raw: bytes
    ) -> SentMail:
        if self.send_errors:
            error = self.send_errors.pop(0)
            if error is not None:
                raise error
        self.sent.append(raw)
        return SentMail(message_id=f"msg-{len(self.sent)}", thread_id=f"thread-{len(self.sent)}")


@dataclass
class FakeMicrosoft:
    """Microsoft, in memory. Queue errors in `send_errors`, one per send. Set `rotate_to`
    to make the next call hand out a new refresh token."""

    connection: MicrosoftConnection = field(
        default_factory=lambda: MicrosoftConnection(
            refresh_token="ms-refresh",
            signed_in="pat@contoso.example.test",
            display_name="Pat Lee",
            can_read=True,
            personal=False,
        )
    )
    configured: bool = True
    connect_error: Exception | None = None
    send_errors: list[Exception | None] = field(default_factory=lambda: [])
    sent: list[tuple[bytes, str]] = field(default_factory=lambda: [])
    inbox: list[InboxMessage] = field(default_factory=lambda: [])
    sent_box: list[InboxMessage] = field(default_factory=lambda: [])
    read_error: Exception | None = None
    connects: list[dict[str, object]] = field(default_factory=lambda: [])
    consents: list[dict[str, object]] = field(default_factory=lambda: [])
    tokens_used: list[str] = field(default_factory=lambda: [])
    rotate_to: str = ""

    def consent_url(
        self,
        *,
        redirect_uri: str,
        state: str,
        code_challenge: str,
        read: bool,
        shared: bool,
        login_hint: str = "",
        again: bool = False,
    ) -> str:
        self.consents.append(
            {"challenge": code_challenge, "read": read, "shared": shared, "again": again}
        )
        return f"https://login.example.test/authorize?state={state}"

    def admin_consent_url(self, *, redirect_uri: str, state: str) -> str:
        return f"https://login.example.test/adminconsent?state={state}"

    def refusal(self, error: str, description: str) -> MailboxAuthError:
        from connect.integrations.ports import AdminConsentNeeded

        if "AADSTS65001" in description:
            return AdminConsentNeeded("Your IT administrator must approve this app.")
        return MailboxAuthError("Microsoft sign-in was cancelled.")

    def connect(
        self, *, redirect_uri: str, code: str, code_verifier: str, shared: bool
    ) -> MicrosoftConnection:
        self.connects.append({"code": code, "verifier": code_verifier, "shared": shared})
        if self.connect_error is not None:
            raise self.connect_error
        return self.connection

    def _use(self, refresh_token: str, rotated: object) -> None:
        self.tokens_used.append(refresh_token)
        if self.rotate_to and callable(rotated):
            rotated(self.rotate_to)
            self.rotate_to = ""

    def send(
        self,
        *,
        refresh_token: str,
        raw: bytes,
        mailbox: str = "",
        rotated: object = None,
    ) -> SentMail:
        self._use(refresh_token, rotated)
        if self.send_errors:
            error = self.send_errors.pop(0)
            if error is not None:
                raise error
        self.sent.append((raw, mailbox))
        made = f"<ms-{len(self.sent)}@contoso.example.test>"
        return SentMail(message_id=made, thread_id=made)

    def inbox_since(
        self,
        *,
        refresh_token: str,
        after: datetime,
        limit: int,
        folder: Literal["inbox", "sent"] = "inbox",
        mailbox: str = "",
        rotated: object = None,
    ) -> list[InboxMessage]:
        self._use(refresh_token, rotated)
        if self.read_error is not None:
            raise self.read_error
        box = self.inbox if folder == "inbox" else self.sent_box
        return [item for item in box if item.received_at >= after][:limit]


def state_of(url: str) -> str:
    """The `state` in a consent URL, as Google would hand it back."""
    return parse_qs(urlparse(url).query)["state"][0]


@dataclass
class World:
    agents: MemoryAgents = field(default_factory=MemoryAgents)
    leads: MemoryLeads = field(default_factory=MemoryLeads)
    templates: MemoryTemplates = field(default_factory=MemoryTemplates)
    mailboxes: MemoryMailboxes = field(default_factory=MemoryMailboxes)
    follow_ups: MemoryFollowUps = field(default_factory=MemoryFollowUps)
    groups: MemoryGroups = field(init=False)
    google: FakeGoogle = field(default_factory=FakeGoogle)
    microsoft: FakeMicrosoft = field(default_factory=FakeMicrosoft)
    secrets: SecretBox = field(default_factory=lambda: SecretBox(generate_key()))
    sends: MemorySends = field(init=False)
    replies: MemoryReplies = field(init=False)
    events: MemoryEvents = field(default_factory=MemoryEvents)
    brain_rows: MemoryBrain = field(default_factory=MemoryBrain)
    style_rows: MemoryStyle = field(default_factory=MemoryStyle)
    usage: MemoryUsage = field(default_factory=MemoryUsage)
    writer: FakeWriter | None = field(default_factory=FakeWriter)
    pages: FakePages = field(default_factory=FakePages)
    notifier: FakeNotifier = field(default_factory=FakeNotifier)
    crawls: MemoryCrawls = field(default_factory=MemoryCrawls)
    seen: MemorySeen = field(default_factory=MemorySeen)
    profiles: MemoryProfiles = field(default_factory=MemoryProfiles)
    archive: MemoryArchive = field(default_factory=MemoryArchive)
    reports: MemoryReports = field(init=False)
    handoffs: MemoryHandoffs = field(default_factory=MemoryHandoffs)
    now: datetime = NOW
    checkpoints: int = 0
    # The send statuses seen at each checkpoint, to prove the order of steps.
    saved_states: list[list[str]] = field(default_factory=lambda: [])

    def __post_init__(self) -> None:
        self.sends = MemorySends(self.leads)
        self.groups = MemoryGroups(self.templates)
        self.sends.groups = self.groups
        self.leads.groups = self.groups
        self.replies = MemoryReplies(self.leads)
        self.reports = MemoryReports(self.sends, self.events, self.replies)

    async def _checkpoint(self) -> None:
        self.checkpoints += 1
        self.saved_states.append([item.status for item in self.sends.rows.values()])

    def advance(self, **change: int) -> None:
        self.now = self.now + timedelta(**change)

    @property
    def desk(self) -> SalesDesk:
        return SalesDesk(
            agents=self.agents,
            leads=self.leads,
            templates=self.templates,
            mailboxes=self.mailboxes,
            follow_ups=self.follow_ups,
            groups=self.groups,
            files=read_table,
            clock=lambda: self.now,
        )

    @property
    def mailbox(self) -> MailboxDesk:
        return MailboxDesk(
            mailboxes=self.mailboxes,
            google=self.google,
            secrets=self.secrets,
            api_public_url=API,
            microsoft=self.microsoft,
            clock=lambda: self.now,
        )

    @property
    def sender(self) -> SendDesk:
        return SendDesk(
            agents=self.agents,
            sends=self.sends,
            templates=self.templates,
            mailboxes=self.mailboxes,
            follow_ups=self.follow_ups,
            groups=self.groups,
            google=self.google,
            secrets=self.secrets,
            api_public_url=API,
            checkpoint=self._checkpoint,
            clock=lambda: self.now,
            microsoft=self.microsoft,
        )

    @property
    def reader(self) -> ReplyDesk:
        return ReplyDesk(
            agents=self.agents,
            leads=self.leads,
            sends=self.sends,
            mailboxes=self.mailboxes,
            replies=self.replies,
            handoffs=self.handoffs,
            google=self.google,
            secrets=self.secrets,
            checkpoint=self._checkpoint,
            hot=self.hot,
            clock=lambda: self.now,
            microsoft=self.microsoft,
        )

    @property
    def crawler(self) -> CrawlDesk:
        return CrawlDesk(
            agents=self.agents,
            brain=self.brain_rows,
            crawls=self.crawls,
            seen=self.seen,
            profiles=self.profiles,
            usage=self.usage,
            writer=self.writer,
            pages=self.pages,
            checkpoint=self._checkpoint,
            clock=lambda: self.now,
            pause=lambda seconds: None,
        )

    @property
    def weekly(self) -> WeeklyDesk:
        return WeeklyDesk(
            agents=self.agents,
            reports=self.reports,
            archive=self.archive,
            handoffs=self.handoffs,
            notifier=self.notifier,
            writer=self.writer,
            app_url="https://app.example.test",
            checkpoint=self._checkpoint,
            clock=lambda: self.now,
        )

    @property
    def hot(self) -> HotLeads:
        return HotLeads(
            agents=self.agents,
            leads=self.leads,
            handoffs=self.handoffs,
            notifier=self.notifier,
            app_url="https://app.example.test",
            clock=lambda: self.now,
        )

    @property
    def report(self) -> ReportDesk:
        return ReportDesk(
            agents=self.agents, reports=self.reports, sends=self.sends, clock=lambda: self.now
        )

    @property
    def summary(self) -> SummaryDesk:
        return SummaryDesk(
            agents=self.agents,
            reports=self.reports,
            mailboxes=self.mailboxes,
            google=self.google,
            secrets=self.secrets,
            checkpoint=self._checkpoint,
            clock=lambda: self.now,
            microsoft=self.microsoft,
        )

    @property
    def brain(self) -> BrainDesk:
        return BrainDesk(
            agents=self.agents,
            brain=self.brain_rows,
            style=self.style_rows,
            usage=self.usage,
            writer=self.writer,
            pages=self.pages,
            seen=self.seen,
            clock=lambda: self.now,
        )

    @property
    def tracking(self) -> TrackingDesk:
        return TrackingDesk(sends=self.sends, events=self.events, clock=lambda: self.now)

    @property
    def unsubscribe(self) -> UnsubscribeDesk:
        return UnsubscribeDesk(agents=self.agents, leads=self.leads, clock=lambda: self.now)

    async def hired(self) -> SalesDesk:
        desk = self.desk
        await desk.hire(OWNER, TENANT, business_name="Example Supply Co")
        return desk

    async def connect_mailbox(self) -> str:
        """The whole sign-in, as an administrator would do it. Returns the address."""
        await self.mailbox.save_app(
            TENANT, administrator=True, client_id=CLIENT_ID, client_secret=CLIENT_SECRET
        )
        url = await self.mailbox.start(TENANT, administrator=True, user_id=OWNER.user_id)
        return await self.mailbox.finish(state_of(url), "the-code")
