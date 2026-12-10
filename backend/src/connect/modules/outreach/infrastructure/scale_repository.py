"""SQL storage for Sam at scale (t_0066): mailbox health, sending-domain checks, the
auto-pause and experiment settings, booking webhooks and meetings, experiment variants and
their numbers, and the counts behind the agency overview. Every query names the tenant;
the database is the organization's own (ADR-002)."""

from __future__ import annotations

import builtins
from datetime import date, datetime
from typing import cast
from uuid import UUID

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.outreach.domain.booking import BookingHook, Meeting
from connect.modules.outreach.domain.deliverability import DomainAuth, Health, Rates, SendingRules
from connect.modules.outreach.domain.experiments import Arm, ArmStats, Variant, VariantKind
from connect.modules.outreach.domain.insights import POSITIVE_KINDS
from connect.modules.outreach.infrastructure.models import (
    SalesBookingHookRow,
    SalesDomainAuthRow,
    SalesMailboxHealthRow,
    SalesMeetingRow,
    SalesSendingRulesRow,
    SalesStepVariantRow,
)

# Replies that are not a person answering.
_NOT_ANSWERS = ["team", "auto_reply", "out_of_office", "bounce"]


def _mailbox_filter(column: str, mailbox_id: UUID | None) -> str:
    return f"{column} IS NULL" if mailbox_id is None else f"{column} = :mailbox_id"


class SqlScaleStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # Mailbox health

    async def health(self, tenant_id: UUID) -> dict[str, Health]:
        rows = await self._session.scalars(
            select(SalesMailboxHealthRow)
            .where(SalesMailboxHealthRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return {
            row.mailbox_key: Health(
                paused_at=row.paused_at, reason=row.reason, cleared_at=row.cleared_at
            )
            for row in rows
        }

    async def pause_mailbox(self, tenant_id: UUID, key: str, *, reason: str, now: datetime) -> None:
        values = {"paused_at": now, "reason": reason, "updated_at": now}
        await self._session.execute(
            insert(SalesMailboxHealthRow)
            .values(tenant_id=tenant_id, mailbox_key=key, **values)
            .on_conflict_do_update(
                index_elements=[SalesMailboxHealthRow.tenant_id, SalesMailboxHealthRow.mailbox_key],
                set_=values,
            )
        )

    async def clear_mailbox(
        self, tenant_id: UUID, key: str, *, by: UUID | None, now: datetime
    ) -> None:
        values = {"cleared_at": now, "cleared_by": by, "updated_at": now}
        await self._session.execute(
            insert(SalesMailboxHealthRow)
            .values(tenant_id=tenant_id, mailbox_key=key, reason="", **values)
            .on_conflict_do_update(
                index_elements=[SalesMailboxHealthRow.tenant_id, SalesMailboxHealthRow.mailbox_key],
                set_=values,
            )
        )

    async def rates(self, tenant_id: UUID, mailbox_id: UUID | None, *, since: datetime) -> Rates:
        params: dict[str, object] = {"tenant_id": tenant_id, "since": since}
        if mailbox_id is not None:
            params["mailbox_id"] = mailbox_id
        sends = await self._session.scalar(
            text(
                f"""
                SELECT count(*) FROM sales_sends
                WHERE tenant_id = :tenant_id AND is_test = false AND status = 'sent'
                  AND created_at >= :since AND {_mailbox_filter("mailbox_id", mailbox_id)}
                """
            ),
            params,
        )
        counted = (
            await self._session.execute(
                text(
                    f"""
                    SELECT
                        count(*) FILTER (WHERE r.kind = 'bounce'),
                        count(*) FILTER (WHERE r.kind = 'complaint' OR v.kind = 'complaint')
                    FROM sales_replies r
                    LEFT JOIN sales_reply_reviews v
                        ON v.tenant_id = r.tenant_id AND v.reply_id = r.id AND v.source = 'ai'
                    WHERE r.tenant_id = :tenant_id AND r.is_test = false
                      AND r.received_at >= :since
                      AND {_mailbox_filter("r.mailbox_id", mailbox_id)}
                    """
                ),
                params,
            )
        ).one()
        unsubscribes = await self._session.scalar(
            text(
                f"""
                SELECT count(*) FROM sales_leads l
                WHERE l.tenant_id = :tenant_id AND l.status = 'unsubscribed'
                  AND l.updated_at >= :since
                  AND EXISTS (
                    SELECT 1 FROM sales_sends s
                    WHERE s.tenant_id = l.tenant_id AND s.lead_id = l.id
                      AND s.is_test = false AND s.status = 'sent'
                      AND {_mailbox_filter("s.mailbox_id", mailbox_id)}
                  )
                """
            ),
            params,
        )
        return Rates(
            sends=int(sends or 0),
            bounces=int(counted[0] or 0),
            complaints=int(counted[1] or 0),
            unsubscribes=int(unsubscribes or 0),
        )

    # Sending domains

    async def domain_auth(self, tenant_id: UUID, domain: str, day: date) -> DomainAuth | None:
        row = await self._session.scalar(
            select(SalesDomainAuthRow).where(
                SalesDomainAuthRow.tenant_id == tenant_id,
                SalesDomainAuthRow.domain == domain,
                SalesDomainAuthRow.checked_on == day,
            )
        )
        if row is None:
            return None
        return DomainAuth(
            spf=row.spf, dkim=row.dkim, dmarc=row.dmarc, dmarc_policy=row.dmarc_policy
        )

    async def save_domain_auth(
        self, tenant_id: UUID, domain: str, day: date, auth: DomainAuth
    ) -> None:
        values = {
            "spf": auth.spf,
            "dkim": auth.dkim,
            "dmarc": auth.dmarc,
            "dmarc_policy": auth.dmarc_policy[:20],
        }
        await self._session.execute(
            insert(SalesDomainAuthRow)
            .values(tenant_id=tenant_id, domain=domain, checked_on=day, **values)
            .on_conflict_do_update(
                index_elements=[
                    SalesDomainAuthRow.tenant_id,
                    SalesDomainAuthRow.domain,
                    SalesDomainAuthRow.checked_on,
                ],
                set_=values,
            )
        )

    # Rules

    async def rules(self, tenant_id: UUID) -> SendingRules:
        row = await self._session.scalar(
            select(SalesSendingRulesRow)
            .where(SalesSendingRulesRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return SendingRules()
        return SendingRules(
            bounce_rate=float(row.bounce_rate),
            min_sends=row.bounce_min_sends,
            complaint_rate=float(row.complaint_rate),
            experiment_min_sends=row.experiment_min_sends,
        )

    async def save_rules(
        self, tenant_id: UUID, rules: SendingRules, *, by: UUID | None, now: datetime
    ) -> None:
        values = {
            "bounce_rate": rules.bounce_rate,
            "bounce_min_sends": rules.min_sends,
            "complaint_rate": rules.complaint_rate,
            "experiment_min_sends": rules.experiment_min_sends,
            "updated_by": by,
            "updated_at": now,
        }
        await self._session.execute(
            insert(SalesSendingRulesRow)
            .values(tenant_id=tenant_id, **values)
            .on_conflict_do_update(index_elements=[SalesSendingRulesRow.tenant_id], set_=values)
        )

    # Booking

    async def hook(self, tenant_id: UUID) -> BookingHook | None:
        row = await self._session.scalar(
            select(SalesBookingHookRow)
            .where(SalesBookingHookRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else BookingHook(row.created_at, row.rotated_at)

    async def save_hook(self, tenant_id: UUID, *, by: UUID | None, now: datetime) -> None:
        await self._session.execute(
            insert(SalesBookingHookRow)
            .values(tenant_id=tenant_id, created_at=now, rotated_at=now, rotated_by=by)
            .on_conflict_do_update(
                index_elements=[SalesBookingHookRow.tenant_id],
                set_={"rotated_at": now, "rotated_by": by},
            )
        )

    async def add_meeting(self, meeting: Meeting) -> bool:
        statement = (
            insert(SalesMeetingRow)
            .values(
                id=meeting.id,
                tenant_id=meeting.tenant_id,
                lead_id=meeting.lead_id,
                source=meeting.source,
                event_id=meeting.event_id,
                starts_at=meeting.starts_at,
                created_by=meeting.created_by,
                created_at=meeting.created_at,
            )
            .on_conflict_do_nothing(
                index_elements=[SalesMeetingRow.tenant_id, SalesMeetingRow.event_id],
                index_where=SalesMeetingRow.event_id != "",
            )
            .returning(SalesMeetingRow.id)
        )
        return (await self._session.execute(statement)).first() is not None

    async def meetings(self, tenant_id: UUID, lead_ids: builtins.list[UUID]) -> set[UUID]:
        if not lead_ids:
            return set()
        rows = await self._session.scalars(
            select(SalesMeetingRow.lead_id).where(
                SalesMeetingRow.tenant_id == tenant_id, SalesMeetingRow.lead_id.in_(lead_ids)
            )
        )
        return set(rows)

    # Experiments

    async def variants(
        self, tenant_id: UUID, campaign_id: UUID, version: int
    ) -> dict[int, Variant]:
        rows = await self._session.scalars(
            select(SalesStepVariantRow).where(
                SalesStepVariantRow.tenant_id == tenant_id,
                SalesStepVariantRow.campaign_id == campaign_id,
                SalesStepVariantRow.campaign_version == version,
            )
        )
        return {
            row.position: Variant(
                tenant_id=row.tenant_id,
                campaign_id=row.campaign_id,
                campaign_version=row.campaign_version,
                position=row.position,
                kind=cast(VariantKind, row.kind),
                template_key=row.template_key,
                template_version=row.template_version,
                created_at=row.created_at,
                created_by=row.created_by,
            )
            for row in rows
        }

    async def set_variant(self, variant: Variant) -> None:
        values = {
            "kind": variant.kind,
            "template_key": variant.template_key,
            "template_version": variant.template_version,
            "created_by": variant.created_by,
            "created_at": variant.created_at,
        }
        await self._session.execute(
            insert(SalesStepVariantRow)
            .values(
                tenant_id=variant.tenant_id,
                campaign_id=variant.campaign_id,
                campaign_version=variant.campaign_version,
                position=variant.position,
                **values,
            )
            .on_conflict_do_update(
                index_elements=[
                    SalesStepVariantRow.campaign_id,
                    SalesStepVariantRow.campaign_version,
                    SalesStepVariantRow.position,
                ],
                set_=values,
            )
        )

    async def delete_variant(
        self, tenant_id: UUID, campaign_id: UUID, version: int, position: int
    ) -> None:
        await self._session.execute(
            delete(SalesStepVariantRow).where(
                SalesStepVariantRow.tenant_id == tenant_id,
                SalesStepVariantRow.campaign_id == campaign_id,
                SalesStepVariantRow.campaign_version == version,
                SalesStepVariantRow.position == position,
            )
        )

    async def arm_stats(self, tenant_id: UUID, campaign_id: UUID) -> builtins.list[ArmStats]:
        params = {"tenant_id": tenant_id, "campaign_id": campaign_id}
        sends: dict[tuple[int, str], int] = {
            (int(step), str(arm)): int(count)
            for step, arm, count in (
                await self._session.execute(
                    text(
                        """
                        SELECT step, variant, count(*) FROM sales_sends
                        WHERE tenant_id = :tenant_id AND campaign_id = :campaign_id
                          AND is_test = false AND status = 'sent' AND variant <> ''
                          AND step IS NOT NULL
                        GROUP BY step, variant
                        """
                    ),
                    params,
                )
            ).all()
        }
        replies: dict[tuple[int, str], tuple[int, int]] = {}
        rows = await self._session.execute(
            text(
                """
                SELECT s.step, s.variant, r.kind, v.kind, v.source
                FROM sales_replies r
                JOIN LATERAL (
                    SELECT step, variant FROM sales_sends
                    WHERE tenant_id = r.tenant_id AND lead_id = r.lead_id
                      AND campaign_id = :campaign_id AND status = 'sent'
                      AND is_test = false AND created_at <= r.received_at
                    ORDER BY created_at DESC LIMIT 1
                ) s ON s.variant <> ''
                LEFT JOIN sales_reply_reviews v
                    ON v.tenant_id = r.tenant_id AND v.reply_id = r.id
                WHERE r.tenant_id = :tenant_id AND r.is_test = false
                  AND r.kind <> ALL(CAST(:not_answers AS text[]))
                """
            ),
            {**params, "not_answers": _NOT_ANSWERS},
        )
        for step, arm, rule_kind, sam_kind, source in rows.all():
            kind = sam_kind if source == "ai" and sam_kind else rule_kind
            key = (int(step), str(arm))
            count, positive = replies.get(key, (0, 0))
            replies[key] = (count + 1, positive + int(kind in POSITIVE_KINDS))
        meetings: dict[tuple[int, str], int] = {}
        for step, arm in (
            await self._session.execute(
                text(
                    """
                    SELECT s.step, s.variant
                    FROM sales_meetings m
                    JOIN LATERAL (
                        SELECT step, variant FROM sales_sends
                        WHERE tenant_id = m.tenant_id AND lead_id = m.lead_id
                          AND campaign_id = :campaign_id AND status = 'sent'
                          AND is_test = false AND created_at <= m.created_at
                        ORDER BY created_at DESC LIMIT 1
                    ) s ON s.variant <> ''
                    WHERE m.tenant_id = :tenant_id
                    """
                ),
                params,
            )
        ).all():
            key = (int(step), str(arm))
            meetings[key] = meetings.get(key, 0) + 1
        keys = sorted(set(sends) | set(replies) | set(meetings))
        return [
            ArmStats(
                position=step,
                arm=cast(Arm, arm),
                sends=sends.get((step, arm), 0),
                replies=replies.get((step, arm), (0, 0))[0],
                positive=replies.get((step, arm), (0, 0))[1],
                meetings=meetings.get((step, arm), 0),
            )
            for step, arm in keys
        ]

    # The agency overview

    async def needs_person(self, tenant_id: UUID) -> int:
        found = await self._session.scalar(
            text(
                """
                SELECT
                  (SELECT count(*) FROM sales_handoffs
                   WHERE tenant_id = :tenant_id AND status = 'new')
                  + (SELECT count(*) FROM sales_reply_reviews
                     WHERE tenant_id = :tenant_id AND state IN ('waiting', 'needs_you'))
                """
            ),
            {"tenant_id": tenant_id},
        )
        return int(found or 0)
