"""HTTP endpoints for Universal Intelligent File Imports (`/tenants/{tenant_id}/imports`)."""

from __future__ import annotations

import base64
import binascii
from typing import Annotated, Literal, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from connect.modules.importing.api.dependencies import ImportingClient, get_importing
from connect.modules.importing.api.permissions import (
    CHANGE,
    ROLLBACK,
    SEE,
    can_manage_custom_fields,
)
from connect.modules.importing.api.schemas import (
    AnalyzeImportBody,
    AttachFileBase64Body,
    ConfirmImportBody,
    CreateImportJobBody,
    DocumentSummaryModel,
    FieldDefinitionModel,
    ImportChangeModel,
    ImportChangesResponse,
    ImportFileModel,
    ImportFilesResponse,
    ImportJobModel,
    ImportJobsResponse,
    ImportRowModel,
    ImportRowsResponse,
    MappingProfileModel,
    MappingProfilesResponse,
    RollbackBody,
    RollbackResponse,
    TargetEntityTypesResponse,
    TargetFieldsResponse,
    UpdateMappingBody,
    UpdateRowBody,
)
from connect.modules.importing.application.pipeline import parse_proposals
from connect.modules.importing.domain.models import CONFLICT_POLICIES, ConflictPolicy
from connect.platform.common.errors import (
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)

router = APIRouter(prefix="/tenants/{tenant_id}/imports", tags=["imports"])

Client = Annotated[ImportingClient, Depends(get_importing)]
Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]


def _conflict_policy(value: str) -> ConflictPolicy:
    if value not in CONFLICT_POLICIES:
        raise ValidationError("unsupported conflict resolution policy")
    return cast(
        Literal["skip", "enrich_missing", "update_existing", "manual_review"],
        value,
    )


@router.get("/targets", **SEE)
async def list_import_targets(client: Client) -> TargetEntityTypesResponse:
    """List registered target entities supported for importing."""
    return TargetEntityTypesResponse(entity_types=list(client.targets.list_types()))


@router.get("/targets/{entity_type}/fields", **SEE)
async def get_target_fields(entity_type: str, client: Client) -> TargetFieldsResponse:
    """Return standard and existing tenant custom fields for a target entity."""
    adapter = client.targets.get(entity_type)
    standard = await adapter.get_standard_fields(client.tenant_id)
    custom = await adapter.get_custom_fields(client.tenant_id)
    return TargetFieldsResponse(
        entity_type=entity_type,
        standard_fields=[FieldDefinitionModel.of(f) for f in standard],
        custom_fields=[FieldDefinitionModel.of(f) for f in custom],
    )


@router.get("/jobs", **SEE)
async def list_import_jobs(
    client: Client,
    entity_type: Annotated[str, Query(max_length=60)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Offset = 0,
) -> ImportJobsResponse:
    """List recent universal import jobs for the tenant."""
    jobs = await client.coordinator.list_jobs(
        client.tenant_id, entity_type=entity_type, limit=limit, offset=offset
    )
    return ImportJobsResponse(jobs=[ImportJobModel.of(j) for j in jobs])


@router.post("/jobs", **CHANGE)
async def create_import_job(body: CreateImportJobBody, client: Client) -> ImportJobModel:
    """Create a staged import job prior to file upload."""
    job = await client.coordinator.create_job(
        tenant_id=client.tenant_id,
        entity_type=body.entity_type,
        actor_id=client.user_id,
        target_scope_id=body.target_scope_id,
        origin=body.origin,
        source_name=body.source_name,
        conflict_policy=_conflict_policy(body.conflict_policy),
        allow_blank_overwrite=body.allow_blank_overwrite,
        options=body.options,
    )
    return ImportJobModel.of(job)


@router.get("/jobs/{job_id}", **SEE)
async def get_import_job(job_id: UUID, client: Client) -> ImportJobModel:
    """Fetch a single import job's status, mapping config, and summary counts."""
    job = await client.coordinator.get_job(client.tenant_id, job_id)
    return ImportJobModel.of(job)


@router.post("/jobs/{job_id}/files", **CHANGE)
async def attach_import_file_json(
    job_id: UUID,
    body: AttachFileBase64Body,
    client: Client,
) -> ImportFileModel:
    """Upload one file as base64 JSON and attach it to an import job."""
    try:
        data = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValidationError("uploaded file data could not be decoded") from exc
    rec = await client.coordinator.attach_file(
        tenant_id=client.tenant_id,
        job_id=job_id,
        actor_id=client.user_id,
        filename=body.filename,
        data=data,
        mime_type=body.mime_type,
    )
    return ImportFileModel.of(rec)


@router.post("/jobs/{job_id}/files/raw", **CHANGE)
async def attach_import_file_raw(
    job_id: UUID,
    request: Request,
    client: Client,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
) -> ImportFileModel:
    """Upload one binary file as the raw HTTP request body."""
    chunks: list[bytes] = []
    total = 0
    limit = client.max_file_bytes
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise ValidationError(
                f"file size exceeds maximum allowed limit ({limit // (1024 * 1024)} MB)"
            )
        chunks.append(chunk)
    data = b"".join(chunks)
    mime_type = request.headers.get("content-type", "").split(";")[0].strip()
    rec = await client.coordinator.attach_file(
        tenant_id=client.tenant_id,
        job_id=job_id,
        actor_id=client.user_id,
        filename=filename,
        data=data,
        mime_type=mime_type,
    )
    return ImportFileModel.of(rec)


@router.get("/jobs/{job_id}/files", **SEE)
async def list_import_files(job_id: UUID, client: Client) -> ImportFilesResponse:
    """List uploaded files attached to a staged import job."""
    files = await client.coordinator.list_files(client.tenant_id, job_id)
    return ImportFilesResponse(files=[ImportFileModel.of(f) for f in files])


@router.post("/jobs/{job_id}/files/{file_id}/summary", **SEE)
async def summarize_import_file(
    job_id: UUID,
    file_id: UUID,
    client: Client,
    response: Response,
) -> DocumentSummaryModel:
    """Read one uploaded file, in any supported format, and say what the document contains.

    Works before or without analysis, so a narrative document that holds no table can still be
    understood. The summary is computed for this request and not stored."""
    if client.summaries is None:
        raise ServiceUnavailableError("document summaries are not configured")
    response.headers["Cache-Control"] = "private, no-store"
    summary = await client.summaries.summarize_file(
        tenant_id=client.tenant_id,
        job_id=job_id,
        file_id=file_id,
        actor_id=client.user_id,
    )
    return DocumentSummaryModel.of(file_id, summary)


@router.post("/jobs/{job_id}/analyze", **CHANGE)
async def analyze_import_job(
    job_id: UUID,
    client: Client,
    body: AnalyzeImportBody | None = None,
) -> ImportJobModel:
    """Run format parsing, AV check, 3-tier mapping, normalization, and deduplication."""
    inline = body.run_inline if body is not None else True
    job = await client.coordinator.analyze(
        tenant_id=client.tenant_id,
        job_id=job_id,
        run_inline=inline,
    )
    return ImportJobModel.of(job)


@router.get("/jobs/{job_id}/rows", **SEE)
async def list_import_rows(
    job_id: UUID,
    client: Client,
    classification: Annotated[str, Query(max_length=32)] = "",
    apply_status: Annotated[str, Query(max_length=32)] = "",
    uncertain_only: bool = False,
    limit: Limit = 100,
    offset: Offset = 0,
) -> ImportRowsResponse:
    """Page through staged rows and per-row validation, uncertainty, and match diffs."""
    rows, total = await client.coordinator.list_rows(
        client.tenant_id,
        job_id,
        classification=classification,
        apply_status=apply_status,
        uncertain_only=uncertain_only,
        limit=limit,
        offset=offset,
    )
    return ImportRowsResponse(rows=[ImportRowModel.of(r) for r in rows], total=total)


@router.patch("/jobs/{job_id}/mapping", **CHANGE)
async def update_import_mapping(
    job_id: UUID,
    body: UpdateMappingBody,
    client: Client,
) -> ImportJobModel:
    """Update column mappings, custom-field approvals, or conflict policy, and reclassify rows."""
    job = await client.coordinator.get_job(client.tenant_id, job_id)
    adapter = client.targets.get(job.entity_type)
    existing_custom_keys = {
        f.key.removeprefix("custom.") for f in await adapter.get_custom_fields(client.tenant_id)
    }
    approving_new_custom = any(
        bool(d.approved)
        and not (d.remap_to or "").strip()
        and (d.new_field_key or d.field_key).removeprefix("custom.") not in existing_custom_keys
        for d in body.custom_field_decisions
    )
    if approving_new_custom and not await can_manage_custom_fields(client.session, client.user_id):
        raise PermissionDeniedError("administrator permission is required to create custom fields")

    policy = _conflict_policy(body.conflict_policy) if body.conflict_policy is not None else None
    updated = await client.coordinator.update_mapping(
        tenant_id=client.tenant_id,
        job_id=job_id,
        actor_id=client.user_id,
        column_targets=body.column_targets,
        custom_field_decisions=[
            d.model_dump(exclude_none=True) for d in body.custom_field_decisions
        ],
        conflict_policy=policy,
        allow_blank_overwrite=body.allow_blank_overwrite,
        expected_token=body.expected_token,
    )
    return ImportJobModel.of(updated)


@router.patch("/jobs/{job_id}/rows/{row_id}", **CHANGE)
async def update_import_row(
    job_id: UUID,
    row_id: UUID,
    body: UpdateRowBody,
    client: Client,
) -> ImportRowModel:
    """Edit individual row values or resolve a duplicate/conflict decision before commit."""
    row = await client.coordinator.update_row(
        tenant_id=client.tenant_id,
        job_id=job_id,
        row_id=row_id,
        actor_id=client.user_id,
        field_edits=body.field_edits,
        resolution_action=body.resolution_action,
        target_record_id=body.target_record_id,
    )
    return ImportRowModel.of(row)


@router.post("/jobs/{job_id}/confirm", **CHANGE)
async def confirm_import_job(
    job_id: UUID,
    client: Client,
    body: ConfirmImportBody | None = None,
) -> ImportJobModel:
    """Confirm staged preview and commit valid/resolved records idempotently."""
    job = await client.coordinator.get_job(client.tenant_id, job_id)
    adapter = client.targets.get(job.entity_type)
    existing_custom_keys = {
        f.key.removeprefix("custom.") for f in await adapter.get_custom_fields(client.tenant_id)
    }
    proposals = parse_proposals(job.mapping_config)
    creates_new_custom = any(
        p.approved
        and not p.remap_to
        and p.field_key.removeprefix("custom.") not in existing_custom_keys
        for p in proposals
    )
    if creates_new_custom and not await can_manage_custom_fields(client.session, client.user_id):
        raise PermissionDeniedError(
            "administrator approval is required to create new custom fields; "
            "uncheck custom field proposals or remap them first"
        )

    payload = body or ConfirmImportBody()
    confirmed = await client.coordinator.confirm(
        tenant_id=client.tenant_id,
        job_id=job_id,
        actor_id=client.user_id,
        idempotency_key=payload.idempotency_key,
        expected_token=payload.expected_token,
        run_inline=payload.run_inline,
    )
    return ImportJobModel.of(confirmed)


@router.post("/jobs/{job_id}/cancel", **CHANGE)
async def cancel_import_job(job_id: UUID, client: Client) -> ImportJobModel:
    """Cancel a staged or in-flight import job."""
    job = await client.coordinator.cancel(
        tenant_id=client.tenant_id,
        job_id=job_id,
        actor_id=client.user_id,
    )
    return ImportJobModel.of(job)


@router.post("/jobs/{job_id}/retry", **CHANGE)
async def retry_import_job(
    job_id: UUID,
    client: Client,
    body: AnalyzeImportBody | None = None,
) -> ImportJobModel:
    """Retry only failed rows of a partial or failed import job."""
    inline = body.run_inline if body is not None else True
    job = await client.coordinator.retry_failed(
        tenant_id=client.tenant_id,
        job_id=job_id,
        actor_id=client.user_id,
        run_inline=inline,
    )
    return ImportJobModel.of(job)


@router.get("/jobs/{job_id}/rejected.csv", **SEE)
async def download_rejected_rows_csv(job_id: UUID, client: Client) -> Response:
    """Download formula-safe CSV containing rejected/failed rows and explicit error reasons."""
    csv_bytes = await client.coordinator.export_rejected_csv(client.tenant_id, job_id)
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="import-{job_id}-rejected.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/jobs/{job_id}/rollback", **ROLLBACK)
async def rollback_import_job(
    job_id: UUID,
    client: Client,
    body: RollbackBody | None = None,
) -> RollbackResponse:
    """Safely roll back an applied import job without reverting subsequent edits."""
    dry_run = body.dry_run if body is not None else False
    summary = await client.coordinator.rollback(
        tenant_id=client.tenant_id,
        job_id=job_id,
        actor_id=client.user_id,
        dry_run=dry_run,
    )
    return RollbackResponse.of(summary)


@router.get("/jobs/{job_id}/changes", **SEE)
async def list_import_changes(job_id: UUID, client: Client) -> ImportChangesResponse:
    """List record-level change snapshots and rollback outcomes for an import job."""
    changes = await client.coordinator.list_changes(client.tenant_id, job_id)
    return ImportChangesResponse(changes=[ImportChangeModel.of(c) for c in changes])


@router.get("/profiles", **SEE)
async def list_mapping_profiles(
    client: Client,
    entity_type: Annotated[str, Query(max_length=60)] = "",
) -> MappingProfilesResponse:
    """List saved tenant mapping profiles reused for future imports."""
    profiles = await client.coordinator.list_profiles(client.tenant_id, entity_type=entity_type)
    return MappingProfilesResponse(profiles=[MappingProfileModel.of(p) for p in profiles])
