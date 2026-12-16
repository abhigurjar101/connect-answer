"""In-memory ports for outreach tests."""

import builtins
from collections.abc import Callable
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
from connect.modules.outreach.application.agency import AgencyDesk
from connect.modules.outreach.application.batches import BatchRecorder
from connect.modules.outreach.application.booking import MeetingDesk
from connect.modules.outreach.application.brain import BrainDesk
from connect.modules.outreach.application.campaign_intake import IntakeDesk
from connect.modules.outreach.application.campaigns import CampaignDesk
from connect.modules.outreach.application.conversations import (
    ConversationDesk,
    WriterClassifier,
)
from connect.modules.outreach.application.crawler import CrawlDesk
from connect.modules.outreach.application.deliverability import DeliverabilityDesk
from connect.modules.outreach.application.desk import Actor, SalesDesk
from connect.modules.outreach.application.hot import HotLeads
from connect.modules.outreach.application.imports import ImportDesk
from connect.modules.outreach.application.mailbox import MailboxDesk
from connect.modules.outreach.application.mailboxes import MailboxesDesk
from connect.modules.outreach.application.orgs import MailDomains, OrgDesk
from connect.modules.outreach.application.ports import (
    CampaignCounts,
    StoredMailbox,
    WriterError,
)
from connect.modules.outreach.application.replies import ReplyDesk
from connect.modules.outreach.application.report import (
    CampaignResults,
    ReportDesk,
    SummaryDesk,
    WeeklyDesk,
)
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.application.tracking import TrackingDesk
from connect.modules.outreach.application.unsubscribe import UnsubscribeDesk
from connect.modules.outreach.domain.agent import SalesAgent
from connect.modules.outreach.domain.alerts import same_link
from connect.modules.outreach.domain.booking import BookingHook, Meeting
from connect.modules.outreach.domain.brain import Fact, FactKind, Source
from connect.modules.outreach.domain.campaign import (
    ACTIVE_STATES,
    Approval,
    Campaign,
    Enrolment,
    Step,
    TemplateVersion,
)
from connect.modules.outreach.domain.conversation import (
    ANSWER_TOUCH,
    AUTOMATIC_KINDS,
    SURE_ENOUGH,
    Autonomy,
    Review,
)
from connect.modules.outreach.domain.crawl import Crawl, Profile
from connect.modules.outreach.domain.deliverability import (
    DomainAuth,
    Health,
    Rates,
    SendingRules,
)
from connect.modules.outreach.domain.experiments import ArmStats, Variant
from connect.modules.outreach.domain.groups import Group, SavedTemplate
from connect.modules.outreach.domain.imports import (
    IMPORTED_DETAILS,
    FieldSource,
    ImportBatch,
    MappingProfile,
)
from connect.modules.outreach.domain.insights import POSITIVE_KINDS, StepStats
from connect.modules.outreach.domain.lead import Lead, LeadDetails, LeadStatus
from connect.modules.outreach.domain.mailbox import ExtraMailbox, MailboxState, MailboxType
from connect.modules.outreach.domain.orgs import Org, OrgKey, person_key
from connect.modules.outreach.domain.replies import KEEP_GOING, Handoff, HandoffStatus, Reply
from connect.modules.outreach.domain.report import ReportRow, Totals
from connect.modules.outreach.domain.retry import Tries
from connect.modules.outreach.domain.sending import Send, SendStatus
from connect.modules.outreach.domain.template import EmailTemplate
from connect.modules.outreach.domain.tracking import Event
from connect.modules.outreach.domain.weekly import EmailStats, WeeklyReport, WeekNumbers
from connect.modules.outreach.infrastructure.files import read_table, read_text
from connect.platform.audit import AuditRecord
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
        wanted = {email for email in emails if email}
        return {
            lead.email: lead.status
            for lead in self.rows.values()
            if lead.tenant_id == tenant_id and lead.email and lead.email in wanted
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
            and (
                not needs
                or not lead.email
                or not lead.first_name
                or not lead.company
                or bool(lead.guessed)
            )
            and (
                not text
                or text
                in (
                    f"{lead.email} {lead.first_name} {lead.last_name} {lead.company} "
                    f"{lead.phone} {' '.join(lead.custom_fields.values())}"
                ).lower()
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
            custom_fields=dict(details.custom_fields),
            template_id=template_id,
        )

    async def ids_for(self, tenant_id: UUID, emails: builtins.list[str]) -> builtins.list[UUID]:
        non_empty = {e for e in emails if e}
        return [
            lead.id
            for lead in self.rows.values()
            if lead.tenant_id == tenant_id and lead.email and lead.email in non_empty
        ]

    async def first_active(self, tenant_id: UUID) -> Lead | None:
        return next(
            (lead for lead in self._matching(tenant_id, "", "active") if bool(lead.email)),
            None,
        )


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
        # When the Sent folder was last looked at for an `unknown` send.
        self.checked: dict[UUID, datetime] = {}
        self.tries_rows: dict[tuple[UUID, UUID, int], Tries] = {}

    # Everyone in any campaign: the default sequence leaves them alone (t_0063).
    campaign_leads: set[UUID] | None = None

    # Whether a lead's organization or domain is marked do not contact (t_0064).
    blocked: Callable[[Lead], bool] | None = None

    def _in_campaign(self, lead: Lead) -> bool:
        return (
            lead.backup_of is not None
            or (self.campaign_leads is not None and lead.id in self.campaign_leads)
            or (self.blocked is not None and self.blocked(lead))
        )

    async def begin(self, send: Send) -> bool:
        if not send.is_test and send.enrolment_id is not None:
            for item in self.rows.values():
                if (
                    item.enrolment_id == send.enrolment_id
                    and item.step == send.step
                    and not item.is_test
                    and item.status != "failed"
                ):
                    return False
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
            and item.status in ("sending", "sent", "unknown")
            and start <= item.created_at < end
        )

    async def real_from(
        self, tenant_id: UUID, start: datetime, end: datetime, mailbox_id: UUID | None
    ) -> int:
        return sum(
            1
            for item in self.rows.values()
            if item.tenant_id == tenant_id
            and not item.is_test
            and item.status in ("sending", "sent", "unknown")
            and start <= item.created_at < end
            and item.mailbox_id == mailbox_id
        )

    groups: MemoryGroups | None = None

    def _may_try(self, tenant_id: UUID, lead_id: UUID, touch: int, now: datetime | None) -> bool:
        tries = self.tries_rows.get((tenant_id, lead_id, touch))
        if tries is None:
            return True
        return not tries.stopped and (now is None or tries.next_try_at <= now)

    def _unsent(
        self,
        tenant_id: UUID,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
        now: datetime | None = None,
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
            and not self._in_campaign(lead)
            and self._may_try(tenant_id, lead.id, 1, now)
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
        now: datetime | None = None,
    ) -> list[Lead]:
        return self._unsent(tenant_id, group_id, lead_ids, now)[:limit]

    async def count_unsent(
        self,
        tenant_id: UUID,
        *,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
        now: datetime | None = None,
    ) -> int:
        return len(self._unsent(tenant_id, group_id, lead_ids, now))

    def _due(
        self, tenant_id: UUID, touch: int, sent_before: datetime, now: datetime | None = None
    ) -> list[Lead]:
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
            and not (self.campaign_leads is not None and lead.id in self.campaign_leads)
            and not (self.blocked is not None and self.blocked(lead))
            and self._may_try(tenant_id, lead.id, touch, now)
        ]

    async def due_follow_ups(
        self,
        tenant_id: UUID,
        touch: int,
        *,
        sent_before: datetime,
        limit: int,
        now: datetime | None = None,
    ) -> list[Lead]:
        return self._due(tenant_id, touch, sent_before, now)[:limit]

    async def count_due_follow_ups(
        self, tenant_id: UUID, touch: int, *, sent_before: datetime, now: datetime | None = None
    ) -> int:
        return len(self._due(tenant_id, touch, sent_before, now))

    async def mark_unknown(self, tenant_id: UUID, *, started_before: datetime) -> int:
        marked = 0
        for key, item in list(self.rows.items()):
            if (
                item.tenant_id == tenant_id
                and item.status == "sending"
                and item.created_at < started_before
            ):
                self.rows[key] = replace(item, status="unknown")
                self.checked.pop(key, None)
                marked += 1
        return marked

    async def unknown(
        self, tenant_id: UUID, *, checked_before: datetime, limit: int
    ) -> builtins.list[Send]:
        found = [
            item
            for item in self.rows.values()
            if item.tenant_id == tenant_id
            and item.status == "unknown"
            and (item.id not in self.checked or self.checked[item.id] < checked_before)
        ]
        return sorted(found, key=lambda item: item.created_at)[:limit]

    async def mark_checked(self, send_id: UUID, *, now: datetime) -> None:
        if self.rows[send_id].status == "unknown":
            self.checked[send_id] = now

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
        if self.rows[send_id].status != "unknown":
            return False
        self.rows[send_id] = replace(
            self.rows[send_id],
            status=status,
            provider_message_id=message_id,
            thread_id=thread_id,
            error=error,
            finished_at=finished_at,
        )
        return True

    async def tries(self, tenant_id: UUID, lead_id: UUID, touch: int) -> Tries | None:
        return self.tries_rows.get((tenant_id, lead_id, touch))

    async def save_tries(self, tries: Tries, *, now: datetime) -> None:
        self.tries_rows[(tries.tenant_id, tries.lead_id, tries.touch)] = tries

    async def stopped_reasons(
        self, tenant_id: UUID, lead_ids: builtins.list[UUID]
    ) -> dict[UUID, str]:
        found: dict[UUID, str] = {}
        for (tenant, lead_id, _touch), tries in sorted(
            self.tries_rows.items(), key=lambda pair: pair[0][2]
        ):
            if tenant == tenant_id and lead_id in lead_ids and tries.stopped:
                found.setdefault(lead_id, tries.reason)
        return found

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
class MemoryAudit:
    """The organization's audit log, kept in a list."""

    entries: list[AuditRecord] = field(default_factory=lambda: [])

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)

    def actions(self) -> list[str]:
        return [entry.action for entry in self.entries]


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
    # The Gmail conversation each send asked to join ("" for a new one).
    threads: list[str] = field(default_factory=lambda: [])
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
        self,
        *,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        raw: bytes,
        thread_id: str = "",
    ) -> SentMail:
        if self.send_errors:
            error = self.send_errors.pop(0)
            if error is not None:
                raise error
        self.sent.append(raw)
        self.threads.append(thread_id)
        # Like Gmail: a message sent into a conversation stays in it.
        return SentMail(
            message_id=f"msg-{len(self.sent)}", thread_id=thread_id or f"thread-{len(self.sent)}"
        )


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
    audit: MemoryAudit = field(default_factory=MemoryAudit)
    now: datetime = NOW
    # The address check before a first email. None: no check (as before t_0064).
    domain_check: FakeDomainCheck | None = None
    # Extra mailboxes, DNS TXT answers and booking secrets (t_0066).
    directory: MemoryDirectory = field(default_factory=lambda: MemoryDirectory())
    txt: FakeTxt | None = None
    booking_secrets: MemoryBookingSecrets = field(default_factory=lambda: MemoryBookingSecrets())
    checkpoints: int = 0
    # The send statuses seen at each checkpoint, to prove the order of steps.
    saved_states: list[list[str]] = field(default_factory=lambda: [])

    def __post_init__(self) -> None:
        self.sends = MemorySends(self.leads)
        self.campaign_rows = MemoryCampaigns(self.leads, self.sends)
        self.groups = MemoryGroups(self.templates)
        self.sends.groups = self.groups
        self.leads.groups = self.groups
        self.replies = MemoryReplies(self.leads)
        self.campaign_rows.replies = self.replies
        self.reports = MemoryReports(self.sends, self.events, self.replies)
        self.org_rows = MemoryOrgs(self.leads)
        self.import_rows = MemoryImports(self.leads)
        self.domain_checks = MemoryDomainChecks()
        self.sends.blocked = self.org_rows.is_blocked
        self.conversation_rows = MemoryConversations(
            self.leads, self.sends, self.replies, self.handoffs, self.events
        )
        # Whether `reader` also lets Sam read replies with AI (Level 3).
        self.read_with_ai = True
        self.scale_rows = MemoryScale(
            self.leads, self.sends, self.replies, self.handoffs, self.conversation_rows
        )
        self.conversation_rows.meeting_rows = self.scale_rows.meeting_rows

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
            audit=self.audit,
            recorder=self.recorder,
        )

    @property
    def orgs(self) -> OrgDesk:
        return OrgDesk(orgs=self.org_rows, clock=lambda: self.now, audit=self.audit)

    @property
    def recorder(self) -> BatchRecorder:
        return BatchRecorder(imports=self.import_rows, orgs=self.orgs, clock=lambda: self.now)

    @property
    def imports(self) -> ImportDesk:
        return ImportDesk(
            agents=self.agents,
            leads=self.leads,
            campaigns=self.campaign_rows,
            imports=self.import_rows,
            orgs=self.orgs,
            desk=self.campaigns,
            tables=read_table,
            clock=lambda: self.now,
            audit=self.audit,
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
            directory=self.directory,
        )

    @property
    def extra_mailboxes(self) -> MailboxesDesk:
        return MailboxesDesk(
            agents=self.agents,
            directory=self.directory,
            campaigns=self.campaign_rows,
            desk=self.mailbox,
            clock=lambda: self.now,
            audit=self.audit,
        )

    @property
    def deliverability(self) -> DeliverabilityDesk:
        return DeliverabilityDesk(
            agents=self.agents,
            mailboxes=self.mailboxes,
            directory=self.directory,
            scale=self.scale_rows,
            campaigns=self.campaign_rows,
            desk=self._campaign_desk(),
            sends=self.sends,
            follow_ups=self.follow_ups,
            txt=self.txt,
            clock=lambda: self.now,
            audit=self.audit,
        )

    @property
    def meetings(self) -> MeetingDesk:
        return MeetingDesk(
            leads=self.leads,
            campaigns=self.campaign_rows,
            handoffs=self.handoffs,
            scale=self.scale_rows,
            secrets=self.booking_secrets,
            api_public_url=API,
            clock=lambda: self.now,
            audit=self.audit,
        )

    @property
    def agency(self) -> AgencyDesk:
        return AgencyDesk(
            agents=self.agents,
            campaigns=self.campaign_rows,
            sends=self.sends,
            scale=self.scale_rows,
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
            audit=self.audit,
            campaigns=self.campaign_rows,
            leads=self.leads,
            orgs=self.orgs,
            domains=(
                None
                if self.domain_check is None
                else MailDomains(
                    check=self.domain_check, cache=self.domain_checks, clock=lambda: self.now
                )
            ),
            directory=self.directory,
            scale=self.scale_rows,
        )

    def _campaign_desk(self) -> CampaignDesk:
        return CampaignDesk(
            agents=self.agents,
            campaigns=self.campaign_rows,
            leads=self.leads,
            templates=self.templates,
            follow_ups=self.follow_ups,
            mailboxes=self.mailboxes,
            clock=lambda: self.now,
            audit=self.audit,
            orgs=self.orgs,
            directory=self.directory,
            scale=self.scale_rows,
        )

    @property
    def campaigns(self) -> CampaignDesk:
        desk = self._campaign_desk()
        desk.use_domain_gate(self.deliverability.gate)
        return desk

    @property
    def intake(self) -> IntakeDesk:
        return IntakeDesk(
            agents=self.agents,
            campaigns=self.campaign_rows,
            leads=self.leads,
            desk=self.campaigns,
            tables=read_table,
            texts=read_text,
            brain=self.brain_rows,
            usage=self.usage,
            writer=self.writer,
            clock=lambda: self.now,
            audit=self.audit,
            recorder=self.recorder,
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
            audit=self.audit,
            conversations=self.conversations if self.read_with_ai else None,
            directory=self.directory,
        )

    @property
    def conversations(self) -> ConversationDesk:
        return ConversationDesk(
            agents=self.agents,
            leads=self.leads,
            sends=self.sends,
            campaigns=self.campaign_rows,
            store=self.conversation_rows,
            handoffs=self.handoffs,
            classifier=WriterClassifier(
                writer=self.writer, usage=self.usage, clock=lambda: self.now
            ),
            sender=self.sender,
            brain=self.brain_rows,
            usage=self.usage,
            writer=self.writer,
            clock=lambda: self.now,
            audit=self.audit,
        )

    @property
    def results(self) -> CampaignResults:
        return CampaignResults(
            agents=self.agents, campaigns=self.campaign_rows, store=self.conversation_rows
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
            results=self.results,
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


class MemoryCampaigns:
    """Campaigns in memory, with the same rules as the database: one enrolment per person
    and campaign, and one active campaign per person."""

    def __init__(self, leads: MemoryLeads, sends: MemorySends) -> None:
        self.rows: dict[UUID, Campaign] = {}
        self.step_rows: dict[tuple[UUID, int], list[Step]] = {}
        self.templates: dict[tuple[UUID, UUID, int], TemplateVersion] = {}
        self.enrolment_rows: dict[UUID, Enrolment] = {}
        self.approval_rows: list[Approval] = []
        self.replies: MemoryReplies | None = None
        self._leads = leads
        self._sends = sends
        sends.campaign_leads = set()

    def _sync(self) -> None:
        assert self._sends.campaign_leads is not None
        self._sends.campaign_leads.clear()
        self._sends.campaign_leads.update(item.lead_id for item in self.enrolment_rows.values())

    async def list(self, tenant_id: UUID) -> builtins.list[Campaign]:
        return sorted(
            (item for item in self.rows.values() if item.tenant_id == tenant_id),
            key=lambda item: item.created_at,
        )

    async def get(self, tenant_id: UUID, campaign_id: UUID) -> Campaign | None:
        found = self.rows.get(campaign_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add(self, campaign: Campaign) -> None:
        self.rows[campaign.id] = campaign

    async def save(self, campaign: Campaign) -> None:
        self.rows[campaign.id] = campaign

    async def live(self, tenant_id: UUID) -> builtins.list[Campaign]:
        return [item for item in await self.list(tenant_id) if item.state == "live"]

    async def live_tenants(self) -> builtins.list[UUID]:
        return sorted({item.tenant_id for item in self.rows.values() if item.state == "live"})

    async def steps(self, tenant_id: UUID, campaign_id: UUID, version: int) -> builtins.list[Step]:
        del tenant_id
        return list(self.step_rows.get((campaign_id, version), []))

    async def set_steps(
        self, tenant_id: UUID, campaign_id: UUID, version: int, steps: builtins.list[Step]
    ) -> None:
        del tenant_id
        self.step_rows[(campaign_id, version)] = list(steps)

    async def add_template(self, template: TemplateVersion) -> None:
        key = (template.tenant_id, template.template_key, template.version)
        assert key not in self.templates, "template versions never change"
        self.templates[key] = template

    async def template(
        self, tenant_id: UUID, template_key: UUID, version: int
    ) -> TemplateVersion | None:
        return self.templates.get((tenant_id, template_key, version))

    async def latest_template(self, tenant_id: UUID, template_key: UUID) -> TemplateVersion | None:
        found = [
            item
            for (tenant, key, _), item in self.templates.items()
            if tenant == tenant_id and key == template_key
        ]
        return max(found, key=lambda item: item.version) if found else None

    def _with_lead(self, item: Enrolment) -> Enrolment:
        lead = self._leads.rows.get(item.lead_id)
        if lead is None:
            return item
        return replace(
            item,
            email=lead.email,
            name=f"{lead.first_name} {lead.last_name}".strip(),
            company=lead.company,
            org_id=lead.org_id,
        )

    async def add_enrolments(self, enrolments: builtins.list[Enrolment]) -> int:
        added = 0
        for item in enrolments:
            if any(
                other.campaign_id == item.campaign_id and other.lead_id == item.lead_id
                for other in self.enrolment_rows.values()
            ):
                continue
            self.enrolment_rows[item.id] = item
            added += 1
        self._sync()
        return added

    async def enrolments(
        self,
        tenant_id: UUID,
        campaign_id: UUID,
        *,
        states: tuple[str, ...] | None = None,
        limit: int = 500,
        offset: int = 0,
    ) -> builtins.list[Enrolment]:
        found = sorted(
            (
                item
                for item in self.enrolment_rows.values()
                if item.tenant_id == tenant_id
                and item.campaign_id == campaign_id
                and (states is None or item.state in states)
            ),
            key=lambda item: (item.position, item.created_at),
        )
        return [self._with_lead(item) for item in found[offset : offset + limit]]

    async def counts(self, tenant_id: UUID, campaign_id: UUID) -> CampaignCounts:
        found: dict[str, int] = {}
        for item in self.enrolment_rows.values():
            if item.tenant_id == tenant_id and item.campaign_id == campaign_id:
                found[item.state] = found.get(item.state, 0) + 1
        return CampaignCounts(by_state=found)

    def _active_elsewhere(self, item: Enrolment) -> bool:
        return any(
            other.lead_id == item.lead_id
            and other.campaign_id != item.campaign_id
            and other.state in ACTIVE_STATES
            for other in self.enrolment_rows.values()
        )

    async def update_enrolment(
        self, tenant_id: UUID, enrolment_id: UUID, *, now: datetime, **changes: object
    ) -> bool:
        item = self.enrolment_rows.get(enrolment_id)
        if item is None or item.tenant_id != tenant_id:
            return False
        if changes.get("state") in ACTIVE_STATES and self._active_elsewhere(item):
            return False
        self.enrolment_rows[enrolment_id] = replace(item, updated_at=now, **changes)  # type: ignore[arg-type]
        return True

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
        moved = 0
        for item in list(self.enrolment_rows.values()):
            if (
                item.tenant_id != tenant_id
                or item.campaign_id != campaign_id
                or item.state not in from_states
            ):
                continue
            if to_state in ACTIVE_STATES and self._active_elsewhere(item):
                continue
            changes: dict[str, object] = {"state": to_state, "updated_at": now}
            if to_state not in ("held", "stopped"):
                changes["reason"] = ""
                changes["rule"] = ""
            if next_due is not None:
                changes["next_due"] = next_due
            if version is not None:
                changes["campaign_version"] = version
            self.enrolment_rows[item.id] = replace(item, **changes)  # type: ignore[arg-type]
            moved += 1
        return moved

    async def active_elsewhere(
        self, tenant_id: UUID, lead_ids: builtins.list[UUID], *, campaign_id: UUID | None
    ) -> dict[UUID, str]:
        found: dict[UUID, str] = {}
        for item in self.enrolment_rows.values():
            if (
                item.tenant_id == tenant_id
                and item.lead_id in lead_ids
                and item.state in ACTIVE_STATES
                and item.campaign_id != campaign_id
            ):
                found[item.lead_id] = self.rows[item.campaign_id].name
        return found

    async def emailed_by_default(self, tenant_id: UUID, lead_ids: builtins.list[UUID]) -> set[UUID]:
        return {
            item.lead_id
            for item in self._sends.rows.values()
            if item.tenant_id == tenant_id
            and item.lead_id in lead_ids
            and not item.is_test
            and item.status not in ("failed", "skipped")
            and item.enrolment_id is None
            and item.lead_id is not None
        }

    async def replied_since(self, tenant_id: UUID, lead_id: UUID, since: datetime) -> bool:
        if self.replies is None:
            return False
        return any(
            item.tenant_id == tenant_id
            and item.lead_id == lead_id
            and not item.is_test
            and item.kind not in KEEP_GOING
            and item.received_at >= since
            for item in self.replies.rows.values()
        )

    async def settle_replies(self, tenant_id: UUID, campaign_id: UUID, *, now: datetime) -> int:
        settled = 0
        for item in list(self.enrolment_rows.values()):
            if (
                item.tenant_id != tenant_id
                or item.campaign_id != campaign_id
                or item.state not in ("scheduled", "in_sequence")
            ):
                continue
            lead = self._leads.rows.get(item.lead_id)
            status = lead.status if lead is not None else "do_not_contact"
            since = item.created_at
            if item.replies_after is not None:
                since = max(since, item.replies_after + timedelta(microseconds=1))
            if status == "replied" or await self.replied_since(tenant_id, item.lead_id, since):
                self.enrolment_rows[item.id] = replace(
                    item, state="replied", reason="Replied.", next_due=None, updated_at=now
                )
                settled += 1
            elif status != "active":
                self.enrolment_rows[item.id] = replace(
                    item,
                    state="stopped",
                    reason="Stopped: unsubscribed, bounced or marked do not contact.",
                    rule="not_stopped",
                    next_due=None,
                    updated_at=now,
                )
                settled += 1
        return settled

    async def sent_between(
        self, tenant_id: UUID, campaign_id: UUID, start: datetime, end: datetime
    ) -> tuple[int, int]:
        found = [
            item
            for item in self._sends.rows.values()
            if item.tenant_id == tenant_id
            and item.campaign_id == campaign_id
            and not item.is_test
            and item.status in ("sending", "sent", "unknown")
            and start <= item.created_at < end
        ]
        return sum(1 for item in found if item.step == 1), len(found)

    async def leads_by_email(self, tenant_id: UUID, emails: builtins.list[str]) -> dict[str, Lead]:
        wanted = set(emails)
        return {
            lead.email: lead
            for lead in self._leads.rows.values()
            if lead.tenant_id == tenant_id and lead.email in wanted
        }

    async def campaign_lead_ids(self, tenant_id: UUID) -> set[UUID]:
        return {
            item.lead_id for item in self.enrolment_rows.values() if item.tenant_id == tenant_id
        }

    async def enrolments_of(
        self, tenant_id: UUID, lead_ids: builtins.list[UUID]
    ) -> builtins.list[Enrolment]:
        wanted = set(lead_ids)
        return [
            self._with_lead(item)
            for item in self.enrolment_rows.values()
            if item.tenant_id == tenant_id and item.lead_id in wanted
        ]

    async def first_send(self, tenant_id: UUID, enrolment_id: UUID) -> Send | None:
        found = sorted(
            (
                item
                for item in self._sends.rows.values()
                if item.tenant_id == tenant_id
                and item.enrolment_id == enrolment_id
                and item.step == 1
                and not item.is_test
                and item.status == "sent"
            ),
            key=lambda item: item.created_at,
        )
        return found[0] if found else None

    async def emailed(self, tenant_id: UUID, lead_ids: builtins.list[UUID]) -> set[UUID]:
        wanted = set(lead_ids)
        return {
            item.lead_id
            for item in self._sends.rows.values()
            if item.tenant_id == tenant_id
            and item.lead_id in wanted
            and not item.is_test
            and item.status in ("sending", "sent", "unknown")
            and item.lead_id is not None
        }

    async def approvals(self, tenant_id: UUID, campaign_id: UUID) -> builtins.list[Approval]:
        return [
            item
            for item in self.approval_rows
            if item.tenant_id == tenant_id and item.campaign_id == campaign_id
        ]

    async def add_approval(self, approval: Approval) -> None:
        self.approval_rows.append(approval)

    async def reopen(
        self, tenant_id: UUID, campaign_id: UUID, checkpoints: tuple[str, ...]
    ) -> None:
        self.approval_rows = [
            item
            for item in self.approval_rows
            if not (
                item.tenant_id == tenant_id
                and item.campaign_id == campaign_id
                and item.checkpoint in checkpoints
            )
        ]


# Living lists (t_0064)


class MemoryOrgs:
    """Organizations in memory, one per key, as the database keeps them."""

    def __init__(self, leads: MemoryLeads) -> None:
        self.rows: dict[UUID, Org] = {}
        self.domains: set[tuple[UUID, str]] = set()
        self._leads = leads

    @staticmethod
    def _key(org: Org) -> str:
        return OrgKey(domain=org.domain, name_key=org.name_key, name=org.name).key

    def is_blocked(self, lead: Lead) -> bool:
        org = self.rows.get(lead.org_id) if lead.org_id is not None else None
        domain = lead.email.rpartition("@")[2].lower()
        return (org is not None and org.do_not_contact) or (lead.tenant_id, domain) in self.domains

    async def find(self, tenant_id: UUID, keys: builtins.list[OrgKey]) -> dict[str, Org]:
        wanted = {key.key for key in keys if not key.empty}
        return {
            self._key(org): org
            for org in self.rows.values()
            if org.tenant_id == tenant_id and self._key(org) in wanted
        }

    async def add(self, orgs: builtins.list[Org]) -> None:
        for org in orgs:
            taken = {
                self._key(item) for item in self.rows.values() if item.tenant_id == org.tenant_id
            }
            if self._key(org) not in taken:
                self.rows[org.id] = org

    async def get(self, tenant_id: UUID, org_id: UUID) -> Org | None:
        found = self.rows.get(org_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def by_ids(self, tenant_id: UUID, org_ids: builtins.list[UUID]) -> dict[UUID, Org]:
        return {
            org_id: self.rows[org_id]
            for org_id in org_ids
            if org_id in self.rows and self.rows[org_id].tenant_id == tenant_id
        }

    def _people(self, org_id: UUID) -> int:
        return sum(1 for lead in self._leads.rows.values() if lead.org_id == org_id)

    async def list(
        self, tenant_id: UUID, *, query: str, limit: int, offset: int
    ) -> builtins.list[Org]:
        text = query.lower()
        found = [
            replace(org, people=self._people(org.id))
            for org in self.rows.values()
            if org.tenant_id == tenant_id
            and (not text or text in org.name.lower() or text in org.domain)
        ]
        found.sort(key=lambda org: (-org.people, org.name))
        return found[offset : offset + limit]

    async def count(self, tenant_id: UUID, *, query: str) -> int:
        return len(await self.list(tenant_id, query=query, limit=100_000, offset=0))

    async def people(self, tenant_id: UUID, org_id: UUID, *, limit: int) -> builtins.list[Lead]:
        return [
            lead
            for lead in self._leads.rows.values()
            if lead.tenant_id == tenant_id and lead.org_id == org_id
        ][:limit]

    async def set_do_not_contact(
        self, tenant_id: UUID, org_id: UUID, stop: bool, *, now: datetime
    ) -> None:
        org = await self.get(tenant_id, org_id)
        if org is not None:
            self.rows[org_id] = replace(org, do_not_contact=stop, updated_at=now)

    async def blocked_domains(self, tenant_id: UUID) -> set[str]:
        return {domain for tenant, domain in self.domains if tenant == tenant_id}

    async def block_domain(
        self, tenant_id: UUID, domain: str, *, by: UUID | None, now: datetime
    ) -> None:
        self.domains.add((tenant_id, domain))

    async def unblock_domain(self, tenant_id: UUID, domain: str) -> None:
        self.domains.discard((tenant_id, domain))

    async def link(self, tenant_id: UUID, links: dict[UUID, UUID], *, now: datetime) -> None:
        for lead_id, org_id in links.items():
            lead = self._leads.rows.get(lead_id)
            if lead is not None and lead.tenant_id == tenant_id:
                self._leads.rows[lead_id] = replace(lead, org_id=org_id)


class MemoryImports:
    def __init__(self, leads: MemoryLeads) -> None:
        self.batch_rows: dict[UUID, ImportBatch] = {}
        self.source_rows: list[tuple[UUID, FieldSource]] = []
        self.profile_rows: dict[tuple[UUID, str], MappingProfile] = {}
        self._leads = leads

    async def add_batch(self, batch: ImportBatch) -> None:
        assert batch.id not in self.batch_rows
        self.batch_rows[batch.id] = batch

    async def save_batch(self, batch: ImportBatch) -> None:
        self.batch_rows[batch.id] = batch

    async def batch(self, tenant_id: UUID, batch_id: UUID) -> ImportBatch | None:
        found = self.batch_rows.get(batch_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def batches(
        self, tenant_id: UUID, *, limit: int, offset: int = 0
    ) -> builtins.list[ImportBatch]:
        found = sorted(
            (item for item in self.batch_rows.values() if item.tenant_id == tenant_id),
            key=lambda item: item.created_at,
            reverse=True,
        )
        return [replace(item, diff=()) for item in found[offset : offset + limit]]

    async def previous(
        self, tenant_id: UUID, *, source_name: str, signature: str
    ) -> ImportBatch | None:
        if not source_name and not signature:
            return None
        found = [
            item
            for item in self.batch_rows.values()
            if item.tenant_id == tenant_id
            and item.state == "applied"
            and (item.source_name == source_name if source_name else item.signature == signature)
        ]
        found.sort(key=lambda item: item.applied_at or item.created_at)
        return replace(found[-1], diff=()) if found else None

    async def leads_of(self, tenant_id: UUID, batch_id: UUID) -> builtins.list[Lead]:
        ids = {
            item.lead_id
            for tenant, item in self.source_rows
            if tenant == tenant_id and item.batch_id == batch_id
        }
        return [lead for lead in self._leads.rows.values() if lead.id in ids]

    async def add_sources(
        self, tenant_id: UUID, sources: builtins.list[FieldSource], *, now: datetime
    ) -> None:
        taken = {(item.batch_id, item.lead_id, item.field) for _, item in self.source_rows}
        for item in sources:
            key = (item.batch_id, item.lead_id, item.field)
            if key not in taken:
                taken.add(key)
                self.source_rows.append((tenant_id, item))

    async def sources(self, tenant_id: UUID, lead_id: UUID) -> builtins.list[FieldSource]:
        return [
            item
            for tenant, item in self.source_rows
            if tenant == tenant_id and item.lead_id == lead_id
        ]

    async def profile(self, tenant_id: UUID, name: str) -> MappingProfile | None:
        return self.profile_rows.get((tenant_id, name))

    async def profile_by_signature(self, tenant_id: UUID, signature: str) -> MappingProfile | None:
        found = [
            item
            for (tenant, _), item in self.profile_rows.items()
            if tenant == tenant_id and item.signature == signature
        ]
        return max(found, key=lambda item: item.updated_at) if found else None

    async def profiles(self, tenant_id: UUID) -> builtins.list[MappingProfile]:
        return sorted(
            (item for (tenant, _), item in self.profile_rows.items() if tenant == tenant_id),
            key=lambda item: item.name,
        )

    async def save_profile(self, profile: MappingProfile) -> MappingProfile:
        key = (profile.tenant_id, profile.name)
        before = self.profile_rows.get(key)
        saved = (
            profile
            if before is None
            else replace(
                before,
                signature=profile.signature,
                headers=profile.headers,
                mapping=profile.mapping,
                approved_by=profile.approved_by,
                updated_at=profile.updated_at,
            )
        )
        self.profile_rows[key] = saved
        return saved

    async def leads_by_name(
        self, tenant_id: UUID, keys: builtins.list[str]
    ) -> dict[str, builtins.list[Lead]]:
        wanted = {key for key in keys if key}
        found: dict[str, builtins.list[Lead]] = {}
        for lead in self._leads.rows.values():
            key = person_key(lead.first_name, lead.last_name)
            if lead.tenant_id == tenant_id and key in wanted:
                found.setdefault(key, []).append(lead)
        return found

    async def update_lead(
        self, tenant_id: UUID, lead_id: UUID, changes: dict[str, str], *, now: datetime
    ) -> None:
        lead = self._leads.rows.get(lead_id)
        if lead is None or lead.tenant_id != tenant_id:
            return
        allowed = {name: value for name, value in changes.items() if name in IMPORTED_DETAILS}
        self._leads.rows[lead_id] = replace(lead, **allowed)  # type: ignore[arg-type]


class MemoryDomainChecks:
    def __init__(self) -> None:
        self.rows: dict[tuple[UUID, str, date], bool] = {}

    async def get(self, tenant_id: UUID, domain: str, day: date) -> bool | None:
        return self.rows.get((tenant_id, domain, day))

    async def save(self, tenant_id: UUID, domain: str, day: date, accepts: bool) -> None:
        self.rows.setdefault((tenant_id, domain, day), accepts)


@dataclass
class FakeDomainCheck:
    """DNS in a test: these domains take no mail; every other one does. Counts the
    questions, to prove the daily cache."""

    dead: set[str] = field(default_factory=lambda: set())
    unsure: set[str] = field(default_factory=lambda: set())
    asked: list[str] = field(default_factory=lambda: [])

    def accepts_mail(self, domain: str) -> bool | None:
        self.asked.append(domain)
        if domain in self.unsure:
            return None
        return domain not in self.dead


class MemoryConversations:
    """Sam's readings of replies, the level of each kind, and campaign results, in memory,
    with the same rules as the database: one reading per reply."""

    def __init__(
        self,
        leads: MemoryLeads,
        sends: MemorySends,
        replies: MemoryReplies,
        handoffs: MemoryHandoffs,
        events: MemoryEvents,
    ) -> None:
        self.rows: dict[UUID, Review] = {}
        self.level_rows: dict[tuple[UUID, str], Autonomy] = {}
        # Confirmed meetings (t_0066), shared with `MemoryScale`.
        self.meeting_rows: dict[UUID, Meeting] = {}
        self._leads = leads
        self._sends = sends
        self._replies = replies
        self._handoffs = handoffs
        self._events = events

    def _filled(self, review: Review) -> Review:
        lead = self._leads.rows.get(review.lead_id)
        reply = self._replies.rows.get(review.reply_id)
        return replace(
            review,
            lead_email=lead.email if lead else "",
            lead_name=f"{lead.first_name} {lead.last_name}".strip() if lead else "",
            company=lead.company if lead else "",
            snippet=reply.snippet if reply else "",
            subject=reply.subject if reply else "",
            received_at=reply.received_at if reply else None,
        )

    async def add_review(self, review: Review) -> bool:
        if any(
            item.tenant_id == review.tenant_id and item.reply_id == review.reply_id
            for item in self.rows.values()
        ):
            return False
        self.rows[review.id] = review
        return True

    async def review(self, tenant_id: UUID, review_id: UUID) -> Review | None:
        found = self.rows.get(review_id)
        return self._filled(found) if found and found.tenant_id == tenant_id else None

    async def reviews(
        self, tenant_id: UUID, *, states: tuple[str, ...] | None, limit: int
    ) -> builtins.list[Review]:
        found = [
            self._filled(item)
            for item in self.rows.values()
            if item.tenant_id == tenant_id and (states is None or item.state in states)
        ]
        return sorted(found, key=lambda item: item.created_at, reverse=True)[:limit]

    async def reviews_for(
        self, tenant_id: UUID, reply_ids: builtins.list[UUID]
    ) -> dict[UUID, Review]:
        wanted = set(reply_ids)
        return {
            item.reply_id: self._filled(item)
            for item in self.rows.values()
            if item.tenant_id == tenant_id and item.reply_id in wanted
        }

    async def update_review(
        self, tenant_id: UUID, review_id: UUID, *, now: datetime, **changes: object
    ) -> None:
        self.rows[review_id] = replace(self.rows[review_id], updated_at=now, **changes)  # type: ignore[arg-type]

    async def agreement(self, tenant_id: UUID) -> dict[str, tuple[int, int]]:
        found: dict[str, tuple[int, int]] = {}
        for item in self.rows.values():
            if item.tenant_id != tenant_id or item.found.source != "ai" or item.agreed is None:
                continue
            compared, agreed = found.get(item.found.kind, (0, 0))
            found[item.found.kind] = (compared + 1, agreed + int(item.agreed))
        return found

    async def levels(self, tenant_id: UUID) -> dict[str, Autonomy]:
        return {
            kind: level for (tenant, kind), level in self.level_rows.items() if tenant == tenant_id
        }

    async def set_level(
        self, tenant_id: UUID, kind: str, level: Autonomy, *, by: UUID | None, now: datetime
    ) -> None:
        # Like the database's check: Automatic only for the three routine kinds.
        assert level != "automatic" or kind in AUTOMATIC_KINDS
        self.level_rows[(tenant_id, kind)] = level

    async def complained(self, tenant_id: UUID, lead_id: UUID) -> bool:
        by_rules = any(
            item.tenant_id == tenant_id
            and item.lead_id == lead_id
            and not item.is_test
            and item.kind == "complaint"
            for item in self._replies.rows.values()
        )
        by_sam = any(
            item.tenant_id == tenant_id
            and item.lead_id == lead_id
            and (
                item.person_kind == "complaint"
                or (
                    item.found.kind == "complaint"
                    and item.found.source == "ai"
                    and item.found.confidence >= SURE_ENOUGH
                )
            )
            for item in self.rows.values()
        )
        return by_rules or by_sam

    async def reply_thread(self, tenant_id: UUID, reply_id: UUID) -> tuple[str, str, str]:
        reply = self._replies.rows.get(reply_id)
        if reply is None or reply.tenant_id != tenant_id:
            return "", "", ""
        return reply.thread_id, reply.header_id, reply.subject

    async def answers_sent(self, tenant_id: UUID, lead_id: UUID) -> int:
        return sum(
            1
            for item in self._sends.rows.values()
            if item.tenant_id == tenant_id
            and item.lead_id == lead_id
            and item.touch > ANSWER_TOUCH
            and not item.is_test
            and item.status != "failed"
        )

    async def set_handoff_summary(self, tenant_id: UUID, handoff_id: UUID, summary: str) -> None:
        self._handoffs.rows[handoff_id] = replace(self._handoffs.rows[handoff_id], summary=summary)

    async def campaign_steps(
        self, tenant_id: UUID, campaign_id: UUID, *, booking_url: str
    ) -> builtins.list[StepStats]:
        sends = [
            item
            for item in self._sends.rows.values()
            if item.tenant_id == tenant_id
            and item.campaign_id == campaign_id
            and not item.is_test
            and item.status == "sent"
            and item.step is not None
        ]
        sent: dict[int, int] = {}
        for item in sends:
            assert item.step is not None
            sent[item.step] = sent.get(item.step, 0) + 1
        replies: dict[int, tuple[int, int]] = {}
        for reply in self._replies.rows.values():
            if (
                reply.tenant_id != tenant_id
                or reply.is_test
                or reply.kind in ("team", "auto_reply", "out_of_office", "bounce")
            ):
                continue
            before = [
                item
                for item in sends
                if item.lead_id == reply.lead_id and item.created_at <= reply.received_at
            ]
            if not before:
                continue
            step = max(before, key=lambda item: item.created_at).step
            assert step is not None
            review = next((item for item in self.rows.values() if item.reply_id == reply.id), None)
            kind = (
                review.found.kind
                if review is not None and review.found.source == "ai"
                else reply.kind
            )
            count, positive = replies.get(step, (0, 0))
            replies[step] = (count + 1, positive + int(kind in POSITIVE_KINDS))
        by_send = {item.id: item.step for item in sends}
        clicks: dict[int, int] = {}
        opened: set[tuple[int, UUID]] = set()
        for event in self._events.rows:
            step = by_send.get(event.send_id)
            if step is None or event.is_test or event.likely_scanner:
                continue
            if event.kind == "click" and same_link(event.url, booking_url):
                clicks[step] = clicks.get(step, 0) + 1
            elif event.kind == "open":
                opened.add((step, event.send_id))
        opens: dict[int, int] = {}
        for step, _ in opened:
            opens[step] = opens.get(step, 0) + 1
        meetings: dict[int, int] = {}
        for meeting in self.meeting_rows.values():
            before = [
                item
                for item in sends
                if item.lead_id == meeting.lead_id and item.created_at <= meeting.created_at
            ]
            if meeting.tenant_id == tenant_id and before:
                step = max(before, key=lambda item: item.created_at).step
                assert step is not None
                meetings[step] = meetings.get(step, 0) + 1
        return [
            StepStats(
                step=step,
                sent=sent.get(step, 0),
                replies=replies.get(step, (0, 0))[0],
                positive=replies.get(step, (0, 0))[1],
                booking_clicks=clicks.get(step, 0),
                opens=opens.get(step, 0),
                meetings=meetings.get(step, 0),
            )
            for step in sorted(set(sent) | set(replies) | set(clicks) | set(opens) | set(meetings))
        ]


# Sam at scale (t_0066)


class MemoryDirectory:
    """Extra mailboxes in memory. Each one's sign-in is a `MemoryMailboxes` of its own,
    whose rows carry the mailbox's id and sending details, as the database store's do."""

    def __init__(self) -> None:
        self.rows: dict[UUID, ExtraMailbox] = {}
        self.stores: dict[UUID, ExtraMailboxes] = {}

    async def list(self, tenant_id: UUID) -> builtins.list[ExtraMailbox]:
        return sorted(
            (item for item in self.rows.values() if item.tenant_id == tenant_id),
            key=lambda item: item.created_at,
        )

    async def get(self, tenant_id: UUID, mailbox_id: UUID) -> ExtraMailbox | None:
        row = self.rows.get(mailbox_id)
        return row if row is not None and row.tenant_id == tenant_id else None

    async def add(self, mailbox: ExtraMailbox) -> None:
        self.rows[mailbox.id] = mailbox
        self.stores[mailbox.id] = ExtraMailboxes(self, mailbox.id)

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
    ) -> None:
        row = await self.get(tenant_id, mailbox_id)
        if row is not None:
            self.rows[mailbox_id] = replace(
                row, label=label, from_name=from_name, signature=signature, daily_cap=daily_cap
            )

    async def remove(self, tenant_id: UUID, mailbox_id: UUID) -> None:
        if await self.get(tenant_id, mailbox_id) is not None:
            self.rows.pop(mailbox_id)
            self.stores.pop(mailbox_id, None)

    def store(self, mailbox_id: UUID) -> ExtraMailboxes:
        return self.stores.get(mailbox_id) or ExtraMailboxes(self, mailbox_id)

    async def readable(self, tenant_id: UUID) -> builtins.list[UUID]:
        found: builtins.list[UUID] = []
        for item in await self.list(tenant_id):
            stored = await self.store(item.id).get(tenant_id)
            if stored is not None and stored.state == "connected" and stored.can_read:
                found.append(item.id)
        return found


class ExtraMailboxes(MemoryMailboxes):
    """One extra mailbox's sign-in, only for the organization that owns it."""

    def __init__(self, directory: MemoryDirectory, mailbox_id: UUID) -> None:
        super().__init__()
        self._directory = directory
        self._id = mailbox_id

    async def get(self, tenant_id: UUID) -> StoredMailbox | None:
        details = self._directory.rows.get(self._id)
        row = self.rows.get(tenant_id)
        if details is None or details.tenant_id != tenant_id or row is None:
            return None
        return replace(
            row,
            mailbox_id=self._id,
            label=details.label,
            from_name=details.from_name,
            signature=details.signature,
            daily_cap=details.daily_cap,
        )


class FakeTxt:
    """DNS TXT answers by name. A name not listed has no records; one in `unreachable`
    could not be looked up."""

    def __init__(self, records: dict[str, list[str]] | None = None) -> None:
        self.records = dict(records or {})
        self.unreachable: set[str] = set()
        self.asked: list[str] = []

    def txt(self, name: str) -> list[str] | None:
        self.asked.append(name)
        if name in self.unreachable:
            return None
        return list(self.records.get(name, []))


class MemoryBookingSecrets:
    def __init__(self) -> None:
        self.values: dict[UUID, str] = {}

    def get(self, tenant_id: UUID) -> str | None:
        return self.values.get(tenant_id)

    def put(self, tenant_id: UUID, secret: str) -> None:
        self.values[tenant_id] = secret


class MemoryScale:
    def __init__(
        self,
        leads: MemoryLeads,
        sends: MemorySends,
        replies: MemoryReplies,
        handoffs: MemoryHandoffs,
        conversations: MemoryConversations,
    ) -> None:
        self._leads = leads
        self._sends = sends
        self._replies = replies
        self._handoffs = handoffs
        self._conversations = conversations
        self.health_rows: dict[tuple[UUID, str], Health] = {}
        self.auth_rows: dict[tuple[UUID, str, date], DomainAuth] = {}
        self.rule_rows: dict[UUID, SendingRules] = {}
        self.hooks: dict[UUID, BookingHook] = {}
        self.meeting_rows: dict[UUID, Meeting] = {}
        self.variant_rows: dict[tuple[UUID, int, int], Variant] = {}

    async def health(self, tenant_id: UUID) -> dict[str, Health]:
        return {key: row for (tenant, key), row in self.health_rows.items() if tenant == tenant_id}

    async def pause_mailbox(self, tenant_id: UUID, key: str, *, reason: str, now: datetime) -> None:
        current = self.health_rows.get((tenant_id, key))
        self.health_rows[(tenant_id, key)] = Health(
            paused_at=now, reason=reason, cleared_at=current.cleared_at if current else None
        )

    async def clear_mailbox(
        self, tenant_id: UUID, key: str, *, by: UUID | None, now: datetime
    ) -> None:
        current = self.health_rows.get((tenant_id, key))
        self.health_rows[(tenant_id, key)] = Health(
            paused_at=current.paused_at if current else None,
            reason=current.reason if current else "",
            cleared_at=now,
        )

    async def rates(self, tenant_id: UUID, mailbox_id: UUID | None, *, since: datetime) -> Rates:
        sends = [
            item
            for item in self._sends.rows.values()
            if item.tenant_id == tenant_id
            and not item.is_test
            and item.status == "sent"
            and item.mailbox_id == mailbox_id
        ]
        recent = [item for item in sends if item.created_at >= since]
        replies = [
            item
            for item in self._replies.rows.values()
            if item.tenant_id == tenant_id
            and not item.is_test
            and item.mailbox_id == mailbox_id
            and item.received_at >= since
        ]
        emailed = {item.lead_id for item in sends}
        unsubscribed = sum(
            1
            for lead in self._leads.rows.values()
            if lead.tenant_id == tenant_id and lead.status == "unsubscribed" and lead.id in emailed
        )
        return Rates(
            sends=len(recent),
            bounces=sum(1 for item in replies if item.kind == "bounce"),
            complaints=sum(1 for item in replies if item.kind == "complaint"),
            unsubscribes=unsubscribed,
        )

    async def domain_auth(self, tenant_id: UUID, domain: str, day: date) -> DomainAuth | None:
        return self.auth_rows.get((tenant_id, domain, day))

    async def save_domain_auth(
        self, tenant_id: UUID, domain: str, day: date, auth: DomainAuth
    ) -> None:
        self.auth_rows[(tenant_id, domain, day)] = auth

    async def rules(self, tenant_id: UUID) -> SendingRules:
        return self.rule_rows.get(tenant_id, SendingRules())

    async def save_rules(
        self, tenant_id: UUID, rules: SendingRules, *, by: UUID | None, now: datetime
    ) -> None:
        self.rule_rows[tenant_id] = rules

    async def hook(self, tenant_id: UUID) -> BookingHook | None:
        return self.hooks.get(tenant_id)

    async def save_hook(self, tenant_id: UUID, *, by: UUID | None, now: datetime) -> None:
        current = self.hooks.get(tenant_id)
        self.hooks[tenant_id] = BookingHook(
            created_at=current.created_at if current else now, rotated_at=now
        )

    async def add_meeting(self, meeting: Meeting) -> bool:
        if meeting.event_id and any(
            item.tenant_id == meeting.tenant_id and item.event_id == meeting.event_id
            for item in self.meeting_rows.values()
        ):
            return False
        self.meeting_rows[meeting.id] = meeting
        return True

    async def meetings(self, tenant_id: UUID, lead_ids: builtins.list[UUID]) -> set[UUID]:
        return {
            item.lead_id
            for item in self.meeting_rows.values()
            if item.tenant_id == tenant_id and item.lead_id in lead_ids
        }

    async def variants(
        self, tenant_id: UUID, campaign_id: UUID, version: int
    ) -> dict[int, Variant]:
        return {
            position: row
            for (campaign, ver, position), row in self.variant_rows.items()
            if campaign == campaign_id and ver == version and row.tenant_id == tenant_id
        }

    async def set_variant(self, variant: Variant) -> None:
        key = (variant.campaign_id, variant.campaign_version, variant.position)
        self.variant_rows[key] = variant

    async def delete_variant(
        self, tenant_id: UUID, campaign_id: UUID, version: int, position: int
    ) -> None:
        self.variant_rows.pop((campaign_id, version, position), None)

    async def arm_stats(self, tenant_id: UUID, campaign_id: UUID) -> builtins.list[ArmStats]:
        sends = [
            item
            for item in self._sends.rows.values()
            if item.tenant_id == tenant_id
            and item.campaign_id == campaign_id
            and not item.is_test
            and item.status == "sent"
            and item.variant
            and item.step is not None
        ]
        counts: dict[tuple[int, str], list[int]] = {}
        for item in sends:
            assert item.step is not None
            counts.setdefault((item.step, item.variant), [0, 0, 0, 0])[0] += 1

        def last_before(lead_id: UUID, at: datetime) -> Send | None:
            before = [item for item in sends if item.lead_id == lead_id and item.created_at <= at]
            return max(before, key=lambda item: item.created_at) if before else None

        for reply in self._replies.rows.values():
            if reply.tenant_id != tenant_id or reply.is_test:
                continue
            if reply.kind in ("team", "auto_reply", "out_of_office", "bounce"):
                continue
            send = last_before(reply.lead_id, reply.received_at)
            if send is None or send.step is None:
                continue
            row = counts.setdefault((send.step, send.variant), [0, 0, 0, 0])
            row[1] += 1
            row[2] += int(reply.kind in POSITIVE_KINDS)
        for meeting in self.meeting_rows.values():
            if meeting.tenant_id != tenant_id:
                continue
            send = last_before(meeting.lead_id, meeting.created_at)
            if send is None or send.step is None:
                continue
            counts.setdefault((send.step, send.variant), [0, 0, 0, 0])[3] += 1
        return [
            ArmStats(
                position=step,
                arm="B" if arm == "B" else "A",
                sends=row[0],
                replies=row[1],
                positive=row[2],
                meetings=row[3],
            )
            for (step, arm), row in sorted(counts.items())
        ]

    async def needs_person(self, tenant_id: UUID) -> int:
        handoffs = sum(
            1
            for item in self._handoffs.rows.values()
            if item.tenant_id == tenant_id and item.status == "new"
        )
        reviews = sum(
            1
            for item in self._conversations.rows.values()
            if item.tenant_id == tenant_id and item.state in ("waiting", "needs_you")
        )
        return handoffs + reviews
