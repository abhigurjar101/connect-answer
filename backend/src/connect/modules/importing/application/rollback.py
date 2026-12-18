"""Conflict-checked safe rollback for applied import jobs (FR 20)."""

from __future__ import annotations

from dataclasses import dataclass, replace
from uuid import UUID

from connect.modules.importing.application.ports import ImportRepository, TargetRegistry
from connect.modules.importing.domain.models import AuditEvent
from connect.modules.importing.domain.target import RevertOutcome
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class RollbackSummary:
    job_id: UUID
    dry_run: bool
    reverted: int
    skipped_conflict: int
    partial_conflict: int
    outcomes: tuple[RevertOutcome, ...]


class RollbackService:
    """Reverts an applied import batch without affecting subsequent unrelated edits."""

    def __init__(self, *, repo: ImportRepository, targets: TargetRegistry) -> None:
        self._repo = repo
        self._targets = targets

    async def rollback(
        self,
        tenant_id: UUID,
        job_id: UUID,
        *,
        actor_id: UUID | None,
        dry_run: bool = False,
    ) -> RollbackSummary:
        job = await self._repo.get_job(tenant_id, job_id)
        if job is None:
            raise NotFoundError("import job not found")
        if job.status not in ("completed", "partial_success", "cancelled", "rolled_back"):
            raise ConflictError("only imports that applied changes can be rolled back")

        changes = await self._repo.list_changes(tenant_id, job_id, only_unreverted=True)
        if not changes:
            return RollbackSummary(
                job_id=job_id,
                dry_run=dry_run,
                reverted=0,
                skipped_conflict=0,
                partial_conflict=0,
                outcomes=(),
            )

        adapter = self._targets.get(job.entity_type)
        outcomes = await adapter.revert_changes(tenant_id, changes, dry_run=dry_run)

        reverted = sum(1 for o in outcomes if o.status == "reverted")
        skipped = sum(1 for o in outcomes if o.status == "skipped_conflict")
        partial = sum(1 for o in outcomes if o.status == "partial_conflict")

        if not dry_run:
            await self._repo.mark_changes_reverted(tenant_id, outcomes)
            await self._repo.save_job(replace(job, status="rolled_back"))
            await self._repo.add_audit(
                AuditEvent(
                    id=new_id(),
                    tenant_id=tenant_id,
                    job_id=job_id,
                    actor_id=actor_id,
                    action="import.rolled_back",
                    details={
                        "reverted": reverted,
                        "skipped_conflict": skipped,
                        "partial_conflict": partial,
                    },
                    created_at=utcnow(),
                )
            )

        return RollbackSummary(
            job_id=job_id,
            dry_run=dry_run,
            reverted=reverted,
            skipped_conflict=skipped,
            partial_conflict=partial,
            outcomes=tuple(outcomes),
        )
