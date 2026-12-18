"""Coordinator facade for creating, reviewing, editing, confirming, and rolling back imports."""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Sequence
from dataclasses import replace
from datetime import timedelta
from typing import Any
from uuid import UUID

from connect.modules.importing.application.pipeline import (
    ImportPipeline,
    build_target_catalog,
    parse_proposals,
)
from connect.modules.importing.application.ports import (
    ImportObjectStore,
    ImportRepository,
    TargetRegistry,
    WorkDispatcherPort,
    build_target_match_candidates,
)
from connect.modules.importing.application.rollback import RollbackService, RollbackSummary
from connect.modules.importing.domain.diff import classify_row, summarize_rows
from connect.modules.importing.domain.matching import (
    canonical_row_hash,
    compute_identity_keys,
    normalize_header_token,
)
from connect.modules.importing.domain.models import (
    CONFLICT_POLICIES,
    AuditEvent,
    ConflictPolicy,
    ImportFileRecord,
    ImportJob,
    ImportRow,
    MappingProfile,
    RecordChange,
    RowResolution,
)
from connect.modules.importing.domain.normalizers import normalize_row
from connect.modules.importing.domain.security import (
    escape_formula_cell,
    sanitize_field_key,
    validate_upload_metadata,
)
from connect.modules.importing.domain.target import EntityMatchQuery
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow


class ImportCoordinator:
    """Orchestrates interactive user actions for universal file import jobs."""

    def __init__(
        self,
        *,
        repo: ImportRepository,
        store: ImportObjectStore,
        targets: TargetRegistry,
        dispatcher: WorkDispatcherPort,
        pipeline: ImportPipeline,
        rollback: RollbackService,
        max_file_bytes: int = 50_000_000,
        retention_days: int = 30,
    ) -> None:
        self._repo = repo
        self._store = store
        self._targets = targets
        self._dispatcher = dispatcher
        self._pipeline = pipeline
        self._rollback = rollback
        self._max_file_bytes = max_file_bytes
        self._retention_days = retention_days

    async def create_job(
        self,
        *,
        tenant_id: UUID,
        entity_type: str,
        actor_id: UUID | None,
        target_scope_id: str = "",
        origin: str = "wizard",
        source_name: str = "",
        conflict_policy: ConflictPolicy = "enrich_missing",
        allow_blank_overwrite: bool = False,
        options: dict[str, Any] | None = None,
    ) -> ImportJob:
        self._targets.get(entity_type)
        if conflict_policy not in CONFLICT_POLICIES:
            raise ValidationError("unsupported conflict resolution policy")
        now = utcnow()
        job = ImportJob(
            id=new_id(),
            tenant_id=tenant_id,
            entity_type=entity_type,
            target_scope_id=target_scope_id,
            origin=origin[:40],
            source_name=" ".join(source_name.split())[:120],
            status="uploading",
            idempotency_key="",
            conflict_policy=conflict_policy,
            allow_blank_overwrite=allow_blank_overwrite,
            options=dict(options or {}),
            mapping_config={},
            summary_counts={},
            mapping_profile_id=None,
            cancel_requested=False,
            error_message="",
            concurrency_token=new_id(),
            created_by=actor_id,
            created_at=now,
            retention_expires_at=now + timedelta(days=self._retention_days),
        )
        created = await self._repo.create_job(job)
        await self._repo.add_audit(
            AuditEvent(
                id=new_id(),
                tenant_id=tenant_id,
                job_id=created.id,
                actor_id=actor_id,
                action="import.created",
                details={"entity_type": entity_type, "origin": origin},
                created_at=now,
            )
        )
        return created

    async def attach_file(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        actor_id: UUID | None,
        filename: str,
        data: bytes,
        mime_type: str = "",
    ) -> ImportFileRecord:
        job = await self._require_job(tenant_id, job_id)
        if job.retention_expires_at and job.retention_expires_at <= utcnow():
            raise ConflictError("this upload has expired")
        if job.status not in ("uploading", "ready_for_review"):
            raise ConflictError("files can only be uploaded before processing starts")
        clean_name = validate_upload_metadata(filename, data, max_bytes=self._max_file_bytes)
        file_id = new_id()
        sha256 = hashlib.sha256(data).hexdigest()
        # Display names may contain spaces and Unicode unsupported by the storage adapters.
        object_key = f"tenants/{tenant_id}/imports/{job_id}/{file_id}"
        await self._store.put(
            key=object_key,
            data=data,
            content_type=mime_type or "application/octet-stream",
        )
        rec = ImportFileRecord(
            id=file_id,
            tenant_id=tenant_id,
            job_id=job_id,
            original_filename=clean_name,
            mime_type=mime_type[:120],
            file_sha256=sha256,
            size_bytes=len(data),
            object_key=object_key,
            av_scan_status="pending",
            detected_encoding="",
            sheet_metadata=(),
            created_at=utcnow(),
        )
        await self._repo.add_files([rec])
        await self._repo.add_audit(
            AuditEvent(
                id=new_id(),
                tenant_id=tenant_id,
                job_id=job_id,
                actor_id=actor_id,
                action="import.file_attached",
                details={"file_id": str(file_id), "size_bytes": len(data)},
                created_at=utcnow(),
            )
        )
        return rec

    async def _require_importable(self, tenant_id: UUID, job_id: UUID) -> ImportJob:
        job = await self._require_job(tenant_id, job_id)
        if job.origin == "summary_only":
            raise ConflictError("summary-only uploads cannot be imported")
        if job.cancel_requested or job.status == "cancelled":
            raise ConflictError("this import was cancelled")
        if job.retention_expires_at and job.retention_expires_at <= utcnow():
            raise ConflictError("this upload has expired")
        return job

    async def analyze(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        run_inline: bool = False,
    ) -> ImportJob:
        job = await self._require_importable(tenant_id, job_id)
        files = await self._repo.list_files(tenant_id, job_id)
        if not files:
            raise ValidationError("upload at least one file before analyzing")
        if run_inline:
            return await self._pipeline.run_analyze(tenant_id, job_id)
        updated = await self._repo.save_job(replace(job, status="analyzing"))
        await self._dispatcher.dispatch_analyze(tenant_id=tenant_id, job_id=job_id)
        return updated

    async def get_job(self, tenant_id: UUID, job_id: UUID) -> ImportJob:
        return await self._require_job(tenant_id, job_id)

    async def list_jobs(
        self, tenant_id: UUID, *, entity_type: str = "", limit: int = 25, offset: int = 0
    ) -> list[ImportJob]:
        return await self._repo.list_jobs(
            tenant_id, entity_type=entity_type, limit=min(max(limit, 1), 100), offset=max(offset, 0)
        )

    async def list_files(self, tenant_id: UUID, job_id: UUID) -> list[ImportFileRecord]:
        await self._require_job(tenant_id, job_id)
        return await self._repo.list_files(tenant_id, job_id)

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
        await self._require_job(tenant_id, job_id)
        return await self._repo.list_rows(
            tenant_id,
            job_id,
            classification=classification,
            apply_status=apply_status,
            uncertain_only=uncertain_only,
            limit=min(max(limit, 1), 500),
            offset=max(offset, 0),
        )

    async def update_mapping(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        actor_id: UUID | None,
        column_targets: dict[str, str],
        custom_field_decisions: Sequence[dict[str, Any]] = (),
        conflict_policy: ConflictPolicy | None = None,
        allow_blank_overwrite: bool | None = None,
        expected_token: UUID | None = None,
    ) -> ImportJob:
        job = await self._require_job(tenant_id, job_id)
        if job.status != "ready_for_review":
            raise ConflictError("mappings can only be edited while the import is ready for review")
        if conflict_policy is not None and conflict_policy not in CONFLICT_POLICIES:
            raise ValidationError("unsupported conflict resolution policy")

        config = dict(job.mapping_config)
        columns = [dict(c) for c in config.get("columns", []) if isinstance(c, dict)]
        for col in columns:
            hdr = str(col.get("source_header", ""))
            if hdr in column_targets:
                col["target_field"] = column_targets[hdr]
                col["method"] = "manual"
        config["columns"] = columns

        proposals = [
            dict(p) for p in config.get("proposed_custom_fields", []) if isinstance(p, dict)
        ]
        by_key = {str(p.get("field_key", "")): p for p in proposals}
        header_overrides: dict[str, str] = {}
        for decision in custom_field_decisions:
            key = str(decision.get("field_key", "")).removeprefix("custom.")
            if key not in by_key:
                continue
            prop = by_key[key]
            src_hdr = str(prop.get("source_header", ""))
            if "display_label" in decision:
                prop["display_label"] = str(decision["display_label"])[:80]
            if "data_type" in decision:
                prop["data_type"] = str(decision["data_type"])
            if "approved" in decision:
                prop["approved"] = bool(decision["approved"])
            if "remap_to" in decision:
                prop["remap_to"] = str(decision["remap_to"])
            if decision.get("new_field_key"):
                prop["field_key"] = sanitize_field_key(str(decision["new_field_key"]))
            if src_hdr and src_hdr not in column_targets:
                if prop.get("remap_to"):
                    header_overrides[src_hdr] = str(prop["remap_to"])
                elif not prop.get("approved", True):
                    header_overrides[src_hdr] = ""
                else:
                    header_overrides[src_hdr] = f"custom.{prop['field_key']}"
        if header_overrides:
            for col in columns:
                hdr = str(col.get("source_header", ""))
                if hdr in header_overrides:
                    col["target_field"] = header_overrides[hdr]
                    col["method"] = (
                        "custom" if header_overrides[hdr].startswith("custom.") else "manual"
                    )
            config["columns"] = columns
        config["proposed_custom_fields"] = proposals

        updated = await self._repo.save_job(
            replace(
                job,
                mapping_config=config,
                conflict_policy=conflict_policy or job.conflict_policy,
                allow_blank_overwrite=(
                    allow_blank_overwrite
                    if allow_blank_overwrite is not None
                    else job.allow_blank_overwrite
                ),
            ),
            expected_token=expected_token,
        )
        reclassified = await self._pipeline.reclassify_existing_rows(updated)
        await self._repo.add_audit(
            AuditEvent(
                id=new_id(),
                tenant_id=tenant_id,
                job_id=job_id,
                actor_id=actor_id,
                action="import.mapping_updated",
                details={"columns_updated": len(column_targets)},
                created_at=utcnow(),
            )
        )
        return reclassified

    async def update_row(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        row_id: UUID,
        actor_id: UUID | None,
        field_edits: dict[str, str] | None = None,
        resolution_action: str | None = None,
        target_record_id: str | None = None,
    ) -> ImportRow:
        job = await self._require_job(tenant_id, job_id)
        if job.status not in ("ready_for_review", "partial_success"):
            raise ConflictError("rows can only be edited during review or partial-failure recovery")
        row = await self._repo.get_row(tenant_id, job_id, row_id)
        if row is None:
            raise NotFoundError("import row not found")

        adapter = self._targets.get(job.entity_type)
        std_fields = await adapter.get_standard_fields(tenant_id)
        custom_fields = await adapter.get_custom_fields(tenant_id)
        proposals = parse_proposals(job.mapping_config)
        catalog = build_target_catalog(std_fields, custom_fields, proposals)
        date_order = str(job.mapping_config.get("date_order", "MDY"))

        col_map: dict[str, str] = {}
        for col in job.mapping_config.get("columns", []):
            if isinstance(col, dict) and col.get("source_header") and col.get("target_field"):
                col_map[normalize_header_token(str(col["source_header"]))] = str(
                    col["target_field"]
                )

        merged_raw: dict[str, str] = {}
        for hdr, val in row.raw_payload.items():
            tgt = col_map.get(normalize_header_token(hdr), "")
            if tgt and val.strip():
                merged_raw[tgt] = val.strip()
        if field_edits:
            for key, val in field_edits.items():
                merged_raw[key] = val

        normalized, val_errors = normalize_row(merged_raw, catalog, date_order=date_order)
        identity_keys = compute_identity_keys(normalized)
        resolution = row.user_resolution
        if resolution_action is not None or target_record_id is not None or field_edits:
            action = resolution_action if resolution_action is not None else resolution.action
            if action not in ("", "create_new", "merge", "skip"):
                raise ValidationError("invalid row resolution action")
            resolution = RowResolution(
                action=action,  # type: ignore[arg-type]
                target_record_id=(
                    target_record_id
                    if target_record_id is not None
                    else resolution.target_record_id
                ),
                field_overrides={**resolution.field_overrides, **(field_edits or {})},
            )

        candidates = await adapter.find_candidate_matches(
            tenant_id,
            job.target_scope_id,
            EntityMatchQuery(
                emails=(identity_keys["email"],) if "email" in identity_keys else (),
                phones_e164=(identity_keys["phone_e164"],) if "phone_e164" in identity_keys else (),
                external_ids=(
                    (identity_keys["external_id"],) if "external_id" in identity_keys else ()
                ),
                composite_name_companies=(
                    (identity_keys["composite_name_company"],)
                    if "composite_name_company" in identity_keys
                    else ()
                ),
                composite_name_phones=(
                    (identity_keys["composite_name_phone"],)
                    if "composite_name_phone" in identity_keys
                    else ()
                ),
            ),
        )
        matched = build_target_match_candidates(identity_keys, normalized, candidates)
        if resolution.action == "skip":
            classification = "skipped"
        elif resolution.action == "create_new" and not val_errors:
            classification = "new"
        elif resolution.action == "merge" and not val_errors:
            classification = "update"
        else:
            outcome = classify_row(
                normalized_payload=normalized,
                validation_errors=val_errors,
                uncertainties=(),
                intra_batch_duplicate=False,
                candidate=matched,
                policy=job.conflict_policy,
                allow_blank_overwrite=job.allow_blank_overwrite,
                protected_fields=adapter.get_protected_field_keys(),
            )
            classification = outcome.classification

        updated_row = replace(
            row,
            normalized_payload=normalized,
            identity_keys=identity_keys,
            row_content_hash=canonical_row_hash(normalized),
            validation_errors=tuple(val_errors),
            extraction_uncertainties=(),
            user_resolution=resolution,
            classification=classification,
            matched_record_id=matched.record.record_id if matched else row.matched_record_id,
        )
        await self._repo.save_row(updated_row)

        all_rows = await self._repo.list_all_rows(tenant_id, job_id)
        await self._repo.save_job(replace(job, summary_counts=summarize_rows(all_rows, proposals)))
        await self._repo.add_audit(
            AuditEvent(
                id=new_id(),
                tenant_id=tenant_id,
                job_id=job_id,
                actor_id=actor_id,
                action="import.row_edited",
                details={"row_id": str(row_id), "classification": classification},
                created_at=utcnow(),
            )
        )
        return updated_row

    async def confirm(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        actor_id: UUID | None,
        idempotency_key: str = "",
        expected_token: UUID | None = None,
        run_inline: bool = False,
    ) -> ImportJob:
        if idempotency_key:
            existing = await self._repo.find_by_idempotency(tenant_id, idempotency_key)
            if existing is not None:
                if existing.id != job_id:
                    raise ConflictError("idempotency key was already used for another import")
                return existing

        job = await self._require_importable(tenant_id, job_id)
        if job.status in ("queued", "processing", "completed"):
            return job
        if job.status != "ready_for_review":
            raise ConflictError("import job must be analyzed before confirmation")

        updated = await self._repo.save_job(
            replace(job, status="queued", idempotency_key=idempotency_key[:128]),
            expected_token=expected_token,
        )
        await self._repo.add_audit(
            AuditEvent(
                id=new_id(),
                tenant_id=tenant_id,
                job_id=job_id,
                actor_id=actor_id,
                action="import.confirmed",
                details={"inline": run_inline},
                created_at=utcnow(),
            )
        )
        if run_inline:
            return await self._pipeline.run_commit(tenant_id, job_id, retry_only=False)
        await self._dispatcher.dispatch_commit(tenant_id=tenant_id, job_id=job_id)
        return updated

    async def cancel(self, *, tenant_id: UUID, job_id: UUID, actor_id: UUID | None) -> ImportJob:
        await self._require_job(tenant_id, job_id)
        # The row lock makes this wait for a batch that is committing, then stop later ones.
        updated = await self._repo.request_cancel(tenant_id, job_id)
        if updated is None or updated.status in ("completed", "failed", "rolled_back"):
            return await self._require_job(tenant_id, job_id)
        await self._repo.add_audit(
            AuditEvent(
                id=new_id(),
                tenant_id=tenant_id,
                job_id=job_id,
                actor_id=actor_id,
                action="import.cancelled",
                details={},
                created_at=utcnow(),
            )
        )
        return updated

    async def retry_failed(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        actor_id: UUID | None,
        run_inline: bool = False,
    ) -> ImportJob:
        job = await self._require_importable(tenant_id, job_id)
        if job.status not in ("partial_success", "failed"):
            raise ConflictError("only failed or partial imports can be retried")
        updated = await self._repo.save_job(replace(job, status="queued", cancel_requested=False))
        await self._repo.add_audit(
            AuditEvent(
                id=new_id(),
                tenant_id=tenant_id,
                job_id=job_id,
                actor_id=actor_id,
                action="import.retried",
                details={},
                created_at=utcnow(),
            )
        )
        if run_inline:
            return await self._pipeline.run_commit(tenant_id, job_id, retry_only=True)
        await self._dispatcher.dispatch_commit(tenant_id=tenant_id, job_id=job_id, retry_only=True)
        return updated

    async def export_rejected_csv(self, tenant_id: UUID, job_id: UUID) -> bytes:
        """Build CSV of invalid or failed rows with formula-injection protection (FR 20, 23)."""
        await self._require_job(tenant_id, job_id)
        rows = await self._repo.list_all_rows(tenant_id, job_id)
        rejected = [r for r in rows if r.classification == "invalid" or r.apply_status == "failed"]

        headers: list[str] = []
        for row in rejected:
            for key in row.raw_payload:
                if key not in headers:
                    headers.append(key)

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([*headers, "_Import_Row", "_Import_Errors"])
        for row in rejected:
            err_parts = [issue.message for issue in row.validation_errors]
            if row.apply_error:
                err_parts.append(row.apply_error)
            writer.writerow(
                [
                    *[escape_formula_cell(row.raw_payload.get(h, "")) for h in headers],
                    str(row.row_index),
                    escape_formula_cell("; ".join(err_parts) or "rejected"),
                ]
            )
        return buf.getvalue().encode("utf-8-sig")

    async def rollback(
        self,
        *,
        tenant_id: UUID,
        job_id: UUID,
        actor_id: UUID | None,
        dry_run: bool = False,
    ) -> RollbackSummary:
        return await self._rollback.rollback(tenant_id, job_id, actor_id=actor_id, dry_run=dry_run)

    async def list_changes(self, tenant_id: UUID, job_id: UUID) -> list[RecordChange]:
        await self._require_job(tenant_id, job_id)
        return await self._repo.list_changes(tenant_id, job_id)

    async def list_profiles(
        self, tenant_id: UUID, *, entity_type: str = ""
    ) -> list[MappingProfile]:
        return await self._repo.list_profiles(tenant_id, entity_type=entity_type)

    async def _require_job(self, tenant_id: UUID, job_id: UUID) -> ImportJob:
        found = await self._repo.get_job(tenant_id, job_id)
        if found is None:
            raise NotFoundError("import job not found")
        return found
