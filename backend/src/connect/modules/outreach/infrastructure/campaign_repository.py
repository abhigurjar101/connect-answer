"""SQL storage for campaigns (t_0063). Every query names the tenant; the database is the
organization's own (ADR-002)."""

from __future__ import annotations

import builtins
import json
from datetime import date, datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.outreach.application.ports import CampaignCounts
from connect.modules.outreach.domain.campaign import (
    ACTIVE_STATES,
    SENDING_STATES,
    ApplyTo,
    Approval,
    Campaign,
    CampaignState,
    Certainty,
    ContentMode,
    DelayUnit,
    Enrolment,
    EnrolmentState,
    Policy,
    Purpose,
    Step,
    TemplateVersion,
)
from connect.modules.outreach.domain.lead import Lead
from connect.modules.outreach.domain.replies import KEEP_GOING
from connect.modules.outreach.domain.sending import Send
from connect.modules.outreach.infrastructure.models import (
    SalesCampaignApprovalRow,
    SalesCampaignRow,
    SalesCampaignStepRow,
    SalesEnrolmentRow,
    SalesLeadRow,
    SalesReplyRow,
    SalesSendRow,
    SalesTemplateVersionRow,
)
from connect.modules.outreach.infrastructure.repository import lead_of, send_of
from connect.platform.common.ids import new_id


def policy_json(policy: Policy) -> dict[str, Any]:
    return {
        "new_per_day": policy.new_per_day,
        "total_per_day": policy.total_per_day,
        "send_days": list(policy.send_days),
        "holidays": [day.isoformat() for day in policy.holidays],
        "start_on": policy.start_on.isoformat() if policy.start_on else None,
        "end_on": policy.end_on.isoformat() if policy.end_on else None,
        "org_limit": policy.org_limit,
        "minimum_certainty": policy.minimum_certainty,
    }


def policy_from(data: dict[str, Any]) -> Policy:
    def day(value: object) -> date | None:
        return date.fromisoformat(value) if isinstance(value, str) and value else None

    holidays = [date.fromisoformat(item) for item in data.get("holidays", []) if item]
    return Policy(
        new_per_day=int(data.get("new_per_day", 5)),
        total_per_day=int(data.get("total_per_day", 25)),
        send_days=tuple(int(item) for item in data.get("send_days", [0, 1, 2, 3, 4])),
        holidays=tuple(holidays),
        start_on=day(data.get("start_on")),
        end_on=day(data.get("end_on")),
        org_limit=int(data.get("org_limit", 1)),
        minimum_certainty=cast(Certainty, data.get("minimum_certainty", "pattern")),
    )


def _campaign(row: SalesCampaignRow) -> Campaign:
    return Campaign(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        purpose=cast(Purpose, row.purpose),
        audience_rule=row.audience_rule,
        mailbox=row.mailbox,
        policy=policy_from(row.policy),
        content_mode=cast(ContentMode, row.content_mode),
        state=cast(CampaignState, row.state),
        version=row.version,
        second_approver_required=row.second_approver_required,
        closure_wait=row.closure_wait,
        closure_unit=cast(DelayUnit, row.closure_unit),
        created_at=row.created_at,
        updated_at=row.updated_at,
        created_by=row.created_by,
        launched_at=row.launched_at,
        hold_reason=row.hold_reason,
        ai_written=row.ai_written,
        apply_to=cast(ApplyTo, row.apply_to),
        thread_follow_ups=row.thread_follow_ups,
        strategy=json.dumps(row.strategy) if row.strategy else "",
    )


def _values(campaign: Campaign) -> dict[str, Any]:
    return {
        "name": campaign.name,
        "purpose": campaign.purpose,
        "audience_rule": campaign.audience_rule,
        "mailbox": campaign.mailbox,
        "policy": policy_json(campaign.policy),
        "content_mode": campaign.content_mode,
        "state": campaign.state,
        "version": campaign.version,
        "second_approver_required": campaign.second_approver_required,
        "closure_wait": campaign.closure_wait,
        "closure_unit": campaign.closure_unit,
        "hold_reason": campaign.hold_reason,
        "ai_written": campaign.ai_written,
        "apply_to": campaign.apply_to,
        "updated_at": campaign.updated_at,
        "launched_at": campaign.launched_at,
        "thread_follow_ups": campaign.thread_follow_ups,
        "strategy": json.loads(campaign.strategy) if campaign.strategy else {},
    }


def _template(row: SalesTemplateVersionRow) -> TemplateVersion:
    return TemplateVersion(
        id=row.id,
        tenant_id=row.tenant_id,
        template_key=row.template_key,
        version=row.version,
        name=row.name,
        subject=row.subject,
        body=row.body,
        signature=row.signature,
        locked=row.locked,
        valid_until=row.valid_until,
        source_document=row.source_document,
        created_at=row.created_at,
        ai_written=row.ai_written,
        created_by=row.created_by,
    )


def _enrolment(row: SalesEnrolmentRow, lead: SalesLeadRow | None = None) -> Enrolment:
    return Enrolment(
        id=row.id,
        tenant_id=row.tenant_id,
        campaign_id=row.campaign_id,
        lead_id=row.lead_id,
        state=cast(EnrolmentState, row.state),
        reason=row.reason,
        rule=row.rule,
        current_step=row.current_step,
        next_due=row.next_due,
        campaign_version=row.campaign_version,
        position=row.position,
        created_at=row.created_at,
        updated_at=row.updated_at,
        last_sent_at=row.last_sent_at,
        replies_after=row.replies_after,
        email="" if lead is None else lead.email,
        name="" if lead is None else f"{lead.first_name} {lead.last_name}".strip(),
        company="" if lead is None else lead.company,
        org_id=None if lead is None else lead.org_id,
    )


_ENROLMENT_FIELDS = frozenset(
    {
        "state",
        "reason",
        "rule",
        "current_step",
        "next_due",
        "campaign_version",
        "last_sent_at",
        "replies_after",
    }
)


class SqlCampaignStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # Campaigns

    async def list(self, tenant_id: UUID) -> builtins.list[Campaign]:
        rows = await self._session.scalars(
            select(SalesCampaignRow)
            .where(SalesCampaignRow.tenant_id == tenant_id)
            .order_by(SalesCampaignRow.created_at, SalesCampaignRow.name)
            .execution_options(populate_existing=True)
        )
        return [_campaign(row) for row in rows]

    async def get(self, tenant_id: UUID, campaign_id: UUID) -> Campaign | None:
        row = await self._session.scalar(
            select(SalesCampaignRow)
            .where(SalesCampaignRow.tenant_id == tenant_id, SalesCampaignRow.id == campaign_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _campaign(row)

    async def add(self, campaign: Campaign) -> None:
        await self._session.execute(
            insert(SalesCampaignRow).values(
                id=campaign.id,
                tenant_id=campaign.tenant_id,
                created_by=campaign.created_by,
                created_at=campaign.created_at,
                **_values(campaign),
            )
        )

    async def save(self, campaign: Campaign) -> None:
        await self._session.execute(
            update(SalesCampaignRow)
            .where(
                SalesCampaignRow.tenant_id == campaign.tenant_id,
                SalesCampaignRow.id == campaign.id,
            )
            .values(**_values(campaign))
        )

    async def live(self, tenant_id: UUID) -> builtins.list[Campaign]:
        rows = await self._session.scalars(
            select(SalesCampaignRow)
            .where(SalesCampaignRow.tenant_id == tenant_id, SalesCampaignRow.state == "live")
            .order_by(SalesCampaignRow.launched_at, SalesCampaignRow.created_at)
            .execution_options(populate_existing=True)
        )
        return [_campaign(row) for row in rows]

    async def live_tenants(self) -> builtins.list[UUID]:
        rows = await self._session.scalars(
            select(SalesCampaignRow.tenant_id).where(SalesCampaignRow.state == "live").distinct()
        )
        return builtins.list(rows)

    # Steps and template versions

    async def steps(self, tenant_id: UUID, campaign_id: UUID, version: int) -> builtins.list[Step]:
        rows = await self._session.scalars(
            select(SalesCampaignStepRow)
            .where(
                SalesCampaignStepRow.tenant_id == tenant_id,
                SalesCampaignStepRow.campaign_id == campaign_id,
                SalesCampaignStepRow.campaign_version == version,
            )
            .order_by(SalesCampaignStepRow.position)
        )
        return [
            Step(
                position=row.position,
                template_key=row.template_key,
                template_version=row.template_version,
                delay=row.delay,
                unit=cast(DelayUnit, row.unit),
            )
            for row in rows
        ]

    async def set_steps(
        self, tenant_id: UUID, campaign_id: UUID, version: int, steps: builtins.list[Step]
    ) -> None:
        await self._session.execute(
            delete(SalesCampaignStepRow).where(
                SalesCampaignStepRow.tenant_id == tenant_id,
                SalesCampaignStepRow.campaign_id == campaign_id,
                SalesCampaignStepRow.campaign_version == version,
            )
        )
        if not steps:
            return
        await self._session.execute(
            insert(SalesCampaignStepRow).values(
                [
                    {
                        "id": new_id(),
                        "tenant_id": tenant_id,
                        "campaign_id": campaign_id,
                        "campaign_version": version,
                        "position": step.position,
                        "template_key": step.template_key,
                        "template_version": step.template_version,
                        "delay": step.delay,
                        "unit": step.unit,
                    }
                    for step in steps
                ]
            )
        )

    async def add_template(self, template: TemplateVersion) -> None:
        await self._session.execute(
            insert(SalesTemplateVersionRow).values(
                id=template.id,
                tenant_id=template.tenant_id,
                template_key=template.template_key,
                version=template.version,
                name=template.name,
                subject=template.subject,
                body=template.body,
                signature=template.signature,
                locked=template.locked,
                valid_until=template.valid_until,
                source_document=template.source_document,
                ai_written=template.ai_written,
                created_at=template.created_at,
                created_by=template.created_by,
            )
        )

    async def template(
        self, tenant_id: UUID, template_key: UUID, version: int
    ) -> TemplateVersion | None:
        row = await self._session.scalar(
            select(SalesTemplateVersionRow).where(
                SalesTemplateVersionRow.tenant_id == tenant_id,
                SalesTemplateVersionRow.template_key == template_key,
                SalesTemplateVersionRow.version == version,
            )
        )
        return None if row is None else _template(row)

    async def latest_template(self, tenant_id: UUID, template_key: UUID) -> TemplateVersion | None:
        row = await self._session.scalar(
            select(SalesTemplateVersionRow)
            .where(
                SalesTemplateVersionRow.tenant_id == tenant_id,
                SalesTemplateVersionRow.template_key == template_key,
            )
            .order_by(SalesTemplateVersionRow.version.desc())
            .limit(1)
        )
        return None if row is None else _template(row)

    # Enrolments

    async def add_enrolments(self, enrolments: builtins.list[Enrolment]) -> int:
        added = 0
        for chunk in range(0, len(enrolments), 500):
            batch = enrolments[chunk : chunk + 500]
            rows = await self._session.scalars(
                insert(SalesEnrolmentRow)
                .values(
                    [
                        {
                            "id": item.id,
                            "tenant_id": item.tenant_id,
                            "campaign_id": item.campaign_id,
                            "lead_id": item.lead_id,
                            "state": item.state,
                            "reason": item.reason[:500],
                            "rule": item.rule,
                            "current_step": item.current_step,
                            "next_due": item.next_due,
                            "campaign_version": item.campaign_version,
                            "position": item.position,
                            "last_sent_at": item.last_sent_at,
                            "created_at": item.created_at,
                            "updated_at": item.updated_at,
                        }
                        for item in batch
                    ]
                )
                .on_conflict_do_nothing()
                .returning(SalesEnrolmentRow.id)
            )
            added += len(builtins.list(rows))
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
        statement = (
            select(SalesEnrolmentRow, SalesLeadRow)
            .join(SalesLeadRow, SalesLeadRow.id == SalesEnrolmentRow.lead_id)
            .where(
                SalesEnrolmentRow.tenant_id == tenant_id,
                SalesEnrolmentRow.campaign_id == campaign_id,
            )
            .order_by(SalesEnrolmentRow.position, SalesEnrolmentRow.created_at)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        if states is not None:
            statement = statement.where(SalesEnrolmentRow.state.in_(states))
        rows = await self._session.execute(statement)
        return [_enrolment(enrolment, lead) for enrolment, lead in rows.all()]

    async def counts(self, tenant_id: UUID, campaign_id: UUID) -> CampaignCounts:
        rows = await self._session.execute(
            select(SalesEnrolmentRow.state, func.count())
            .where(
                SalesEnrolmentRow.tenant_id == tenant_id,
                SalesEnrolmentRow.campaign_id == campaign_id,
            )
            .group_by(SalesEnrolmentRow.state)
        )
        return CampaignCounts(by_state={state: int(count) for state, count in rows.all()})

    def _no_other_active(self, campaign_id: UUID) -> Any:
        other = SalesEnrolmentRow.__table__.alias("other")
        return ~(
            select(other.c.id)
            .where(
                other.c.tenant_id == SalesEnrolmentRow.tenant_id,
                other.c.lead_id == SalesEnrolmentRow.lead_id,
                other.c.campaign_id != campaign_id,
                other.c.state.in_(tuple(ACTIVE_STATES)),
            )
            .exists()
        )

    async def update_enrolment(
        self, tenant_id: UUID, enrolment_id: UUID, *, now: datetime, **changes: object
    ) -> bool:
        unknown = set(changes) - _ENROLMENT_FIELDS
        if unknown:
            raise ValueError(f"cannot change {sorted(unknown)}")
        values: dict[str, object] = {**changes, "updated_at": now}
        if isinstance(values.get("reason"), str):
            values["reason"] = cast(str, values["reason"])[:500]
        row = await self._session.scalar(
            select(SalesEnrolmentRow).where(
                SalesEnrolmentRow.tenant_id == tenant_id, SalesEnrolmentRow.id == enrolment_id
            )
        )
        if row is None:
            return False
        statement = update(SalesEnrolmentRow).where(
            SalesEnrolmentRow.tenant_id == tenant_id, SalesEnrolmentRow.id == enrolment_id
        )
        if changes.get("state") in ACTIVE_STATES:
            statement = statement.where(self._no_other_active(row.campaign_id))
        done = await self._session.scalars(
            statement.values(**values).returning(SalesEnrolmentRow.id)
        )
        return done.first() is not None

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
        values: dict[str, object] = {"state": to_state, "updated_at": now}
        if to_state not in ("held", "stopped"):
            values["reason"] = ""
            values["rule"] = ""
        if next_due is not None:
            values["next_due"] = next_due
        if version is not None:
            values["campaign_version"] = version
        statement = update(SalesEnrolmentRow).where(
            SalesEnrolmentRow.tenant_id == tenant_id,
            SalesEnrolmentRow.campaign_id == campaign_id,
            SalesEnrolmentRow.state.in_(from_states),
        )
        if to_state in ACTIVE_STATES:
            statement = statement.where(self._no_other_active(campaign_id))
            # Two people of one file in the same move cannot both pass the check above
            # inside one statement, but they are different people: the index on
            # (tenant, lead) only conflicts for the same person.
        moved = await self._session.scalars(
            statement.values(**values).returning(SalesEnrolmentRow.id)
        )
        return len(builtins.list(moved))

    async def active_elsewhere(
        self, tenant_id: UUID, lead_ids: builtins.list[UUID], *, campaign_id: UUID | None
    ) -> dict[UUID, str]:
        if not lead_ids:
            return {}
        statement = (
            select(SalesEnrolmentRow.lead_id, SalesCampaignRow.name)
            .join(SalesCampaignRow, SalesCampaignRow.id == SalesEnrolmentRow.campaign_id)
            .where(
                SalesEnrolmentRow.tenant_id == tenant_id,
                SalesEnrolmentRow.lead_id.in_(lead_ids),
                SalesEnrolmentRow.state.in_(tuple(ACTIVE_STATES)),
            )
        )
        if campaign_id is not None:
            statement = statement.where(SalesEnrolmentRow.campaign_id != campaign_id)
        rows = await self._session.execute(statement)
        return {lead_id: name for lead_id, name in rows.all()}

    async def emailed_by_default(self, tenant_id: UUID, lead_ids: builtins.list[UUID]) -> set[UUID]:
        if not lead_ids:
            return set()
        rows = await self._session.scalars(
            select(SalesSendRow.lead_id)
            .where(
                SalesSendRow.tenant_id == tenant_id,
                SalesSendRow.lead_id.in_(lead_ids),
                SalesSendRow.is_test.is_(False),
                SalesSendRow.status != "failed",
                SalesSendRow.status != "skipped",
                SalesSendRow.campaign_id.is_(None),
                SalesSendRow.enrolment_id.is_(None),
            )
            .distinct()
        )
        return {lead_id for lead_id in rows if lead_id is not None}

    async def replied_since(self, tenant_id: UUID, lead_id: UUID, since: datetime) -> bool:
        found = await self._session.scalar(
            select(func.count())
            .select_from(SalesReplyRow)
            .where(
                SalesReplyRow.tenant_id == tenant_id,
                SalesReplyRow.lead_id == lead_id,
                SalesReplyRow.is_test.is_(False),
                SalesReplyRow.kind.not_in(tuple(KEEP_GOING)),
                SalesReplyRow.received_at >= since,
            )
        )
        return bool(found)

    async def settle_replies(self, tenant_id: UUID, campaign_id: UUID, *, now: datetime) -> int:
        running = (
            SalesEnrolmentRow.tenant_id == tenant_id,
            SalesEnrolmentRow.campaign_id == campaign_id,
            SalesEnrolmentRow.state.in_(tuple(SENDING_STATES)),
        )
        lead_status = (
            select(SalesLeadRow.status)
            .where(SalesLeadRow.id == SalesEnrolmentRow.lead_id)
            .scalar_subquery()
        )
        replied = (
            select(SalesReplyRow.id)
            .where(
                SalesReplyRow.tenant_id == SalesEnrolmentRow.tenant_id,
                SalesReplyRow.lead_id == SalesEnrolmentRow.lead_id,
                SalesReplyRow.is_test.is_(False),
                SalesReplyRow.kind.not_in(tuple(KEEP_GOING)),
                SalesReplyRow.received_at >= SalesEnrolmentRow.created_at,
                # A reply the sequence was paused for is dealt with (t_0065).
                or_(
                    SalesEnrolmentRow.replies_after.is_(None),
                    SalesReplyRow.received_at > SalesEnrolmentRow.replies_after,
                ),
            )
            .exists()
        )
        first = await self._session.scalars(
            update(SalesEnrolmentRow)
            .where(*running, or_(lead_status == "replied", replied))
            .values(state="replied", reason="Replied.", next_due=None, updated_at=now)
            .returning(SalesEnrolmentRow.id)
        )
        count = len(builtins.list(first))
        second = await self._session.scalars(
            update(SalesEnrolmentRow)
            .where(*running, lead_status != "active")
            .values(
                state="stopped",
                reason="Stopped: unsubscribed, bounced or marked do not contact.",
                rule="not_stopped",
                next_due=None,
                updated_at=now,
            )
            .returning(SalesEnrolmentRow.id)
        )
        return count + len(builtins.list(second))

    async def sent_between(
        self, tenant_id: UUID, campaign_id: UUID, start: datetime, end: datetime
    ) -> tuple[int, int]:
        rows = await self._session.execute(
            select(SalesSendRow.step, func.count())
            .where(
                SalesSendRow.tenant_id == tenant_id,
                SalesSendRow.campaign_id == campaign_id,
                SalesSendRow.is_test.is_(False),
                SalesSendRow.status.in_(("sending", "sent", "unknown")),
                SalesSendRow.created_at >= start,
                SalesSendRow.created_at < end,
            )
            .group_by(SalesSendRow.step)
        )
        first = total = 0
        for step, count in rows.all():
            total += int(count)
            if step == 1:
                first += int(count)
        return first, total

    async def leads_by_email(self, tenant_id: UUID, emails: builtins.list[str]) -> dict[str, Lead]:
        non_empty = [email for email in emails if email]
        found: dict[str, Lead] = {}
        for chunk in range(0, len(non_empty), 1000):
            rows = await self._session.scalars(
                select(SalesLeadRow)
                .where(
                    SalesLeadRow.tenant_id == tenant_id,
                    SalesLeadRow.email != "",
                    SalesLeadRow.email.in_(non_empty[chunk : chunk + 1000]),
                )
                .execution_options(populate_existing=True)
            )
            for row in rows:
                found[row.email] = lead_of(row)
        return found

    async def enrolments_of(
        self, tenant_id: UUID, lead_ids: builtins.list[UUID]
    ) -> builtins.list[Enrolment]:
        found: builtins.list[Enrolment] = []
        for start in range(0, len(lead_ids), 1000):
            rows = await self._session.execute(
                select(SalesEnrolmentRow, SalesLeadRow)
                .join(SalesLeadRow, SalesLeadRow.id == SalesEnrolmentRow.lead_id)
                .where(
                    SalesEnrolmentRow.tenant_id == tenant_id,
                    SalesEnrolmentRow.lead_id.in_(lead_ids[start : start + 1000]),
                )
                .execution_options(populate_existing=True)
            )
            found.extend(_enrolment(enrolment, lead) for enrolment, lead in rows.all())
        return found

    async def first_send(self, tenant_id: UUID, enrolment_id: UUID) -> Send | None:
        row = await self._session.scalar(
            select(SalesSendRow)
            .where(
                SalesSendRow.tenant_id == tenant_id,
                SalesSendRow.enrolment_id == enrolment_id,
                SalesSendRow.step == 1,
                SalesSendRow.is_test.is_(False),
                SalesSendRow.status == "sent",
            )
            .order_by(SalesSendRow.created_at)
            .limit(1)
        )
        return None if row is None else send_of(row)

    async def emailed(self, tenant_id: UUID, lead_ids: builtins.list[UUID]) -> set[UUID]:
        found: set[UUID] = set()
        for start in range(0, len(lead_ids), 1000):
            rows = await self._session.scalars(
                select(SalesSendRow.lead_id)
                .where(
                    SalesSendRow.tenant_id == tenant_id,
                    SalesSendRow.lead_id.in_(lead_ids[start : start + 1000]),
                    SalesSendRow.is_test.is_(False),
                    SalesSendRow.status.in_(("sending", "sent", "unknown")),
                )
                .distinct()
            )
            found.update(item for item in rows if item is not None)
        return found

    async def campaign_lead_ids(self, tenant_id: UUID) -> set[UUID]:
        rows = await self._session.scalars(
            select(SalesEnrolmentRow.lead_id)
            .where(SalesEnrolmentRow.tenant_id == tenant_id)
            .distinct()
        )
        return set(rows)

    # Approvals

    async def approvals(self, tenant_id: UUID, campaign_id: UUID) -> builtins.list[Approval]:
        rows = await self._session.scalars(
            select(SalesCampaignApprovalRow)
            .where(
                SalesCampaignApprovalRow.tenant_id == tenant_id,
                SalesCampaignApprovalRow.campaign_id == campaign_id,
            )
            .order_by(SalesCampaignApprovalRow.approved_at)
        )
        return [
            Approval(
                id=row.id,
                tenant_id=row.tenant_id,
                campaign_id=row.campaign_id,
                checkpoint=row.checkpoint,
                approved_by=row.approved_by,
                approved_at=row.approved_at,
                campaign_version=row.campaign_version,
            )
            for row in rows
        ]

    async def add_approval(self, approval: Approval) -> None:
        await self._session.execute(
            insert(SalesCampaignApprovalRow).values(
                id=approval.id,
                tenant_id=approval.tenant_id,
                campaign_id=approval.campaign_id,
                checkpoint=approval.checkpoint,
                approved_by=approval.approved_by,
                approved_at=approval.approved_at,
                campaign_version=approval.campaign_version,
            )
        )

    async def reopen(
        self, tenant_id: UUID, campaign_id: UUID, checkpoints: tuple[str, ...]
    ) -> None:
        if not checkpoints:
            return
        await self._session.execute(
            delete(SalesCampaignApprovalRow).where(
                SalesCampaignApprovalRow.tenant_id == tenant_id,
                SalesCampaignApprovalRow.campaign_id == campaign_id,
                SalesCampaignApprovalRow.checkpoint.in_(checkpoints),
            )
        )
