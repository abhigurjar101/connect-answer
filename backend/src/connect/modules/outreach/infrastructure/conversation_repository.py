"""SQL storage for conversations (t_0065): what Sam made of each reply, the level of each
reply kind, and the per-step numbers behind "What we noticed". Every query names the
tenant; the database is the organization's own (ADR-002)."""

from __future__ import annotations

import builtins
from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import Select, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.outreach.domain.alerts import same_link
from connect.modules.outreach.domain.conversation import (
    ANSWER_TOUCH,
    SURE_ENOUGH,
    AiKind,
    Autonomy,
    Classification,
    Review,
    ReviewState,
)
from connect.modules.outreach.domain.insights import POSITIVE_KINDS, StepStats
from connect.modules.outreach.infrastructure.models import (
    SalesHandoffRow,
    SalesLeadRow,
    SalesReplyAutonomyRow,
    SalesReplyReviewRow,
    SalesReplyRow,
    SalesSendRow,
)

_REVIEW_FIELDS = frozenset(
    {
        "state",
        "why",
        "draft_body",
        "draft_subject",
        "person_kind",
        "agreed",
        "decided_by",
        "decided_at",
        "send_id",
        "referral_lead_id",
    }
)
# Replies that are not a person answering.
_NOT_ANSWERS = ("team", "auto_reply", "out_of_office", "bounce")


def _review(
    row: SalesReplyReviewRow, reply: SalesReplyRow | None, lead: SalesLeadRow | None
) -> Review:
    return Review(
        id=row.id,
        tenant_id=row.tenant_id,
        reply_id=row.reply_id,
        lead_id=row.lead_id,
        campaign_id=row.campaign_id,
        enrolment_id=row.enrolment_id,
        found=Classification(
            kind=cast(AiKind, row.kind),
            confidence=float(row.confidence),
            evidence=tuple(str(item) for item in row.evidence),
            summary=row.summary,
            next_step=row.next_step,
            return_on=row.return_on,
            referral_name=row.referral_name,
            referral_email=row.referral_email,
            topics=tuple(str(item) for item in row.topics),
            source="ai" if row.source == "ai" else "rules",
        ),
        draft_subject=row.draft_subject,
        draft_body=row.draft_body,
        level=cast(Autonomy, row.level),
        state=cast(ReviewState, row.state),
        why=row.why,
        created_at=row.created_at,
        updated_at=row.updated_at,
        person_kind=row.person_kind,
        agreed=row.agreed,
        decided_by=row.decided_by,
        decided_at=row.decided_at,
        send_id=row.send_id,
        referral_lead_id=row.referral_lead_id,
        lead_email="" if lead is None else lead.email,
        lead_name="" if lead is None else f"{lead.first_name} {lead.last_name}".strip(),
        company="" if lead is None else lead.company,
        snippet="" if reply is None else reply.snippet,
        subject="" if reply is None else reply.subject,
        received_at=None if reply is None else reply.received_at,
    )


class SqlConversationStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # Reviews

    async def add_review(self, review: Review) -> bool:
        found = review.found
        inserted = (
            await self._session.execute(
                insert(SalesReplyReviewRow)
                .values(
                    id=review.id,
                    tenant_id=review.tenant_id,
                    reply_id=review.reply_id,
                    lead_id=review.lead_id,
                    campaign_id=review.campaign_id,
                    enrolment_id=review.enrolment_id,
                    kind=found.kind,
                    confidence=found.confidence,
                    source=found.source,
                    evidence=list(found.evidence),
                    summary=found.summary,
                    next_step=found.next_step,
                    return_on=found.return_on,
                    referral_name=found.referral_name,
                    referral_email=found.referral_email,
                    topics=list(found.topics),
                    draft_subject=review.draft_subject,
                    draft_body=review.draft_body,
                    level=review.level,
                    state=review.state,
                    why=review.why[:500],
                    created_at=review.created_at,
                    updated_at=review.updated_at,
                )
                .on_conflict_do_nothing()
                .returning(SalesReplyReviewRow.id)
            )
        ).first()
        return inserted is not None

    def _select(self, tenant_id: UUID) -> Select[SalesReplyReviewRow, SalesReplyRow, SalesLeadRow]:
        return (
            select(SalesReplyReviewRow, SalesReplyRow, SalesLeadRow)
            .join(SalesReplyRow, SalesReplyRow.id == SalesReplyReviewRow.reply_id)
            .join(SalesLeadRow, SalesLeadRow.id == SalesReplyReviewRow.lead_id)
            .where(SalesReplyReviewRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )

    async def review(self, tenant_id: UUID, review_id: UUID) -> Review | None:
        found = (
            await self._session.execute(
                self._select(tenant_id).where(SalesReplyReviewRow.id == review_id)
            )
        ).first()
        return None if found is None else _review(found[0], found[1], found[2])

    async def reviews(
        self, tenant_id: UUID, *, states: tuple[str, ...] | None, limit: int
    ) -> builtins.list[Review]:
        statement = self._select(tenant_id).order_by(
            SalesReplyReviewRow.created_at.desc(), SalesReplyReviewRow.id
        )
        if states is not None:
            statement = statement.where(SalesReplyReviewRow.state.in_(states))
        rows = await self._session.execute(statement.limit(limit))
        return [_review(row, reply, lead) for row, reply, lead in rows.all()]

    async def reviews_for(
        self, tenant_id: UUID, reply_ids: builtins.list[UUID]
    ) -> dict[UUID, Review]:
        if not reply_ids:
            return {}
        rows = await self._session.execute(
            self._select(tenant_id).where(SalesReplyReviewRow.reply_id.in_(reply_ids))
        )
        return {row.reply_id: _review(row, reply, lead) for row, reply, lead in rows.all()}

    async def update_review(
        self, tenant_id: UUID, review_id: UUID, *, now: datetime, **changes: object
    ) -> None:
        unknown = set(changes) - _REVIEW_FIELDS
        if unknown:
            raise ValueError(f"cannot change {sorted(unknown)}")
        values: dict[str, object] = {**changes, "updated_at": now}
        if isinstance(values.get("why"), str):
            values["why"] = cast(str, values["why"])[:500]
        await self._session.execute(
            update(SalesReplyReviewRow)
            .where(SalesReplyReviewRow.tenant_id == tenant_id, SalesReplyReviewRow.id == review_id)
            .values(**values)
        )

    async def agreement(self, tenant_id: UUID) -> dict[str, tuple[int, int]]:
        rows = await self._session.execute(
            select(
                SalesReplyReviewRow.kind,
                func.count(),
                func.count().filter(SalesReplyReviewRow.agreed.is_(True)),
            )
            .where(
                SalesReplyReviewRow.tenant_id == tenant_id,
                SalesReplyReviewRow.source == "ai",
                SalesReplyReviewRow.agreed.is_not(None),
            )
            .group_by(SalesReplyReviewRow.kind)
        )
        return {kind: (int(compared), int(agreed)) for kind, compared, agreed in rows.all()}

    # Levels

    async def levels(self, tenant_id: UUID) -> dict[str, Autonomy]:
        rows = await self._session.execute(
            select(SalesReplyAutonomyRow.kind, SalesReplyAutonomyRow.level).where(
                SalesReplyAutonomyRow.tenant_id == tenant_id
            )
        )
        return {kind: cast(Autonomy, level) for kind, level in rows.all()}

    async def set_level(
        self, tenant_id: UUID, kind: str, level: Autonomy, *, by: UUID | None, now: datetime
    ) -> None:
        statement = insert(SalesReplyAutonomyRow).values(
            tenant_id=tenant_id, kind=kind, level=level, updated_by=by, updated_at=now
        )
        await self._session.execute(
            statement.on_conflict_do_update(
                index_elements=[SalesReplyAutonomyRow.tenant_id, SalesReplyAutonomyRow.kind],
                set_={"level": level, "updated_by": by, "updated_at": now},
            )
        )

    # People and sends

    async def complained(self, tenant_id: UUID, lead_id: UUID) -> bool:
        by_rules = await self._session.scalar(
            select(func.count())
            .select_from(SalesReplyRow)
            .where(
                SalesReplyRow.tenant_id == tenant_id,
                SalesReplyRow.lead_id == lead_id,
                SalesReplyRow.is_test.is_(False),
                SalesReplyRow.kind == "complaint",
            )
        )
        by_sam = await self._session.scalar(
            select(func.count())
            .select_from(SalesReplyReviewRow)
            .where(
                SalesReplyReviewRow.tenant_id == tenant_id,
                SalesReplyReviewRow.lead_id == lead_id,
                or_(
                    SalesReplyReviewRow.person_kind == "complaint",
                    (SalesReplyReviewRow.kind == "complaint")
                    & (SalesReplyReviewRow.source == "ai")
                    & (SalesReplyReviewRow.confidence >= SURE_ENOUGH),
                ),
            )
        )
        return bool(by_rules) or bool(by_sam)

    async def reply_thread(self, tenant_id: UUID, reply_id: UUID) -> tuple[str, str, str]:
        found = (
            await self._session.execute(
                select(
                    SalesReplyRow.thread_id, SalesReplyRow.header_id, SalesReplyRow.subject
                ).where(SalesReplyRow.tenant_id == tenant_id, SalesReplyRow.id == reply_id)
            )
        ).first()
        if found is None:
            return "", "", ""
        return str(found[0]), str(found[1]), str(found[2])

    async def answers_sent(self, tenant_id: UUID, lead_id: UUID) -> int:
        found = await self._session.scalar(
            select(func.count())
            .select_from(SalesSendRow)
            .where(
                SalesSendRow.tenant_id == tenant_id,
                SalesSendRow.lead_id == lead_id,
                SalesSendRow.touch > ANSWER_TOUCH,
                SalesSendRow.is_test.is_(False),
                SalesSendRow.status != "failed",
            )
        )
        return int(found or 0)

    async def set_handoff_summary(self, tenant_id: UUID, handoff_id: UUID, summary: str) -> None:
        await self._session.execute(
            update(SalesHandoffRow)
            .where(SalesHandoffRow.tenant_id == tenant_id, SalesHandoffRow.id == handoff_id)
            .values(summary=summary)
        )

    # Results

    async def campaign_steps(
        self, tenant_id: UUID, campaign_id: UUID, *, booking_url: str
    ) -> builtins.list[StepStats]:
        params = {"tenant_id": tenant_id, "campaign_id": campaign_id}
        sent = {
            int(step): int(count)
            for step, count in (
                await self._session.execute(
                    text(
                        """
                        SELECT step, count(*) FROM sales_sends
                        WHERE tenant_id = :tenant_id AND campaign_id = :campaign_id
                          AND is_test = false AND status = 'sent' AND step IS NOT NULL
                        GROUP BY step
                        """
                    ),
                    params,
                )
            ).all()
        }
        # Each reply counts for the last campaign email that went to that person before it.
        replies: dict[int, tuple[int, int]] = {}
        rows = await self._session.execute(
            text(
                """
                SELECT s.step, r.kind, v.kind, v.source
                FROM sales_replies r
                JOIN LATERAL (
                    SELECT step FROM sales_sends
                    WHERE tenant_id = r.tenant_id AND lead_id = r.lead_id
                      AND campaign_id = :campaign_id AND status = 'sent'
                      AND is_test = false AND created_at <= r.received_at
                    ORDER BY created_at DESC LIMIT 1
                ) s ON true
                LEFT JOIN sales_reply_reviews v
                    ON v.tenant_id = r.tenant_id AND v.reply_id = r.id
                WHERE r.tenant_id = :tenant_id AND r.is_test = false
                  AND r.kind <> ALL(CAST(:not_answers AS text[]))
                """
            ),
            {**params, "not_answers": list(_NOT_ANSWERS)},
        )
        for step, rule_kind, sam_kind, source in rows.all():
            kind = sam_kind if source == "ai" and sam_kind else rule_kind
            count, positive = replies.get(int(step), (0, 0))
            replies[int(step)] = (count + 1, positive + int(kind in POSITIVE_KINDS))
        clicks: dict[int, int] = {}
        opens: dict[int, int] = {}
        events = await self._session.execute(
            text(
                """
                SELECT s.step, e.kind, e.url, e.send_id
                FROM sales_events e
                JOIN sales_sends s ON s.id = e.send_id
                WHERE e.tenant_id = :tenant_id AND s.campaign_id = :campaign_id
                  AND e.is_test = false AND e.likely_scanner = false
                """
            ),
            params,
        )
        opened: set[tuple[int, UUID]] = set()
        for step, kind, url, send_id in events.all():
            if kind == "click" and same_link(str(url), booking_url):
                clicks[int(step)] = clicks.get(int(step), 0) + 1
            elif kind == "open" and (int(step), send_id) not in opened:
                opened.add((int(step), send_id))
                opens[int(step)] = opens.get(int(step), 0) + 1
        meetings: dict[int, int] = {}
        for (step,) in (
            await self._session.execute(
                text(
                    """
                    SELECT s.step
                    FROM sales_meetings m
                    JOIN LATERAL (
                        SELECT step FROM sales_sends
                        WHERE tenant_id = m.tenant_id AND lead_id = m.lead_id
                          AND campaign_id = :campaign_id AND status = 'sent'
                          AND is_test = false AND created_at <= m.created_at
                        ORDER BY created_at DESC LIMIT 1
                    ) s ON true
                    WHERE m.tenant_id = :tenant_id
                    """
                ),
                params,
            )
        ).all():
            meetings[int(step)] = meetings.get(int(step), 0) + 1
        steps = sorted(set(sent) | set(replies) | set(clicks) | set(opens) | set(meetings))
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
            for step in steps
        ]
