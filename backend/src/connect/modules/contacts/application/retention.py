"""Patient-record retention: the policy, the preview (a dry run), the job and a person's
decision on a batch. See `domain/retention.py`.

The job is off for every organization. Off, a run does nothing. On, a run marks the records
past retention (never one already marked or kept) in one batch and raises one "Needs you"
item. A person approves the batch (the records are marked archived) or keeps records. No
record is ever deleted here; every change of the policy, the switch and each decision is
written to the audit log.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID, uuid4

from connect.modules.contacts.domain.retention import (
    KIND_LABEL,
    MAX_PREVIEW,
    RECORD_KINDS,
    PastRetention,
    RetentionMark,
    RetentionPolicy,
    RetentionPreview,
    check_switch_on,
    clean_years,
    cutoff,
    preview_of,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow


class RetentionStore(Protocol):
    async def policy(self, tenant_id: UUID) -> RetentionPolicy | None: ...

    async def save_policy(self, policy: RetentionPolicy) -> None: ...

    async def marked_ids(self, tenant_id: UUID, record_kind: str) -> set[UUID]:
        """Records of this kind already marked, archived or kept."""
        ...

    async def add_marks(self, marks: Sequence[RetentionMark]) -> None: ...

    async def marks(
        self, tenant_id: UUID, *, batch_id: UUID | None, state: str | None, limit: int
    ) -> list[RetentionMark]: ...

    async def save_mark(self, mark: RetentionMark) -> None: ...


class RetentionSources(Protocol):
    async def past(
        self, tenant_id: UUID, record_kind: str, before: datetime, limit: int
    ) -> list[PastRetention]:
        """Records of this kind whose last activity is before the time, oldest first."""
        ...


class RetentionNeedsYou(Protocol):
    async def raise_batch(
        self, tenant_id: UUID, batch_id: UUID, count: int, summary: str
    ) -> None: ...


class RetentionService:
    def __init__(
        self,
        store: RetentionStore,
        sources: RetentionSources,
        *,
        needs_you: RetentionNeedsYou | None = None,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._sources = sources
        self._needs_you = needs_you
        self._audit = audit
        self._now = now
        self._new_id = new_id

    async def _audit_line(
        self, by: UUID, action: str, target: str, **detail: str | int | bool | None
    ) -> None:
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action=action,
                    target_type="record_retention",
                    target_id=target,
                    detail=detail,
                )
            )

    async def policy(self, tenant_id: UUID) -> RetentionPolicy:
        """The organization's policy, or the starter draft (job off) when none is kept."""
        return await self._store.policy(tenant_id) or RetentionPolicy(tenant_id)

    async def save_policy(
        self, tenant_id: UUID, by: UUID, *, years: Mapping[str, int], reviewed: bool
    ) -> RetentionPolicy:
        """Change the years. `reviewed` records that this person confirmed them (no longer a
        draft). Audited."""
        before = await self.policy(tenant_id)
        now = self._now()
        saved = replace(
            before,
            years=clean_years(years),
            reviewed_by=by if reviewed else before.reviewed_by,
            reviewed_at=now if reviewed else before.reviewed_at,
            updated_at=now,
            updated_by=by,
        )
        await self._store.save_policy(saved)
        await self._audit_line(
            by,
            "contacts.retention.policy_saved",
            str(tenant_id),
            reviewed=reviewed,
            **{f"years_{k}": v for k, v in saved.years.items()},
        )
        return saved

    async def set_switch(
        self, tenant_id: UUID, by: UUID, *, on: bool, previewed: int | None
    ) -> RetentionPolicy:
        """Switch the job on (after the preview) or off. Audited."""
        check_switch_on(on, previewed)
        before = await self.policy(tenant_id)
        saved = replace(before, job_on=on, updated_at=self._now(), updated_by=by)
        await self._store.save_policy(saved)
        if before.job_on != on:
            await self._audit_line(
                by, "contacts.retention.switched", str(tenant_id), on=on, previewed=previewed
            )
        return saved

    async def _past(
        self, tenant_id: UUID, policy: RetentionPolicy
    ) -> dict[str, list[PastRetention]]:
        now = self._now()
        found: dict[str, list[PastRetention]] = {}
        for kind in RECORD_KINDS:
            done = await self._store.marked_ids(tenant_id, kind)
            records = await self._sources.past(
                tenant_id, kind, cutoff(now, policy.years_for(kind)), MAX_PREVIEW
            )
            found[kind] = [r for r in records if r.record_id not in done]
        return found

    async def preview(self, tenant_id: UUID) -> RetentionPreview:
        """A dry run: the records past retention not yet marked. Changes nothing."""
        policy = await self.policy(tenant_id)
        return preview_of(self._now(), policy, await self._past(tenant_id, policy))

    async def run(self, tenant_id: UUID) -> int:
        """The scheduled job for one organization. Off: does nothing. On: marks the records
        past retention in one new batch and raises a "Needs you" item. Counts the marks."""
        policy = await self.policy(tenant_id)
        if not policy.job_on:
            return 0
        found = await self._past(tenant_id, policy)
        now = self._now()
        batch = self._new_id()
        marks = [
            RetentionMark(
                id=self._new_id(),
                tenant_id=tenant_id,
                batch_id=batch,
                record_kind=r.record_kind,
                record_id=r.record_id,
                last_activity=r.last_activity,
                marked_at=now,
            )
            for kind in RECORD_KINDS
            for r in found[kind]
        ]
        if not marks:
            return 0
        await self._store.add_marks(marks)
        if self._needs_you is not None:
            parts = ", ".join(
                f"{len(found[k])} {KIND_LABEL[k].split(' (')[0].lower()}"
                for k in RECORD_KINDS
                if found[k]
            )
            await self._needs_you.raise_batch(
                tenant_id,
                batch,
                len(marks),
                f"{len(marks)} records past retention wait for your approval to archive ({parts})",
            )
        return len(marks)

    async def marks(
        self,
        tenant_id: UUID,
        *,
        batch_id: UUID | None = None,
        state: str | None = None,
        limit: int = 200,
    ) -> list[RetentionMark]:
        return await self._store.marks(
            tenant_id, batch_id=batch_id, state=state, limit=max(1, min(limit, 500))
        )

    async def decide(
        self,
        tenant_id: UUID,
        by: UUID,
        batch_id: UUID,
        *,
        action: Literal["archive", "keep"],
        record_ids: Sequence[UUID] = (),
    ) -> list[RetentionMark]:
        """A person's decision on a batch: archive its marked records (or only those named),
        or keep them. Nothing is deleted. Audited."""
        if action not in ("archive", "keep"):
            raise ValidationError("archive or keep the records")
        wanted = set(record_ids)
        marks = [
            m
            for m in await self._store.marks(
                tenant_id, batch_id=batch_id, state="marked", limit=5000
            )
            if not wanted or m.record_id in wanted
        ]
        if not marks:
            raise NotFoundError("that batch has no records waiting for a decision")
        now = self._now()
        state = "archived" if action == "archive" else "kept"
        decided: list[RetentionMark] = []
        for mark in marks:
            changed = replace(mark, state=state, decided_by=by, decided_at=now)
            await self._store.save_mark(changed)
            decided.append(changed)
        await self._audit_line(by, f"contacts.retention.{state}", str(batch_id), count=len(decided))
        return decided
