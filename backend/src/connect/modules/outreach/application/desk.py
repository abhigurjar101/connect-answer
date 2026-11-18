"""What a tenant's people do with Sam: hire it, set it up, keep leads, write the email.

The caller has already checked that the person belongs to the tenant. Hiring Sam and
changing its settings are for the tenant's administrators. Anyone in the tenant can work
the leads and the email.

Nothing here sends email. Sending, replies and the schedule are a later slice.
"""

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from uuid import UUID

from connect.modules.outreach.application.ports import (
    AgentStore,
    FollowUpStore,
    GroupStore,
    LeadStore,
    MailboxStore,
    TemplateStore,
)
from connect.modules.outreach.domain.agent import MAX_TOUCHES, SalesAgent, Settings
from connect.modules.outreach.domain.checklist import Checklist, build_checklist
from connect.modules.outreach.domain.groups import (
    MAX_GROUP_CHANGE,
    MAX_GROUPS,
    MAX_TEMPLATES,
    Group,
    SavedTemplate,
    clean_name,
)
from connect.modules.outreach.domain.intake import Table, guess_mapping, prepare
from connect.modules.outreach.domain.lead import (
    LEAD_STATUSES,
    MAX_INVALID_SHOWN,
    InvalidRow,
    Lead,
    LeadDetails,
    LeadSource,
    parse_csv,
)
from connect.modules.outreach.domain.template import EmailTemplate, Preview, render
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

MAX_PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class Actor:
    user_id: UUID
    administrator: bool


@dataclass(frozen=True, slots=True)
class Overview:
    """Sam for one tenant. `agent` is None until Sam is hired."""

    agent: SalesAgent | None
    checklist: Checklist | None
    active_leads: int
    stopped_leads: int
    template_saved: bool


@dataclass(frozen=True, slots=True)
class LeadPage:
    items: list[Lead]
    total: int


@dataclass(frozen=True, slots=True)
class ImportResult:
    added: int
    # Already in the tenant's list and still contactable.
    duplicates: int
    # Already in the list as do-not-contact, unsubscribed or bounced. Never re-added.
    suppressed: int
    # The same address more than once in the file.
    repeated: int
    invalid_total: int
    invalid: tuple[InvalidRow, ...]
    # Details filled in by guessing, by detail.
    guessed: dict[str, int] = field(default_factory=lambda: {})
    # Leads still missing a first name or company.
    incomplete: int = 0
    # Addresses that belong to a team, such as info@.
    shared_inboxes: int = 0
    # The group the new leads were put in, if any.
    group: Group | None = None


@dataclass(frozen=True, slots=True)
class FilePreview:
    kind: str
    headers: tuple[str, ...]
    sample: tuple[tuple[str, ...], ...]
    rows: int
    mapping: list[str]
    made_up_headers: bool


class SalesDesk:
    def __init__(
        self,
        *,
        agents: AgentStore,
        leads: LeadStore,
        templates: TemplateStore,
        mailboxes: MailboxStore,
        follow_ups: FollowUpStore,
        groups: GroupStore,
        files: Callable[[str, bytes], Table] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._agents = agents
        self._leads = leads
        self._templates = templates
        self._mailboxes = mailboxes
        self._follow_ups = follow_ups
        self._groups = groups
        self._files = files
        self._clock = clock or utcnow

    # Sam

    async def overview(self, tenant_id: UUID) -> Overview:
        agent = await self._agents.get(tenant_id)
        active = await self._leads.count(tenant_id, query="", status="active")
        total = await self._leads.count(tenant_id, query="", status=None)
        saved = await self._templates.get(tenant_id) is not None
        mailbox = await self._mailboxes.get(tenant_id)
        connected = mailbox is not None and mailbox.state == "connected"
        return Overview(
            agent=agent,
            checklist=None
            if agent is None
            else build_checklist(
                settings=agent.settings,
                active_leads=active,
                template_saved=saved,
                mailbox_connected=connected,
            ),
            active_leads=active,
            stopped_leads=total - active,
            template_saved=saved,
        )

    async def hire(self, actor: Actor, tenant_id: UUID, *, business_name: str) -> SalesAgent:
        """Hire Sam with safe defaults: manual mode and test mode on. Hiring twice
        changes nothing."""
        self._administrator(actor, "hire Sam")
        existing = await self._agents.get(tenant_id)
        if existing is not None:
            return existing
        now = self._clock()
        agent = SalesAgent(
            tenant_id=tenant_id,
            hired_at=now,
            hired_by=actor.user_id,
            settings=Settings(business_name=" ".join(business_name.split())[:120]),
        )
        await self._agents.save(agent, now=now)
        return agent

    async def update_settings(
        self, actor: Actor, tenant_id: UUID, settings: Settings
    ) -> SalesAgent:
        self._administrator(actor, "change Sam's settings")
        agent = await self._hired(tenant_id)
        if settings.test_mode and not settings.test_address:
            raise ValidationError("enter the address that test emails go to")
        changed = SalesAgent(
            tenant_id=agent.tenant_id,
            hired_at=agent.hired_at,
            hired_by=agent.hired_by,
            # Start and Pause own the switch. Manual mode or test mode switches it off.
            settings=replace(
                settings,
                running=agent.settings.running
                and settings.mode == "automatic"
                and not settings.test_mode,
                summary_sent_on=agent.settings.summary_sent_on,
            ),
        )
        await self._agents.save(changed, now=self._clock())
        return changed

    # Leads

    async def leads(
        self,
        tenant_id: UUID,
        *,
        query: str,
        status: str | None,
        limit: int,
        offset: int,
        group_id: UUID | None = None,
        needs: bool = False,
    ) -> LeadPage:
        await self._hired(tenant_id)
        if status is not None and status not in LEAD_STATUSES:
            raise ValidationError("unknown lead status")
        text = query.strip()
        return LeadPage(
            items=await self._leads.list(
                tenant_id,
                query=text,
                status=status,
                limit=min(max(limit, 1), MAX_PAGE_SIZE),
                offset=max(offset, 0),
                group_id=group_id,
                needs=needs,
            ),
            total=await self._leads.count(
                tenant_id, query=text, status=status, group_id=group_id, needs=needs
            ),
        )

    async def update_lead(
        self,
        tenant_id: UUID,
        lead_id: UUID,
        details: LeadDetails,
        *,
        template_id: UUID | None,
    ) -> Lead:
        """Change a lead's details. The address cannot change: a new address is a new lead.
        A guessed detail the person changes is no longer marked as guessed."""
        lead = await self._lead(tenant_id, lead_id)
        if details.email != lead.email:
            raise ValidationError("the address cannot change. Add a new lead instead")
        if template_id is not None:
            await self._saved(tenant_id, template_id)
        kept = tuple(
            name for name in lead.guessed if getattr(details, name, "") == getattr(lead, name, "")
        )
        await self._leads.update(
            tenant_id,
            lead_id,
            replace(details, guessed=kept),
            template_id=template_id,
            now=self._clock(),
        )
        return await self._lead(tenant_id, lead_id)

    def _table(self, filename: str, data: bytes) -> Table:
        if self._files is None:
            raise ValidationError("files cannot be read here yet")
        return self._files(filename, data)

    async def preview_file(self, tenant_id: UUID, *, filename: str, data: bytes) -> FilePreview:
        """What is in a file, and which column Sam thinks holds what, before importing."""
        await self._hired(tenant_id)
        table = self._table(filename, data)
        return FilePreview(
            kind=table.kind,
            headers=table.headers,
            sample=table.rows[:5],
            rows=len(table.rows),
            mapping=guess_mapping(table.headers, table.rows),
            made_up_headers=table.made_up_headers,
        )

    async def import_file(
        self,
        tenant_id: UUID,
        *,
        filename: str,
        data: bytes,
        mapping: list[str] | None,
        fill_gaps: bool,
        group_id: UUID | None = None,
        new_group: str = "",
    ) -> ImportResult:
        """Add the usable rows of a file. Leads already in the list are skipped, stopped
        ones stay stopped, and the new ones can go straight into a group."""
        await self._hired(tenant_id)
        table = self._table(filename, data)
        chosen = mapping if mapping is not None else guess_mapping(table.headers, table.rows)
        prepared = prepare(table, chosen, fill_gaps=fill_gaps)
        group = None
        if group_id is not None:
            group = await self._group(tenant_id, group_id)
        elif new_group.strip():
            group = await self.add_group(tenant_id, name=new_group, template_id=None)
        known = await self._leads.known_emails(tenant_id, [row.email for row in prepared.rows])
        now = self._clock()
        fresh = [
            self._new(tenant_id, row, source="file", now=now)
            for row in prepared.rows
            if row.email not in known
        ]
        if fresh:
            await self._leads.add(fresh)
        if group is not None:
            # Leads already in the list, and still contactable, join the group too.
            ids = [lead.id for lead in fresh] + await self._leads.ids_for(
                tenant_id, [email for email, status in known.items() if status == "active"]
            )
            await self._groups.add_members(tenant_id, group.id, ids, now=now)
            group = await self._group(tenant_id, group.id)
        duplicates = sum(1 for status in known.values() if status == "active")
        return ImportResult(
            added=len(fresh),
            duplicates=duplicates,
            suppressed=len(known) - duplicates,
            repeated=prepared.repeated,
            invalid_total=len(prepared.invalid),
            invalid=prepared.invalid[:MAX_INVALID_SHOWN],
            guessed=prepared.guessed,
            incomplete=prepared.incomplete,
            shared_inboxes=prepared.shared_inboxes,
            group=group,
        )

    async def add_lead(self, tenant_id: UUID, details: LeadDetails) -> Lead:
        await self._hired(tenant_id)
        known = await self._leads.known_emails(tenant_id, [details.email])
        if details.email in known:
            if known[details.email] == "active":
                raise ConflictError("this lead is already in your list")
            raise ConflictError("this address is marked do not contact, so it was not added")
        lead = self._new(tenant_id, details, source="manual", now=self._clock())
        await self._leads.add([lead])
        return lead

    async def import_leads(self, tenant_id: UUID, text: str) -> ImportResult:
        """Add the usable rows of a CSV file. A lead the tenant already has is skipped,
        and one that was stopped (do not contact, unsubscribed, bounced) stays stopped."""
        await self._hired(tenant_id)
        parsed = parse_csv(text)
        known = await self._leads.known_emails(tenant_id, [row.email for row in parsed.rows])
        now = self._clock()
        fresh = [
            self._new(tenant_id, row, source="import", now=now)
            for row in parsed.rows
            if row.email not in known
        ]
        if fresh:
            await self._leads.add(fresh)
        duplicates = sum(1 for status in known.values() if status == "active")
        return ImportResult(
            added=len(fresh),
            duplicates=duplicates,
            suppressed=len(known) - duplicates,
            repeated=parsed.repeated,
            invalid_total=len(parsed.invalid),
            invalid=parsed.invalid[:MAX_INVALID_SHOWN],
        )

    async def set_do_not_contact(self, tenant_id: UUID, lead_id: UUID, *, stop: bool) -> Lead:
        """Stop Sam writing to a lead, or let it again. A lead who unsubscribed or whose
        address bounced cannot be switched back on by hand."""
        lead = await self._lead(tenant_id, lead_id)
        if lead.status in ("unsubscribed", "bounced"):
            raise ConflictError("this lead unsubscribed or bounced and cannot be changed")
        wanted = "do_not_contact" if stop else "active"
        if lead.status != wanted:
            await self._leads.set_status(tenant_id, lead_id, wanted, now=self._clock())
        return await self._lead(tenant_id, lead_id)

    # The email

    async def template(self, tenant_id: UUID) -> EmailTemplate | None:
        await self._hired(tenant_id)
        return await self._templates.get(tenant_id)

    async def save_template(
        self, actor: Actor, tenant_id: UUID, template: EmailTemplate
    ) -> EmailTemplate:
        await self._hired(tenant_id)
        await self._templates.save(tenant_id, template, by=actor.user_id, now=self._clock())
        return template

    async def follow_ups(self, tenant_id: UUID) -> dict[int, EmailTemplate]:
        await self._hired(tenant_id)
        return await self._follow_ups.all(tenant_id)

    async def save_follow_up(self, tenant_id: UUID, touch: int, template: EmailTemplate) -> None:
        """Keep the email sent as step `touch` (2 or more). Steps must be in order, so
        a step cannot be saved before the one before it."""
        await self._hired(tenant_id)
        if not 2 <= touch <= MAX_TOUCHES:
            raise ValidationError(f"follow-ups are steps 2 to {MAX_TOUCHES}")
        if touch > 2 and touch - 1 not in await self._follow_ups.all(tenant_id):
            raise ValidationError("add the earlier follow-ups first")
        await self._follow_ups.save(tenant_id, touch, template, now=self._clock())

    async def delete_follow_up(self, tenant_id: UUID, touch: int) -> None:
        """Remove a step and every step after it, so the sequence has no gap."""
        await self._hired(tenant_id)
        for step in await self._follow_ups.all(tenant_id):
            if step >= touch:
                await self._follow_ups.delete(tenant_id, step)

    # Several emails

    async def templates(self, tenant_id: UUID) -> list[SavedTemplate]:
        await self._hired(tenant_id)
        return await self._templates.all(tenant_id)

    async def _saved(self, tenant_id: UUID, template_id: UUID) -> SavedTemplate:
        found = await self._templates.by_id(tenant_id, template_id)
        if found is None:
            raise NotFoundError("that email was not found")
        return found

    async def _name_free(self, tenant_id: UUID, name: str, *, keep: UUID | None = None) -> None:
        for item in await self._templates.all(tenant_id):
            if item.name.lower() == name.lower() and item.id != keep:
                raise ConflictError("another email already has that name")

    async def add_template(
        self, tenant_id: UUID, *, name: str, template: EmailTemplate
    ) -> SavedTemplate:
        """Keep another email, up to 10. The first one kept is the default."""
        await self._hired(tenant_id)
        cleaned = clean_name(name, what="email")
        existing = await self._templates.all(tenant_id)
        if len(existing) >= MAX_TEMPLATES:
            raise ConflictError(f"you can keep at most {MAX_TEMPLATES} emails. Remove one first")
        await self._name_free(tenant_id, cleaned)
        now = self._clock()
        saved = SavedTemplate(
            id=new_id(),
            tenant_id=tenant_id,
            name=cleaned,
            subject=template.subject,
            body=template.body,
            is_default=not existing,
            created_at=now,
            updated_at=now,
        )
        await self._templates.add(saved)
        return saved

    async def update_template(
        self, tenant_id: UUID, template_id: UUID, *, name: str, template: EmailTemplate
    ) -> SavedTemplate:
        await self._hired(tenant_id)
        await self._saved(tenant_id, template_id)
        cleaned = clean_name(name, what="email")
        await self._name_free(tenant_id, cleaned, keep=template_id)
        await self._templates.update(
            tenant_id,
            template_id,
            name=cleaned,
            subject=template.subject,
            body=template.body,
            now=self._clock(),
        )
        return await self._saved(tenant_id, template_id)

    async def delete_template(self, tenant_id: UUID, template_id: UUID) -> None:
        """Remove an email. Leads and groups that used it fall back to the default."""
        await self._hired(tenant_id)
        if (await self._saved(tenant_id, template_id)).is_default:
            raise ConflictError("make another email the default before removing this one")
        await self._templates.remove(tenant_id, template_id)

    async def make_default(self, tenant_id: UUID, template_id: UUID) -> SavedTemplate:
        await self._hired(tenant_id)
        await self._saved(tenant_id, template_id)
        await self._templates.make_default(tenant_id, template_id)
        return await self._saved(tenant_id, template_id)

    # Groups

    async def groups(self, tenant_id: UUID) -> list[Group]:
        await self._hired(tenant_id)
        return await self._groups.all(tenant_id)

    async def _group(self, tenant_id: UUID, group_id: UUID) -> Group:
        found = await self._groups.by_id(tenant_id, group_id)
        if found is None:
            raise NotFoundError("that group was not found")
        return found

    async def _group_fields(
        self, tenant_id: UUID, name: str, template_id: UUID | None, *, keep: UUID | None = None
    ) -> str:
        cleaned = clean_name(name, what="group")
        for item in await self._groups.all(tenant_id):
            if item.name.lower() == cleaned.lower() and item.id != keep:
                raise ConflictError("another group already has that name")
        if template_id is not None:
            await self._saved(tenant_id, template_id)
        return cleaned

    async def add_group(self, tenant_id: UUID, *, name: str, template_id: UUID | None) -> Group:
        await self._hired(tenant_id)
        if len(await self._groups.all(tenant_id)) >= MAX_GROUPS:
            raise ConflictError(f"you can have at most {MAX_GROUPS} groups")
        cleaned = await self._group_fields(tenant_id, name, template_id)
        group = Group(
            id=new_id(),
            tenant_id=tenant_id,
            name=cleaned,
            template_id=template_id,
            created_at=self._clock(),
        )
        await self._groups.add(group)
        return group

    async def update_group(
        self, tenant_id: UUID, group_id: UUID, *, name: str, template_id: UUID | None
    ) -> Group:
        await self._hired(tenant_id)
        await self._group(tenant_id, group_id)
        cleaned = await self._group_fields(tenant_id, name, template_id, keep=group_id)
        await self._groups.update(tenant_id, group_id, name=cleaned, template_id=template_id)
        return await self._group(tenant_id, group_id)

    async def delete_group(self, tenant_id: UUID, group_id: UUID) -> None:
        """Remove the group. Its leads stay in the list."""
        await self._hired(tenant_id)
        await self._group(tenant_id, group_id)
        await self._groups.remove(tenant_id, group_id)

    async def groups_of(self, tenant_id: UUID, lead_ids: list[UUID]) -> dict[UUID, list[UUID]]:
        return await self._groups.groups_of(tenant_id, lead_ids)

    async def change_members(
        self, tenant_id: UUID, group_id: UUID, lead_ids: list[UUID], *, add: bool
    ) -> int:
        await self._hired(tenant_id)
        await self._group(tenant_id, group_id)
        unique = list(dict.fromkeys(lead_ids))
        if len(unique) > MAX_GROUP_CHANGE:
            raise ValidationError(f"change at most {MAX_GROUP_CHANGE} leads at a time")
        if add:
            return await self._groups.add_members(tenant_id, group_id, unique, now=self._clock())
        return await self._groups.remove_members(tenant_id, group_id, unique)

    async def preview(
        self, tenant_id: UUID, *, lead_id: UUID | None, template_id: UUID | None = None
    ) -> Preview:
        """The saved email as one lead would get it. With no lead named, the first
        contactable lead is used."""
        agent = await self._hired(tenant_id)
        template = await self._templates.get(tenant_id)
        if template_id is not None:
            chosen = await self._saved(tenant_id, template_id)
            template = EmailTemplate(subject=chosen.subject, body=chosen.body)
        if template is None:
            raise NotFoundError("save the email first")
        lead = (
            await self._leads.first_active(tenant_id)
            if lead_id is None
            else await self._lead(tenant_id, lead_id)
        )
        if lead is None:
            raise NotFoundError("add a lead to see a preview")
        return render(template, lead=lead, settings=agent.settings)

    # Helpers

    @staticmethod
    def _administrator(actor: Actor, action: str) -> None:
        if not actor.administrator:
            raise PermissionDeniedError(f"only a tenant administrator can {action}")

    async def _hired(self, tenant_id: UUID) -> SalesAgent:
        agent = await self._agents.get(tenant_id)
        if agent is None:
            raise ConflictError("hire Sam first")
        return agent

    async def _lead(self, tenant_id: UUID, lead_id: UUID) -> Lead:
        lead = await self._leads.get(tenant_id, lead_id)
        if lead is None:
            raise NotFoundError("lead not found")
        return lead

    @staticmethod
    def _new(tenant_id: UUID, details: LeadDetails, *, source: LeadSource, now: datetime) -> Lead:
        return Lead(
            id=new_id(),
            tenant_id=tenant_id,
            email=details.email,
            first_name=details.first_name,
            last_name=details.last_name,
            company=details.company,
            status="active",
            source=source,
            created_at=now,
            title=details.title,
            phone=details.phone,
            website=details.website,
            city=details.city,
            industry=details.industry,
            notes=details.notes,
            guessed=details.guessed,
        )
