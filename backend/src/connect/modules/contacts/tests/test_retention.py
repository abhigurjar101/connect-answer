"""Patient-record retention (C0533): the policy starts as a draft, off for every
organization; the preview is a dry run; a run off does nothing; a run on marks the records
past retention in one batch for a person to approve, never twice; a person archives or
keeps them; nothing is deleted; every change is audited. All ids and dates are invented."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.contacts.application.retention import RetentionService
from connect.modules.contacts.domain.retention import (
    DRAFT_YEARS,
    PastRetention,
    RetentionMark,
    RetentionPolicy,
    cutoff,
)
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
ADMIN = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)


@dataclass
class MemoryRetention:
    policies: dict[UUID, RetentionPolicy] = field(default_factory=dict[UUID, RetentionPolicy])
    kept: dict[UUID, RetentionMark] = field(default_factory=dict[UUID, RetentionMark])

    async def policy(self, tenant_id: UUID) -> RetentionPolicy | None:
        return self.policies.get(tenant_id)

    async def save_policy(self, policy: RetentionPolicy) -> None:
        self.policies[policy.tenant_id] = policy

    async def marked_ids(self, tenant_id: UUID, record_kind: str) -> set[UUID]:
        return {m.record_id for m in self.kept.values() if m.record_kind == record_kind}

    async def add_marks(self, marks: Sequence[RetentionMark]) -> None:
        for mark in marks:
            self.kept[mark.id] = mark

    async def marks(
        self, tenant_id: UUID, *, batch_id: UUID | None, state: str | None, limit: int
    ) -> list[RetentionMark]:
        return [
            m
            for m in self.kept.values()
            if (batch_id is None or m.batch_id == batch_id) and (state is None or m.state == state)
        ][:limit]

    async def save_mark(self, mark: RetentionMark) -> None:
        self.kept[mark.id] = mark


@dataclass
class Records:
    """Records with their last activity, by kind."""

    rows: list[PastRetention] = field(default_factory=list[PastRetention])

    async def past(
        self, tenant_id: UUID, record_kind: str, before: datetime, limit: int
    ) -> list[PastRetention]:
        return [r for r in self.rows if r.record_kind == record_kind and r.last_activity < before][
            :limit
        ]


@dataclass
class Items:
    raised: list[tuple[UUID, int, str]] = field(default_factory=list[tuple[UUID, int, str]])

    async def raise_batch(self, tenant_id: UUID, batch_id: UUID, count: int, summary: str) -> None:
        self.raised.append((batch_id, count, summary))


@dataclass
class Audit:
    lines: list[AuditRecord] = field(default_factory=list[AuditRecord])

    async def record(self, entry: AuditRecord) -> None:
        self.lines.append(entry)


class Rig:
    def __init__(self) -> None:
        self.store = MemoryRetention()
        self.old_order = uuid4()
        self.old_patient = uuid4()
        self.recent_document = uuid4()
        self.records = Records(
            [
                PastRetention("order", self.old_order, datetime(2018, 1, 5, tzinfo=UTC)),
                PastRetention("patient", self.old_patient, datetime(2015, 3, 1, tzinfo=UTC)),
                PastRetention("document", self.recent_document, datetime(2024, 6, 1, tzinfo=UTC)),
            ]
        )
        self.items = Items()
        self.audit = Audit()
        self.service = RetentionService(
            self.store, self.records, needs_you=self.items, audit=self.audit, now=lambda: NOW
        )


async def test_the_policy_starts_as_a_draft_with_the_job_off_for_every_organization() -> None:
    rig = Rig()
    policy = await rig.service.policy(TENANT)
    assert not policy.job_on and policy.draft
    assert dict(policy.years) == DRAFT_YEARS
    assert cutoff(NOW, 7) == datetime(2019, 12, 7, 9, 0, tzinfo=UTC)


async def test_the_preview_is_a_dry_run_and_a_run_while_off_does_nothing() -> None:
    rig = Rig()
    preview = await rig.service.preview(TENANT)
    assert preview.total == 2 and preview.counts["order"] == 1 and preview.counts["patient"] == 1
    assert preview.counts["document"] == 0, "a document from 2024 is within 7 years"
    assert "Nothing is deleted" in preview.words
    assert await rig.service.run(TENANT) == 0
    assert rig.store.kept == {} and rig.items.raised == []


async def test_switching_on_needs_the_preview_and_is_audited() -> None:
    rig = Rig()
    with pytest.raises(ValidationError, match="preview"):
        await rig.service.set_switch(TENANT, ADMIN, on=True, previewed=None)
    on = await rig.service.set_switch(TENANT, ADMIN, on=True, previewed=2)
    assert on.job_on and on.draft, "switching on does not confirm the years"
    assert [line.action for line in rig.audit.lines] == ["contacts.retention.switched"]


async def test_a_run_on_marks_once_in_a_batch_for_a_person_and_deletes_nothing() -> None:
    rig = Rig()
    await rig.service.set_switch(TENANT, ADMIN, on=True, previewed=2)
    assert await rig.service.run(TENANT) == 2
    [(batch, count, summary)] = rig.items.raised
    assert count == 2 and "wait for your approval" in summary
    marks = await rig.service.marks(TENANT, batch_id=batch)
    assert {m.record_id for m in marks} == {rig.old_order, rig.old_patient}
    assert all(m.state == "marked" for m in marks)
    assert len(rig.records.rows) == 3, "the source records are untouched"
    assert await rig.service.run(TENANT) == 0, "a record is never marked twice"
    assert len(rig.items.raised) == 1


async def test_a_person_archives_or_keeps_a_batch_and_it_is_audited() -> None:
    rig = Rig()
    await rig.service.set_switch(TENANT, ADMIN, on=True, previewed=2)
    await rig.service.run(TENANT)
    [(batch, _count, _summary)] = rig.items.raised
    kept = await rig.service.decide(
        TENANT, ADMIN, batch, action="keep", record_ids=[rig.old_patient]
    )
    assert [m.state for m in kept] == ["kept"] and kept[0].decided_by == ADMIN
    archived = await rig.service.decide(TENANT, ADMIN, batch, action="archive")
    assert [m.record_id for m in archived] == [rig.old_order]
    assert archived[0].state == "archived"
    with pytest.raises(NotFoundError):
        await rig.service.decide(TENANT, ADMIN, batch, action="archive")
    assert [line.action for line in rig.audit.lines][-2:] == [
        "contacts.retention.kept",
        "contacts.retention.archived",
    ]


async def test_the_years_are_checked_and_a_person_confirms_them() -> None:
    rig = Rig()
    with pytest.raises(ValidationError):
        await rig.service.save_policy(TENANT, ADMIN, years={"order": 0}, reviewed=False)
    with pytest.raises(ValidationError):
        await rig.service.save_policy(TENANT, ADMIN, years={"invoices": 5}, reviewed=False)
    saved = await rig.service.save_policy(TENANT, ADMIN, years={"order": 10}, reviewed=True)
    assert saved.years_for("order") == 10 and not saved.draft and saved.reviewed_by == ADMIN
    preview = await rig.service.preview(TENANT)
    assert preview.counts["order"] == 0, "an order from 2018 is within 10 years"
    assert not (await rig.service.policy(TENANT)).job_on, "confirming the years switches nothing"
