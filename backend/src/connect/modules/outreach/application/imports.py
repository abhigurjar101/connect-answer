"""Imports: every upload kept as a batch, and a revised file compared with Sam's list
before anything changes (`domain/imports.py` decides the groups).

`preview` reads the file with the source's saved column mapping (or Sam's own reading),
compares it and keeps the comparison on the batch. Nothing about any lead changes.
`apply` takes the groups and rows a person accepted and, for each:

- new: adds the person, links their organization, and (when the import is for a campaign
  that is not running) adds them to it, held or eligible by the usual rules;
- changed and accepted conflicts: changes the details, never the status, and never the
  address of someone Sam is already emailing;
- now eligible: changes the details and runs the campaign's rules again for the
  enrolments the file released.

It never restarts or ends a sequence, never deletes, never revives anyone stopped, and
never makes a second lead for one address. The approved mapping is saved for the source.

`BatchRecorder` is what the Leads tab import and the Campaigns intake use to keep their
uploads as batches too, with where each detail came from.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.modules.outreach.application.audit import SamAudit
from connect.modules.outreach.application.batches import BatchRecorder, values_of
from connect.modules.outreach.application.campaigns import CampaignDesk
from connect.modules.outreach.application.orgs import OrgDesk
from connect.modules.outreach.application.ports import (
    AgentStore,
    CampaignStore,
    ImportStore,
    LeadStore,
)
from connect.modules.outreach.domain.campaign import ACTIVE_STATES, Campaign, Enrolment
from connect.modules.outreach.domain.imports import (
    DIFF_KINDS,
    Current,
    DiffItem,
    FieldSource,
    Held,
    ImportBatch,
    MappingProfile,
    applied_counts,
    choose,
    clean_import_mapping,
    columns_from,
    compare,
    header_signature,
    mapping_for,
    mark_applied,
    sources_for,
)
from connect.modules.outreach.domain.intake import Table
from connect.modules.outreach.domain.lead import MAX_IMPORT_ROWS, Lead, clean_email
from connect.modules.outreach.domain.materials import read_groups
from connect.modules.outreach.domain.orgs import org_key, person_key
from connect.platform.audit import AuditLog
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

MAX_SOURCE_NAME = 120
# Campaigns a re-import may add new people to.
_OPEN_STATES = ("draft", "approved", "paused")


class ImportDesk:
    def __init__(
        self,
        *,
        agents: AgentStore,
        leads: LeadStore,
        campaigns: CampaignStore,
        imports: ImportStore,
        orgs: OrgDesk,
        desk: CampaignDesk,
        tables: Callable[[str, bytes], Table],
        clock: Callable[[], datetime] | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self._agents = agents
        self._leads = leads
        self._campaigns = campaigns
        self._imports = imports
        self._orgs = orgs
        self._desk = desk
        self._tables = tables
        self._clock = clock or utcnow
        self._audit = SamAudit(audit)

    @property
    def recorder(self) -> BatchRecorder:
        return BatchRecorder(imports=self._imports, orgs=self._orgs, clock=self._clock)

    async def _hired(self, tenant_id: UUID) -> None:
        if await self._agents.get(tenant_id) is None:
            raise ConflictError("set Sam up first")

    async def _open_campaign(self, tenant_id: UUID, campaign_id: UUID) -> Campaign:
        campaign = await self._campaigns.get(tenant_id, campaign_id)
        if campaign is None:
            raise NotFoundError("that campaign was not found")
        if campaign.state not in _OPEN_STATES:
            raise ConflictError(
                "New people can join a campaign that is not running. Pause it first."
            )
        return campaign

    # Looking

    async def batches(self, tenant_id: UUID, *, limit: int, offset: int) -> list[ImportBatch]:
        return await self._imports.batches(tenant_id, limit=limit, offset=offset)

    async def batch(self, tenant_id: UUID, batch_id: UUID) -> ImportBatch:
        found = await self._imports.batch(tenant_id, batch_id)
        if found is None:
            raise NotFoundError("that import was not found")
        return found

    async def profiles(self, tenant_id: UUID) -> list[MappingProfile]:
        return await self._imports.profiles(tenant_id)

    async def sources(self, tenant_id: UUID, lead_id: UUID) -> list[FieldSource]:
        return await self._imports.sources(tenant_id, lead_id)

    # Comparing

    async def _current(self, tenant_id: UUID, leads: list[Lead]) -> dict[UUID, Current]:
        """What Sam knows about these people beyond their details."""
        unique = list({lead.id: lead for lead in leads}.values())
        if not unique:
            return {}
        ids = [lead.id for lead in unique]
        campaigns = {item.id: item for item in await self._campaigns.list(tenant_id)}
        enrolments = await self._campaigns.enrolments_of(tenant_id, ids)
        emailed = await self._campaigns.emailed(tenant_id, ids)
        names = await self._orgs.names(
            tenant_id, [lead.org_id for lead in unique if lead.org_id is not None]
        )
        blocked = await self._orgs.blocked(tenant_id, unique)
        active: dict[UUID, str] = {}
        held: dict[UUID, list[Held]] = {}
        for item in enrolments:
            campaign = campaigns.get(item.campaign_id)
            if campaign is None:
                continue
            if item.state in ACTIVE_STATES:
                active[item.lead_id] = campaign.name
            if item.current_step > 0:
                emailed.add(item.lead_id)
            if item.state == "held":
                held.setdefault(item.lead_id, []).append(
                    Held(
                        enrolment_id=item.id,
                        rule=item.rule,
                        minimum=campaign.policy.minimum_certainty,
                    )
                )
        return {
            lead.id: Current(
                lead=lead,
                org_name=names.get(lead.org_id, "") if lead.org_id is not None else "",
                emailed=lead.id in emailed,
                active_in=active.get(lead.id, ""),
                held=tuple(held.get(lead.id, [])),
                blocked=blocked.get(lead.id, ""),
            )
            for lead in unique
        }

    async def preview(
        self,
        tenant_id: UUID,
        *,
        filename: str,
        data: bytes,
        by: UUID | None,
        source_name: str = "",
        mapping: list[str] | None = None,
        campaign_id: UUID | None = None,
    ) -> ImportBatch:
        """Read a file and compare it with Sam's list. Nothing about any lead changes."""
        await self._hired(tenant_id)
        source = " ".join(source_name.split())[:MAX_SOURCE_NAME]
        if campaign_id is not None:
            await self._open_campaign(tenant_id, campaign_id)
        table = self._tables(filename, data)
        if len(table.rows) > MAX_IMPORT_ROWS:
            raise ValidationError(f"a file can hold at most {MAX_IMPORT_ROWS} people. Split it")
        signature = header_signature(table.headers)
        profile = (
            await self._imports.profile(tenant_id, source)
            if source
            else await self._imports.profile_by_signature(tenant_id, signature)
        )
        note = ""
        if mapping is not None:
            chosen = clean_import_mapping(mapping, len(table.headers))
        else:
            guessed, note = mapping_for(table, profile)
            chosen = clean_import_mapping(guessed, len(table.headers))
        columns = columns_from(chosen)
        first_line = 1 if table.made_up_headers else 2
        people = sorted(
            (
                person
                for group in read_groups(table, columns, first_line=first_line)
                for person in group.people
            ),
            key=lambda person: person.row,
        )
        emails = sorted({person.email.lower() for person in people if person.email})
        by_email_leads = await self._campaigns.leads_by_email(tenant_id, emails)
        named = await self._imports.leads_by_name(
            tenant_id,
            [person_key(person.first_name, person.last_name) for person in people],
        )
        previous = await self._imports.previous(
            tenant_id, source_name=source, signature="" if source else signature
        )
        before = await self._imports.leads_of(tenant_id, previous.id) if previous else []
        everyone = [
            *by_email_leads.values(),
            *(lead for found in named.values() for lead in found),
            *before,
        ]
        current = await self._current(tenant_id, everyone)
        blocked = await self._orgs.blocked_keys(
            tenant_id, [org_key(person.email, person.company) for person in people]
        )
        comparison = compare(
            people,
            by_email={email: current[lead.id] for email, lead in by_email_leads.items()},
            by_name={
                key: [current[lead.id] for lead in found] for key, found in named.items() if key
            },
            previous=[current[lead.id] for lead in before],
            blocked=blocked,
            mapped=frozenset(name for name in chosen if name),
        )
        batch = ImportBatch(
            id=new_id(),
            tenant_id=tenant_id,
            origin="imports",
            filename=filename.strip()[:255],
            state="preview",
            created_at=self._clock(),
            created_by=by,
            counts=comparison.counts,
            source_name=source,
            signature=signature,
            profile_id=profile.id if profile is not None and mapping is None else None,
            campaign_id=campaign_id,
            headers=table.headers,
            mapping=tuple(chosen),
            structure_note=note,
            diff=comparison.items,
        )
        await self._imports.add_batch(batch)
        await self._audit(
            "imports.preview",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_import_batch",
            target_id=str(batch.id),
            **{kind: comparison.counts.get(kind, 0) for kind in DIFF_KINDS},
            saved_mapping=profile is not None and mapping is None,
            columns_changed=bool(note),
        )
        return batch

    # Applying

    async def apply(
        self,
        tenant_id: UUID,
        batch_id: UUID,
        *,
        by: UUID | None,
        groups: list[str],
        keys: list[str],
    ) -> ImportBatch:
        """Apply what a person accepted: whole groups, single rows, or both."""
        batch = await self.batch(tenant_id, batch_id)
        if batch.state == "applied":
            raise ConflictError("This import was already applied. Upload the file again.")
        campaign = (
            await self._open_campaign(tenant_id, batch.campaign_id)
            if batch.campaign_id is not None
            else None
        )
        chosen = choose(batch.diff, groups=groups, keys=keys)
        now = self._clock()
        done: set[str] = set()
        new_leads: list[tuple[Lead, DiffItem]] = []
        touched: dict[UUID, Lead] = {}
        released: set[UUID] = set()
        # Taken again now: the list may have changed since the comparison.
        wanted = sorted(
            {item.email for item in chosen}
            | {item.values.get("email", "") for item in chosen if item.values.get("email")}
        )
        taken = await self._campaigns.leads_by_email(tenant_id, wanted)
        emailed = await self._campaigns.emailed(
            tenant_id, [item.lead_id for item in chosen if item.lead_id is not None]
        )
        for item in chosen:
            if item.kind == "new":
                lead = self._new_lead(tenant_id, item, now=now)
                if lead is None or lead.email in taken:
                    continue
                taken[lead.email] = lead
                new_leads.append((lead, item))
                done.add(item.key)
                continue
            if item.lead_id is None:
                continue
            lead = await self._leads.get(tenant_id, item.lead_id)
            if lead is None or lead.status != "active":
                continue
            changes = {change.field: change.after for change in item.changes}
            if "email" in changes:
                new_email = changes["email"]
                elsewhere = await self._campaigns.enrolments_of(tenant_id, [lead.id])
                busy = lead.id in emailed or any(
                    enrolment.state in ACTIVE_STATES for enrolment in elsewhere
                )
                if busy or new_email in taken:
                    # Never change the address of someone being emailed.
                    del changes["email"]
                else:
                    taken[new_email] = lead
            if item.moved:
                changes["moved"] = item.moved
            await self._imports.update_lead(tenant_id, lead.id, changes, now=now)
            updated = await self._leads.get(tenant_id, lead.id)
            if updated is not None:
                touched[lead.id] = updated
            released.update(item.release)
            done.add(item.key)
        if new_leads:
            await self._leads.add([lead for lead, _ in new_leads])
        # Organizations follow the details: new people, and anyone whose company changed.
        await self._orgs.link(
            tenant_id,
            [lead for lead, _ in new_leads]
            + [
                replace(lead, org_id=None)
                for lead in touched.values()
                if any(
                    change.field in ("company", "email")
                    for item in chosen
                    if item.lead_id == lead.id
                    for change in item.changes
                )
            ],
        )
        await self._release(tenant_id, released, now=now)
        if campaign is not None and new_leads:
            await self._enrol(tenant_id, campaign, [lead for lead, _ in new_leads], now=now)
        diff = mark_applied(batch.diff, done)
        await self._keep_sources(tenant_id, batch, diff, new_leads, now=now)
        profile_id = batch.profile_id
        if batch.source_name:
            saved = await self._imports.save_profile(
                MappingProfile(
                    id=new_id(),
                    tenant_id=tenant_id,
                    name=batch.source_name,
                    signature=batch.signature,
                    headers=batch.headers,
                    mapping=batch.mapping,
                    created_at=now,
                    updated_at=now,
                    approved_by=by,
                )
            )
            profile_id = saved.id
        applied = applied_counts(diff)
        counts = dict(batch.counts)
        counts.update({f"applied_{kind}": count for kind, count in applied.items()})
        result = replace(
            batch,
            state="applied",
            diff=diff,
            counts=counts,
            applied_by=by,
            applied_at=now,
            profile_id=profile_id,
        )
        await self._imports.save_batch(result)
        await self._audit(
            "imports.apply",
            by=by,
            tenant_id=tenant_id,
            target_type="sales_import_batch",
            target_id=str(batch.id),
            **{f"applied_{kind}": count for kind, count in sorted(applied.items())},
            campaign=str(batch.campaign_id) if batch.campaign_id else "",
        )
        return result

    @staticmethod
    def _new_lead(tenant_id: UUID, item: DiffItem, *, now: datetime) -> Lead | None:
        values = item.values
        try:
            email = clean_email(values.get("email", item.email))
        except ValidationError:
            return None
        return Lead(
            id=new_id(),
            tenant_id=tenant_id,
            email=email,
            first_name=values.get("first_name", "")[:80],
            last_name=values.get("last_name", "")[:80],
            company=values.get("company", "")[:160],
            status="active",
            source="file",
            created_at=now,
            title=values.get("title", "")[:120],
            phone=values.get("phone", "")[:40],
            website=values.get("website", "")[:200],
            city=values.get("city", "")[:80],
            industry=values.get("industry", "")[:80],
            notes=" ".join(values.get("notes", "").split())[:500],
            certainty=values.get("certainty", ""),
            moved=item.moved,
        )

    async def _release(self, tenant_id: UUID, released: set[UUID], *, now: datetime) -> None:
        """Enrolments the file released go back to be checked; the campaign's rules decide
        again. Only held ones: a running or finished one is never touched."""
        if not released:
            return
        campaigns: set[UUID] = set()
        for campaign in await self._campaigns.list(tenant_id):
            for item in await self._campaigns.enrolments(
                tenant_id, campaign.id, states=("held",), limit=100_000
            ):
                if item.id in released:
                    await self._campaigns.update_enrolment(
                        tenant_id, item.id, now=now, state="staged", reason="", rule=""
                    )
                    campaigns.add(campaign.id)
        for campaign_id in campaigns:
            found = await self._campaigns.get(tenant_id, campaign_id)
            if found is not None and found.state != "completed":
                await self._desk.recheck(tenant_id, found)

    async def _enrol(
        self, tenant_id: UUID, campaign: Campaign, leads: list[Lead], *, now: datetime
    ) -> None:
        counts = await self._campaigns.counts(tenant_id, campaign.id)
        start = sum(counts.by_state.values())
        await self._campaigns.add_enrolments(
            [
                Enrolment(
                    id=new_id(),
                    tenant_id=tenant_id,
                    campaign_id=campaign.id,
                    lead_id=lead.id,
                    state="staged",
                    reason="",
                    rule="",
                    current_step=0,
                    next_due=None,
                    campaign_version=campaign.version,
                    position=start + index,
                    created_at=now,
                    updated_at=now,
                )
                for index, lead in enumerate(leads, start=1)
            ]
        )
        await self._desk.recheck(tenant_id, campaign)

    async def _keep_sources(
        self,
        tenant_id: UUID,
        batch: ImportBatch,
        diff: tuple[DiffItem, ...],
        new_leads: builtins.list[tuple[Lead, DiffItem]],
        *,
        now: datetime,
    ) -> None:
        """Where each detail came from, for everyone this file named: new people added,
        and people Sam already had (changed or not). This is also how the next file from
        the same source knows who is missing."""
        sources: list[FieldSource] = []
        for lead, item in new_leads:
            sources.extend(sources_for(lead.id, batch.id, item.values, values_of(lead)))
        for item in diff:
            if item.lead_id is None or item.kind == "missing":
                continue
            lead = await self._leads.get(tenant_id, item.lead_id)
            if lead is None:
                continue
            sources.extend(sources_for(lead.id, batch.id, item.values, values_of(lead)))
        if sources:
            await self._imports.add_sources(tenant_id, sources, now=now)
