"""Async SQLAlchemy repository for staged universal imports."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from itertools import batched
from typing import Any, Literal, cast
from uuid import UUID

from sqlalchemy import Select, delete, desc, func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.importing.domain.models import (
    AuditEvent,
    AvScanStatus,
    ChangeOperation,
    ConflictPolicy,
    ExtractionUncertainty,
    ImportFileRecord,
    ImportJob,
    ImportRow,
    JobStatus,
    MappingProfile,
    RecordChange,
    RollbackStatus,
    RowClassification,
    RowResolution,
    SheetInfo,
    ValidationIssue,
)
from connect.modules.importing.domain.target import RevertOutcome
from connect.modules.importing.infrastructure.models import (
    ImportAuditLogRow,
    ImportFileRow,
    ImportJobRow,
    ImportMappingProfileRow,
    ImportRecordChangeRow,
    ImportRowRow,
)
from connect.platform.common.time import utcnow
from connect.platform.persistence.concurrency import expect_token


def _expired_jobs(tenant_id: UUID) -> Select[UUID]:
    return select(ImportJobRow.id).where(
        ImportJobRow.tenant_id == tenant_id,
        ImportJobRow.retention_expires_at <= utcnow(),
    )


def _job_of(row: ImportJobRow) -> ImportJob:
    return ImportJob(
        id=row.id,
        tenant_id=row.tenant_id,
        entity_type=row.entity_type,
        target_scope_id=row.target_scope_id,
        origin=row.origin,
        source_name=row.source_name,
        status=cast(JobStatus, row.status),
        idempotency_key=row.idempotency_key,
        conflict_policy=cast(ConflictPolicy, row.conflict_policy),
        allow_blank_overwrite=row.allow_blank_overwrite,
        options=dict(row.options),
        mapping_config=dict(row.mapping_config),
        summary_counts={str(k): int(v) for k, v in dict(row.summary_counts).items()},
        mapping_profile_id=row.mapping_profile_id,
        cancel_requested=row.cancel_requested,
        error_message=row.error_message,
        concurrency_token=row.concurrency_token,
        created_by=row.created_by,
        created_at=row.created_at,
        started_at=row.started_at,
        completed_at=row.completed_at,
        retention_expires_at=row.retention_expires_at,
    )


def _file_of(row: ImportFileRow) -> ImportFileRecord:
    sheets = tuple(
        SheetInfo(
            name=str(item.get("name", "")),
            row_count=int(item.get("row_count", 0)),
            column_count=int(item.get("column_count", 0)),
            headers=tuple(str(h) for h in item.get("headers", [])),
            selected=bool(item.get("selected", True)),
        )
        for item in row.sheet_metadata
        if isinstance(item, dict)
    )
    return ImportFileRecord(
        id=row.id,
        tenant_id=row.tenant_id,
        job_id=row.job_id,
        original_filename=row.original_filename,
        mime_type=row.mime_type,
        file_sha256=row.file_sha256,
        size_bytes=row.size_bytes,
        object_key=row.object_key,
        av_scan_status=cast(AvScanStatus, row.av_scan_status),
        detected_encoding=row.detected_encoding,
        sheet_metadata=sheets,
        created_at=row.created_at,
    )


def _row_of(row: ImportRowRow) -> ImportRow:
    res = row.user_resolution or {}
    action = str(res.get("action", ""))
    typed_action: Literal["", "create_new", "merge", "skip"] = ""
    if action == "create_new":
        typed_action = "create_new"
    elif action == "merge":
        typed_action = "merge"
    elif action == "skip":
        typed_action = "skip"
    resolution = RowResolution(
        action=typed_action,
        target_record_id=str(res.get("target_record_id", "")),
        field_overrides={str(k): str(v) for k, v in dict(res.get("field_overrides", {})).items()},
    )
    issues = tuple(
        ValidationIssue(
            field=str(item.get("field", "")),
            code=str(item.get("code", "")),
            message=str(item.get("message", "")),
        )
        for item in row.validation_errors
        if isinstance(item, dict)
    )
    uncertainties = tuple(
        ExtractionUncertainty(
            field=str(item.get("field", "")),
            confidence=float(item.get("confidence", 0.0)),
            quote=str(item.get("quote", "")),
            page=int(item.get("page", 1)),
            reason=str(item.get("reason", "")),
        )
        for item in row.extraction_uncertainties
        if isinstance(item, dict)
    )
    return ImportRow(
        id=row.id,
        tenant_id=row.tenant_id,
        job_id=row.job_id,
        file_id=row.file_id,
        sheet_name=row.sheet_name,
        row_index=row.row_index,
        row_content_hash=row.row_content_hash,
        raw_payload={str(k): str(v) for k, v in dict(row.raw_payload).items()},
        normalized_payload={str(k): str(v) for k, v in dict(row.normalized_payload).items()},
        identity_keys={str(k): str(v) for k, v in dict(row.identity_keys).items()},
        classification=cast(RowClassification, row.classification),
        matched_record_id=row.matched_record_id,
        match_method=row.match_method,
        match_confidence=row.match_confidence,
        validation_errors=issues,
        extraction_uncertainties=uncertainties,
        user_resolution=resolution,
        apply_status=cast(Any, row.apply_status),
        apply_error=row.apply_error,
    )


def _row_dict(row: ImportRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "tenant_id": row.tenant_id,
        "job_id": row.job_id,
        "file_id": row.file_id,
        "sheet_name": row.sheet_name,
        "row_index": row.row_index,
        "row_content_hash": row.row_content_hash,
        "raw_payload": row.raw_payload,
        "normalized_payload": row.normalized_payload,
        "identity_keys": row.identity_keys,
        "classification": row.classification,
        "matched_record_id": row.matched_record_id,
        "match_method": row.match_method,
        "match_confidence": row.match_confidence,
        "validation_errors": [
            {"field": i.field, "code": i.code, "message": i.message} for i in row.validation_errors
        ],
        "extraction_uncertainties": [
            {
                "field": u.field,
                "confidence": u.confidence,
                "quote": u.quote,
                "page": u.page,
                "reason": u.reason,
            }
            for u in row.extraction_uncertainties
        ],
        "user_resolution": {
            "action": row.user_resolution.action,
            "target_record_id": row.user_resolution.target_record_id,
            "field_overrides": row.user_resolution.field_overrides,
        },
        "apply_status": row.apply_status,
        "apply_error": row.apply_error,
    }


def _change_of(row: ImportRecordChangeRow) -> RecordChange:
    return RecordChange(
        id=row.id,
        tenant_id=row.tenant_id,
        job_id=row.job_id,
        import_row_id=row.import_row_id,
        entity_type=row.entity_type,
        record_id=row.record_id,
        operation=cast(ChangeOperation, row.operation),
        before_snapshot=dict(row.before_snapshot),
        after_snapshot=dict(row.after_snapshot),
        changed_fields=tuple(str(f) for f in row.changed_fields),
        rolled_back_at=row.rolled_back_at,
        rollback_status=cast(RollbackStatus, row.rollback_status),
        rollback_note=row.rollback_note,
        created_at=row.created_at,
    )


def _profile_of(row: ImportMappingProfileRow) -> MappingProfile:
    return MappingProfile(
        id=row.id,
        tenant_id=row.tenant_id,
        entity_type=row.entity_type,
        name=row.name,
        header_signature=row.header_signature,
        headers=tuple(str(h) for h in row.headers),
        mapping=dict(row.mapping),
        approved_by=row.approved_by,
        usage_count=row.usage_count,
        last_used_at=row.last_used_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlImportRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create_job(self, job: ImportJob) -> ImportJob:
        row = ImportJobRow(
            id=job.id,
            tenant_id=job.tenant_id,
            entity_type=job.entity_type,
            target_scope_id=job.target_scope_id,
            origin=job.origin,
            source_name=job.source_name,
            status=job.status,
            idempotency_key=job.idempotency_key,
            conflict_policy=job.conflict_policy,
            allow_blank_overwrite=job.allow_blank_overwrite,
            options=job.options,
            mapping_config=job.mapping_config,
            summary_counts=job.summary_counts,
            mapping_profile_id=job.mapping_profile_id,
            cancel_requested=job.cancel_requested,
            error_message=job.error_message,
            concurrency_token=job.concurrency_token,
            created_by=job.created_by,
            created_at=job.created_at,
            started_at=job.started_at,
            completed_at=job.completed_at,
            retention_expires_at=job.retention_expires_at,
        )
        self._session.add(row)
        await self._session.flush()
        return _job_of(row)

    async def get_job(self, tenant_id: UUID, job_id: UUID) -> ImportJob | None:
        row = await self._session.scalar(
            select(ImportJobRow)
            .where(ImportJobRow.tenant_id == tenant_id, ImportJobRow.id == job_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _job_of(row)

    async def find_by_idempotency(self, tenant_id: UUID, idempotency_key: str) -> ImportJob | None:
        row = await self._session.scalar(
            select(ImportJobRow)
            .where(
                ImportJobRow.tenant_id == tenant_id,
                ImportJobRow.idempotency_key == idempotency_key,
            )
            .execution_options(populate_existing=True)
        )
        return None if row is None else _job_of(row)

    async def list_jobs(
        self, tenant_id: UUID, *, entity_type: str = "", limit: int = 25, offset: int = 0
    ) -> list[ImportJob]:
        stmt = select(ImportJobRow).where(ImportJobRow.tenant_id == tenant_id)
        if entity_type:
            stmt = stmt.where(ImportJobRow.entity_type == entity_type)
        rows = await self._session.scalars(
            stmt.order_by(desc(ImportJobRow.created_at)).limit(limit).offset(offset)
        )
        return [_job_of(row) for row in rows]

    async def save_job(self, job: ImportJob, *, expected_token: UUID | None = None) -> ImportJob:
        row = await self._session.scalar(
            select(ImportJobRow)
            .where(ImportJobRow.tenant_id == job.tenant_id, ImportJobRow.id == job.id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return await self.create_job(job)
        if expected_token is not None:
            expect_token(row, expected_token)
        row.status = job.status
        row.idempotency_key = job.idempotency_key
        row.conflict_policy = job.conflict_policy
        row.allow_blank_overwrite = job.allow_blank_overwrite
        row.options = job.options
        row.mapping_config = job.mapping_config
        row.summary_counts = job.summary_counts
        row.mapping_profile_id = job.mapping_profile_id
        row.cancel_requested = job.cancel_requested
        row.error_message = job.error_message
        row.started_at = job.started_at
        row.completed_at = job.completed_at
        row.retention_expires_at = job.retention_expires_at
        await self._session.flush()
        return _job_of(row)

    async def request_cancel(self, tenant_id: UUID, job_id: UUID) -> ImportJob | None:
        row = await self._session.scalar(
            select(ImportJobRow)
            .where(ImportJobRow.tenant_id == tenant_id, ImportJobRow.id == job_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        if row.status not in ("completed", "failed", "cancelled", "rolled_back"):
            row.cancel_requested = True
            if row.status in ("uploading", "ready_for_review", "queued", "processing"):
                row.status = "cancelled"
            await self._session.flush()
        return _job_of(row)

    async def add_files(self, files: Sequence[ImportFileRecord]) -> None:
        if not files:
            return
        await self._session.execute(
            insert(ImportFileRow).values(
                [
                    {
                        "id": f.id,
                        "tenant_id": f.tenant_id,
                        "job_id": f.job_id,
                        "original_filename": f.original_filename,
                        "mime_type": f.mime_type,
                        "file_sha256": f.file_sha256,
                        "size_bytes": f.size_bytes,
                        "object_key": f.object_key,
                        "av_scan_status": f.av_scan_status,
                        "detected_encoding": f.detected_encoding,
                        "sheet_metadata": [
                            {
                                "name": s.name,
                                "row_count": s.row_count,
                                "column_count": s.column_count,
                                "headers": list(s.headers),
                                "selected": s.selected,
                            }
                            for s in f.sheet_metadata
                        ],
                        "created_at": f.created_at,
                    }
                    for f in files
                ]
            )
        )

    async def list_files(self, tenant_id: UUID, job_id: UUID) -> list[ImportFileRecord]:
        rows = await self._session.scalars(
            select(ImportFileRow)
            .where(ImportFileRow.tenant_id == tenant_id, ImportFileRow.job_id == job_id)
            .order_by(ImportFileRow.created_at)
        )
        return [_file_of(row) for row in rows]

    async def update_file_scan(
        self,
        tenant_id: UUID,
        file_id: UUID,
        *,
        av_scan_status: str,
        detected_encoding: str = "",
        sheet_metadata: Sequence[dict[str, Any]] = (),
    ) -> None:
        values: dict[str, Any] = {"av_scan_status": av_scan_status}
        if detected_encoding:
            values["detected_encoding"] = detected_encoding
        if sheet_metadata:
            values["sheet_metadata"] = list(sheet_metadata)
        await self._session.execute(
            update(ImportFileRow)
            .where(ImportFileRow.tenant_id == tenant_id, ImportFileRow.id == file_id)
            .values(**values)
        )

    async def replace_rows(self, tenant_id: UUID, job_id: UUID, rows: Sequence[ImportRow]) -> None:
        await self._session.execute(
            delete(ImportRowRow).where(
                ImportRowRow.tenant_id == tenant_id, ImportRowRow.job_id == job_id
            )
        )
        for start in range(0, len(rows), 500):
            chunk = rows[start : start + 500]
            await self._session.execute(insert(ImportRowRow).values([_row_dict(r) for r in chunk]))

    async def list_rows(
        self,
        tenant_id: UUID,
        job_id: UUID,
        *,
        classification: str = "",
        apply_status: str = "",
        uncertain_only: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[ImportRow], int]:
        filters: list[Any] = [
            ImportRowRow.tenant_id == tenant_id,
            ImportRowRow.job_id == job_id,
        ]
        if classification:
            filters.append(ImportRowRow.classification == classification)
        if apply_status:
            filters.append(ImportRowRow.apply_status == apply_status)
        if uncertain_only:
            filters.append(func.jsonb_array_length(ImportRowRow.extraction_uncertainties) > 0)

        total = int(
            await self._session.scalar(
                select(func.count()).select_from(ImportRowRow).where(*filters)
            )
            or 0
        )
        rows = await self._session.scalars(
            select(ImportRowRow)
            .where(*filters)
            # Each worksheet starts at row one. Ties must not move between pages.
            .order_by(ImportRowRow.row_index, ImportRowRow.id)
            .limit(limit)
            .offset(offset)
        )
        return [_row_of(r) for r in rows], total

    async def list_all_rows(self, tenant_id: UUID, job_id: UUID) -> list[ImportRow]:
        rows = await self._session.scalars(
            select(ImportRowRow)
            .where(ImportRowRow.tenant_id == tenant_id, ImportRowRow.job_id == job_id)
            .order_by(ImportRowRow.row_index, ImportRowRow.id)
        )
        return [_row_of(r) for r in rows]

    async def get_row(self, tenant_id: UUID, job_id: UUID, row_id: UUID) -> ImportRow | None:
        row = await self._session.scalar(
            select(ImportRowRow)
            .where(
                ImportRowRow.tenant_id == tenant_id,
                ImportRowRow.job_id == job_id,
                ImportRowRow.id == row_id,
            )
            .execution_options(populate_existing=True)
        )
        return None if row is None else _row_of(row)

    async def save_row(self, row: ImportRow) -> None:
        data = _row_dict(row)
        data.pop("id")
        data.pop("tenant_id")
        data.pop("job_id")
        data.pop("file_id")
        await self._session.execute(
            update(ImportRowRow)
            .where(
                ImportRowRow.tenant_id == row.tenant_id,
                ImportRowRow.job_id == row.job_id,
                ImportRowRow.id == row.id,
            )
            .values(**data)
        )

    async def update_rows_apply_status(
        self,
        tenant_id: UUID,
        updates: Sequence[tuple[UUID, str, str]],
    ) -> None:
        for row_id, status, err in updates:
            await self._session.execute(
                update(ImportRowRow)
                .where(ImportRowRow.tenant_id == tenant_id, ImportRowRow.id == row_id)
                .values(apply_status=status, apply_error=err)
            )

    async def add_changes(self, changes: Sequence[RecordChange]) -> None:
        if not changes:
            return
        await self._session.execute(
            insert(ImportRecordChangeRow).values(
                [
                    {
                        "id": c.id,
                        "tenant_id": c.tenant_id,
                        "job_id": c.job_id,
                        "import_row_id": c.import_row_id,
                        "entity_type": c.entity_type,
                        "record_id": c.record_id,
                        "operation": c.operation,
                        "before_snapshot": c.before_snapshot,
                        "after_snapshot": c.after_snapshot,
                        "changed_fields": list(c.changed_fields),
                        "rolled_back_at": c.rolled_back_at,
                        "rollback_status": c.rollback_status,
                        "rollback_note": c.rollback_note,
                        "created_at": c.created_at or utcnow(),
                    }
                    for c in changes
                ]
            )
        )

    async def inserted_record_ids(self, tenant_id: UUID, job_id: UUID) -> set[str]:
        # A partial retry needs only IDs, not every before/after snapshot.
        change = ImportRecordChangeRow
        stmt = select(change.record_id).where(
            change.tenant_id == tenant_id,
            change.job_id == job_id,
            change.operation == "insert",
            change.rolled_back_at.is_(None),
        )
        return set(await self._session.scalars(stmt))

    async def list_changes(
        self, tenant_id: UUID, job_id: UUID, *, only_unreverted: bool = False
    ) -> list[RecordChange]:
        stmt = select(ImportRecordChangeRow).where(
            ImportRecordChangeRow.tenant_id == tenant_id,
            ImportRecordChangeRow.job_id == job_id,
        )
        if only_unreverted:
            stmt = stmt.where(ImportRecordChangeRow.rolled_back_at.is_(None))
        rows = await self._session.scalars(stmt.order_by(desc(ImportRecordChangeRow.created_at)))
        return [_change_of(row) for row in rows]

    async def mark_changes_reverted(
        self, tenant_id: UUID, outcomes: Sequence[RevertOutcome]
    ) -> None:
        now = utcnow()
        for out in outcomes:
            await self._session.execute(
                update(ImportRecordChangeRow)
                .where(
                    ImportRecordChangeRow.tenant_id == tenant_id,
                    ImportRecordChangeRow.id == out.change_id,
                )
                .values(
                    rolled_back_at=now,
                    rollback_status=out.status,
                    rollback_note=out.note[:500],
                )
            )

    async def list_profiles(
        self, tenant_id: UUID, *, entity_type: str = ""
    ) -> list[MappingProfile]:
        stmt = select(ImportMappingProfileRow).where(ImportMappingProfileRow.tenant_id == tenant_id)
        if entity_type:
            stmt = stmt.where(ImportMappingProfileRow.entity_type == entity_type)
        rows = await self._session.scalars(
            stmt.order_by(desc(ImportMappingProfileRow.last_used_at))
        )
        return [_profile_of(row) for row in rows]

    async def save_profile(self, profile: MappingProfile) -> MappingProfile:
        existing = await self._session.scalar(
            select(ImportMappingProfileRow).where(
                ImportMappingProfileRow.tenant_id == profile.tenant_id,
                ImportMappingProfileRow.entity_type == profile.entity_type,
                ImportMappingProfileRow.header_signature == profile.header_signature,
            )
        )
        if existing is not None:
            existing.name = profile.name
            existing.headers = list(profile.headers)
            existing.mapping = profile.mapping
            existing.approved_by = profile.approved_by
            existing.usage_count += 1
            existing.last_used_at = profile.last_used_at
            existing.updated_at = profile.updated_at
            await self._session.flush()
            return _profile_of(existing)
        row = ImportMappingProfileRow(
            id=profile.id,
            tenant_id=profile.tenant_id,
            entity_type=profile.entity_type,
            name=profile.name,
            header_signature=profile.header_signature,
            headers=list(profile.headers),
            mapping=profile.mapping,
            approved_by=profile.approved_by,
            usage_count=profile.usage_count,
            last_used_at=profile.last_used_at,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
        )
        self._session.add(row)
        await self._session.flush()
        return _profile_of(row)

    async def add_audit(self, event: AuditEvent) -> None:
        await self._session.execute(
            insert(ImportAuditLogRow).values(
                id=event.id,
                tenant_id=event.tenant_id,
                job_id=event.job_id,
                actor_id=event.actor_id,
                action=event.action,
                details=event.details,
                created_at=event.created_at,
            )
        )

    async def acquire_identity_locks(self, tenant_id: UUID, lock_keys: Sequence[str]) -> None:
        """Acquire sorted transaction-scoped PostgreSQL advisory locks to serialize concurrent
        writes sharing normalized identities (FR 18)."""
        for token in sorted(set(lock_keys)):
            raw = f"{tenant_id}:{token}".encode()
            lock_id = int.from_bytes(hashlib.blake2b(raw, digest_size=8).digest(), signed=True)
            await self._session.execute(
                text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": lock_id}
            )

    async def purge_expired_raw_data(self, tenant_id: UUID) -> list[str]:
        expired_jobs = _expired_jobs(tenant_id)
        await self._session.execute(
            update(ImportRowRow)
            .where(
                ImportRowRow.tenant_id == tenant_id,
                ImportRowRow.job_id.in_(expired_jobs),
                ImportRowRow.raw_payload != {},
            )
            .values(raw_payload={})
        )
        # Keep the key until the store acknowledges deletion. Concurrent passes
        # skip files already claimed by this transaction.
        return list(
            await self._session.scalars(
                select(ImportFileRow.object_key)
                .where(
                    ImportFileRow.tenant_id == tenant_id,
                    ImportFileRow.job_id.in_(expired_jobs),
                    ImportFileRow.object_key != "",
                )
                .with_for_update(skip_locked=True)
            )
        )

    async def mark_expired_blobs_deleted(self, tenant_id: UUID, keys: Sequence[str]) -> None:
        expired_jobs = _expired_jobs(tenant_id)
        for batch in batched(keys, 500, strict=False):
            await self._session.execute(
                update(ImportFileRow)
                .where(
                    ImportFileRow.tenant_id == tenant_id,
                    ImportFileRow.job_id.in_(expired_jobs),
                    ImportFileRow.object_key.in_(batch),
                )
                .values(object_key="")
            )
