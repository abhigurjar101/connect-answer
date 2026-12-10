"""The staff loader, under `/admin/loader`: stage a client's file for an organization, map
its columns, check it, fix failed rows, load it after a confirm step, reconcile it.

Looking at batches and reports needs `loader.read`. Everything else needs `loader.manage`:
staging, mapping, seeing and fixing rows (they hold a client's records), checking, loading,
reconciling, clearing and saved mappings. Staging, loading and clearing ask for a reason;
every change, and every look at staged rows, is written to the staff audit log with the
batch id and never a value. Nothing here loads on its own: a file is only staged until
staff press Load.

Checking a whole batch, loading it and reconciling it make the same checks as before and
are audited when asked for, then run as a background job on the platform's job system: the
request queues the job and returns the batch, whose `job` says how far it is.
"""

from __future__ import annotations

import base64
import binascii
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel, Field

from connect.integrations.ports import SourceFile
from connect.modules.loader.api.dependencies import (
    OrganizationLoader,
    Runtime,
    Staff,
    get_organization_loader,
    run_jobs_soon,
    setup_for,
)
from connect.modules.loader.application.staging import ReconcileReport
from connect.modules.loader.application.staging_ports import SourceInfo
from connect.modules.loader.domain.format import KINDS
from connect.modules.loader.domain.staging import (
    DEFAULT_MAX_ROWS,
    Batch,
    BatchJob,
    RowIssue,
    SavedMapping,
    StagedRow,
)
from connect.platform.common.errors import ValidationError
from connect.platform.common.time import utcnow
from connect.platform.staff_ops import StaffOps

router = APIRouter(prefix="/admin/loader", tags=["loader"])

Organization = Annotated[OrganizationLoader, Depends(get_organization_loader)]
Reason = Annotated[str, Field(min_length=3, max_length=500)]
Kind = Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[a-z_]+$")]


async def _audit(
    staff: StaffOps, action: str, tenant_id: UUID | None, subject: str, reason: str
) -> None:
    await staff.audit.record_action(
        actor_id=staff.user_id,
        actor_email=staff.email,
        action=action,
        tenant_id=tenant_id,
        subject=subject[:200],
        reason=" ".join(reason.split())[:500],
        now=utcnow(),
    )


# ---- shapes ------------------------------------------------------------------------------


class LoaderColumn(BaseModel):
    name: str
    type: str
    required: bool
    refers_to: str
    """For a column naming another record: that record's kind."""
    sensitive: bool


class LoaderKind(BaseModel):
    kind: str
    owner: str
    file: str
    columns: list[LoaderColumn]


class LoaderKindsResponse(BaseModel):
    kinds: list[LoaderKind]
    """In the order they load: each names only kinds before it."""
    max_rows: int


class LoaderSource(BaseModel):
    key: str
    label: str
    bucket: str
    configured: bool

    @classmethod
    def of(cls, info: SourceInfo) -> LoaderSource:
        return cls(key=info.key, label=info.label, bucket=info.bucket, configured=info.configured)


class LoaderSourcesResponse(BaseModel):
    sources: list[LoaderSource]


class LoaderSourceFile(BaseModel):
    key: str
    size: int
    modified_at: datetime | None

    @classmethod
    def of(cls, found: SourceFile) -> LoaderSourceFile:
        return cls(key=found.key, size=found.size, modified_at=found.modified_at)


class LoaderSourceFilesResponse(BaseModel):
    files: list[LoaderSourceFile]


class LoaderSavedMapping(BaseModel):
    id: UUID
    kind: str
    name: str
    mapping: dict[str, str]
    created_by: str
    updated_at: datetime

    @classmethod
    def of(cls, found: SavedMapping) -> LoaderSavedMapping:
        return cls(
            id=found.id,
            kind=found.kind,
            name=found.name,
            mapping=dict(found.mapping),
            created_by=found.created_by,
            updated_at=found.updated_at,
        )


class LoaderSavedMappingsResponse(BaseModel):
    mappings: list[LoaderSavedMapping]


class LoaderIssue(BaseModel):
    field: str
    """The kind's column, or empty for the whole row or file."""
    reason: str

    @classmethod
    def of(cls, issue: RowIssue) -> LoaderIssue:
        return cls(field=issue.field, reason=issue.reason)


class LoaderBatchJob(BaseModel):
    """A check, load or reconcile running in the background."""

    action: Literal["validate", "load", "reconcile"]
    state: Literal["queued", "running", "done", "failed"]
    queued_by: str
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    phase: str
    """checking, loading or reconciling."""
    done: int
    total: int
    message: str

    @classmethod
    def of(cls, job: BatchJob | None) -> LoaderBatchJob | None:
        if job is None or job.state == "idle":
            return None
        return cls(
            action=job.action,
            state=job.state,
            queued_by=job.queued_by,
            queued_at=job.queued_at,
            started_at=job.started_at,
            finished_at=job.finished_at,
            phase=job.phase,
            done=job.done,
            total=job.total,
            message=job.message,
        )


class LoaderBatch(BaseModel):
    id: UUID
    tenant_id: UUID
    kind: str
    file_name: str
    source: Literal["upload", "s3"]
    source_bucket: str
    source_key: str
    header: list[str]
    mapping: dict[str, str]
    suggested: dict[str, str]
    """What the headers suggest, to put back a mapping staff changed."""
    dropped: list[str]
    row_count: int
    error_rows: int
    good_rows: int
    status: Literal["staged", "validated", "loaded", "reconciled", "cleared"]
    file_problems: list[LoaderIssue]
    estimate: dict[str, int]
    loaded_counts: dict[str, int]
    reconciled_counts: dict[str, int]
    validated_run_id: UUID | None
    load_run_id: UUID | None
    reconcile_run_id: UUID | None
    created_by: str
    created_at: datetime
    updated_at: datetime
    keep_until: datetime
    cleared_at: datetime | None
    cleared_reason: str
    job: LoaderBatchJob | None
    """The last background job asked for; while it is queued or running the batch cannot
    be changed."""

    @classmethod
    def of(cls, batch: Batch, suggested: dict[str, str]) -> LoaderBatch:
        return cls(
            id=batch.id,
            tenant_id=batch.tenant_id,
            kind=batch.kind,
            file_name=batch.file_name,
            source=batch.source,
            source_bucket=batch.source_bucket,
            source_key=batch.source_key,
            header=list(batch.header),
            mapping=dict(batch.mapping),
            suggested=suggested,
            dropped=list(batch.dropped),
            row_count=batch.row_count,
            error_rows=batch.error_rows,
            good_rows=batch.row_count - batch.error_rows,
            status=batch.status,
            file_problems=[LoaderIssue.of(i) for i in batch.file_problems],
            estimate=dict(batch.estimate),
            loaded_counts=dict(batch.loaded_counts),
            reconciled_counts=dict(batch.reconciled_counts),
            validated_run_id=batch.validated_run_id,
            load_run_id=batch.load_run_id,
            reconcile_run_id=batch.reconcile_run_id,
            created_by=batch.created_by,
            created_at=batch.created_at,
            updated_at=batch.updated_at,
            keep_until=batch.keep_until,
            cleared_at=batch.cleared_at,
            cleared_reason=batch.cleared_reason,
            job=LoaderBatchJob.of(batch.job),
        )


class LoaderBatchesResponse(BaseModel):
    batches: list[LoaderBatch]


class LoaderRow(BaseModel):
    line: int
    cells: dict[str, str]
    """By the file's column name."""
    problems: list[LoaderIssue]
    edited: bool

    @classmethod
    def of(cls, header: tuple[str, ...], row: StagedRow) -> LoaderRow:
        return cls(
            line=row.line,
            cells={
                name: row.cells[i] if i < len(row.cells) else "" for i, name in enumerate(header)
            },
            problems=[LoaderIssue.of(i) for i in row.problems],
            edited=row.edited,
        )


class LoaderRowsResponse(BaseModel):
    rows: list[LoaderRow]
    total: int


class LoaderReportProblem(BaseModel):
    line: int
    """0 for the file as a whole."""
    field: str
    reason: str


class LoaderReport(BaseModel):
    expected: int
    refused: int
    good: int
    found: int
    changed_since: int
    never_loaded: int
    gone: int
    balanced: bool
    problems: list[LoaderReportProblem]

    @classmethod
    def of(cls, report: ReconcileReport) -> LoaderReport:
        return cls(
            expected=report.expected,
            refused=report.refused,
            good=report.good,
            found=report.found,
            changed_since=report.changed_since,
            never_loaded=report.never_loaded,
            gone=report.gone,
            balanced=report.balanced,
            problems=[
                LoaderReportProblem(line=line, field=field, reason=reason)
                for line, field, reason in report.problems
            ],
        )


class LoaderStageBody(BaseModel):
    kind: Kind
    file_name: str = Field(min_length=1, max_length=200)
    data: str = Field(min_length=1, max_length=36 * 1024 * 1024)
    """The file, base64. At most 25 MB of file."""
    mapping_id: UUID | None = None
    reason: Reason


class LoaderStageFromSourceBody(BaseModel):
    kind: Kind
    source: str = Field(min_length=1, max_length=63)
    key: str = Field(min_length=1, max_length=500)
    mapping_id: UUID | None = None
    reason: Reason


class LoaderMappingBody(BaseModel):
    mapping: dict[str, str]


class LoaderSaveMappingBody(BaseModel):
    kind: Kind
    name: str = Field(min_length=2, max_length=80)
    mapping: dict[str, str]


class LoaderRowBody(BaseModel):
    cells: dict[str, str]


class LoaderValidateBody(BaseModel):
    lines: list[int] | None = Field(default=None, max_length=DEFAULT_MAX_ROWS)
    """Only these rows (after fixing them), checked at once; none queues a check of the
    whole batch."""


class LoaderLoadBody(BaseModel):
    expected_rows: int = Field(ge=0)
    """The good rows staff confirmed; the load is refused when the batch no longer has
    this many."""
    reason: Reason


class LoaderClearBody(BaseModel):
    reason: Reason


def _batch(org: OrganizationLoader, batch: Batch) -> LoaderBatch:
    return LoaderBatch.of(batch, org.staging.suggested(batch))


# ---- setup -------------------------------------------------------------------------------


@router.get("/kinds")
async def loader_kinds(staff: Staff, runtime: Runtime) -> LoaderKindsResponse:
    staff.require("loader.read")
    return LoaderKindsResponse(
        kinds=[
            LoaderKind(
                kind=spec.kind,
                owner=spec.owner,
                file=spec.file,
                columns=[
                    LoaderColumn(
                        name=c.name,
                        type=c.type,
                        required=c.required,
                        refers_to=c.ref,
                        sensitive=c.sensitive,
                    )
                    for c in spec.columns
                ],
            )
            for spec in KINDS
        ],
        max_rows=runtime.max_rows,
    )


@router.get("/sources")
async def loader_sources(staff: Staff, runtime: Runtime) -> LoaderSourcesResponse:
    staff.require("loader.read")
    return LoaderSourcesResponse(
        sources=[LoaderSource.of(s) for s in setup_for(staff, runtime).sources()]
    )


@router.get("/sources/{source}/files")
async def loader_source_files(
    staff: Staff,
    runtime: Runtime,
    source: Annotated[str, Path(min_length=1, max_length=63)],
    prefix: Annotated[str, Query(max_length=300)] = "",
) -> LoaderSourceFilesResponse:
    """The files in a bucket under a folder, at most 500."""
    staff.require("loader.manage")
    found = setup_for(staff, runtime).source_files(source, prefix)
    return LoaderSourceFilesResponse(files=[LoaderSourceFile.of(f) for f in found])


@router.get("/mappings")
async def loader_saved_mappings(
    staff: Staff, runtime: Runtime, kind: Annotated[str | None, Query(max_length=40)] = None
) -> LoaderSavedMappingsResponse:
    staff.require("loader.read")
    found = await setup_for(staff, runtime).saved_mappings(kind)
    return LoaderSavedMappingsResponse(mappings=[LoaderSavedMapping.of(m) for m in found])


@router.post("/mappings")
async def loader_save_mapping(
    body: LoaderSaveMappingBody, staff: Staff, runtime: Runtime
) -> LoaderSavedMapping:
    """Save a mapping for reuse; one of the same kind and name is replaced."""
    staff.require("loader.manage")
    saved = await setup_for(staff, runtime).save_mapping(
        kind=body.kind, name=body.name, mapping=body.mapping, by=staff.email
    )
    await _audit(staff, "loader.mapping_saved", None, f"{saved.kind}: {saved.name}", "saved")
    return LoaderSavedMapping.of(saved)


@router.delete("/mappings/{mapping_id}", status_code=204)
async def loader_delete_mapping(mapping_id: UUID, staff: Staff, runtime: Runtime) -> None:
    staff.require("loader.manage")
    await setup_for(staff, runtime).delete_mapping(mapping_id)
    await _audit(staff, "loader.mapping_deleted", None, str(mapping_id), "deleted")


# ---- one organization's batches ----------------------------------------------------------


@router.get("/organizations/{tenant_id}/batches")
async def loader_batches(
    org: Organization,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LoaderBatchesResponse:
    batches = await org.staging.batches(org.tenant_id, limit=limit, offset=offset)
    return LoaderBatchesResponse(batches=[_batch(org, b) for b in batches])


@router.post("/organizations/{tenant_id}/batches")
async def loader_stage_upload(body: LoaderStageBody, org: Organization) -> LoaderBatch:
    """Keep an uploaded CSV or Excel file as a staged batch. Nothing is loaded."""
    org.staff.require("loader.manage")
    try:
        data = base64.b64decode(body.data, validate=True)
    except binascii.Error, ValueError:
        raise ValidationError("the file did not arrive whole. Try again") from None
    batch = await org.staging.stage(
        org.tenant_id,
        kind=body.kind,
        file_name=body.file_name,
        data=data,
        by=org.staff.email,
        mapping_id=body.mapping_id,
    )
    await _audit(org.staff, "loader.staged", org.tenant_id, f"batch {batch.id}", body.reason)
    return _batch(org, batch)


@router.post("/organizations/{tenant_id}/batches/from-source")
async def loader_stage_from_source(
    body: LoaderStageFromSourceBody, org: Organization
) -> LoaderBatch:
    """Fetch one file from a configured bucket and keep it as a staged batch."""
    org.staff.require("loader.manage")
    batch = await org.staging.stage_from_source(
        org.tenant_id,
        kind=body.kind,
        source_key=body.source,
        file_key=body.key,
        by=org.staff.email,
        mapping_id=body.mapping_id,
    )
    await _audit(org.staff, "loader.staged", org.tenant_id, f"batch {batch.id}", body.reason)
    return _batch(org, batch)


@router.get("/organizations/{tenant_id}/batches/{batch_id}")
async def loader_batch(batch_id: UUID, org: Organization) -> LoaderBatch:
    return _batch(org, await org.staging.batch(org.tenant_id, batch_id))


@router.put("/organizations/{tenant_id}/batches/{batch_id}/mapping")
async def loader_set_mapping(
    batch_id: UUID, body: LoaderMappingBody, org: Organization
) -> LoaderBatch:
    """Change which column each header fills. The batch must be checked again."""
    org.staff.require("loader.manage")
    batch = await org.staging.set_mapping(org.tenant_id, batch_id, body.mapping)
    await _audit(org.staff, "loader.mapping_changed", org.tenant_id, f"batch {batch.id}", "mapped")
    return _batch(org, batch)


@router.get("/organizations/{tenant_id}/batches/{batch_id}/rows")
async def loader_rows(
    batch_id: UUID,
    org: Organization,
    only_problems: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LoaderRowsResponse:
    """Staged rows with their values, to fix them. Each look is in the audit log."""
    org.staff.require("loader.manage")
    batch = await org.staging.batch(org.tenant_id, batch_id)
    rows, total = await org.staging.rows(
        org.tenant_id, batch_id, only_problems=only_problems, limit=limit, offset=offset
    )
    await _audit(
        org.staff,
        "loader.rows_viewed",
        org.tenant_id,
        f"batch {batch.id}",
        f"looked at {len(rows)} staged rows",
    )
    return LoaderRowsResponse(rows=[LoaderRow.of(batch.header, r) for r in rows], total=total)


@router.put("/organizations/{tenant_id}/batches/{batch_id}/rows/{line}")
async def loader_edit_row(
    batch_id: UUID,
    line: Annotated[int, Path(ge=2)],
    body: LoaderRowBody,
    org: Organization,
) -> LoaderRow:
    """Fix a row's values. Check the row again afterwards; the batch is staged again."""
    org.staff.require("loader.manage")
    batch = await org.staging.batch(org.tenant_id, batch_id)
    row = await org.staging.edit_row(org.tenant_id, batch_id, line, body.cells)
    await _audit(
        org.staff,
        "loader.row_edited",
        org.tenant_id,
        f"batch {batch.id} line {line}",
        f"changed {len(body.cells)} values",
    )
    return LoaderRow.of(batch.header, row)


@router.post("/organizations/{tenant_id}/batches/{batch_id}/validate")
async def loader_validate(
    batch_id: UUID, body: LoaderValidateBody, org: Organization
) -> LoaderBatch:
    """Check only the rows named, at once, or queue a check of the whole batch. Writes
    nothing to the records."""
    org.staff.require("loader.manage")
    if body.lines is None:
        batch = await org.staging.queue(org.tenant_id, batch_id, "validate", by=org.staff.email)
        await run_jobs_soon(org.staff, org.tenant_id, batch)
    else:
        batch = await org.staging.validate(
            org.tenant_id, batch_id, by=org.staff.email, lines=body.lines
        )
    await _audit(
        org.staff,
        "loader.validated",
        org.tenant_id,
        f"batch {batch.id}",
        "checked the whole batch" if body.lines is None else f"checked {len(body.lines)} rows",
    )
    return _batch(org, batch)


@router.post("/organizations/{tenant_id}/batches/{batch_id}/load")
async def loader_load(batch_id: UUID, body: LoaderLoadBody, org: Organization) -> LoaderBatch:
    """Queue the load of the good rows. Only a checked batch whose good rows are still the
    number staff confirmed is loaded; the job checks that again when it runs."""
    org.staff.require("loader.manage")
    batch = await org.staging.queue(
        org.tenant_id, batch_id, "load", by=org.staff.email, expected_rows=body.expected_rows
    )
    await _audit(org.staff, "loader.loaded", org.tenant_id, f"batch {batch.id}", body.reason)
    await run_jobs_soon(org.staff, org.tenant_id, batch)
    return _batch(org, batch)


@router.post("/organizations/{tenant_id}/batches/{batch_id}/reconcile")
async def loader_reconcile(batch_id: UUID, org: Organization) -> LoaderBatch:
    """Queue counting the rows against the records the loader made and finds still there;
    the report is ready when the job is done."""
    org.staff.require("loader.manage")
    batch = await org.staging.queue(org.tenant_id, batch_id, "reconcile", by=org.staff.email)
    await _audit(org.staff, "loader.reconciled", org.tenant_id, f"batch {batch.id}", "reconciled")
    await run_jobs_soon(org.staff, org.tenant_id, batch)
    return _batch(org, batch)


@router.get("/organizations/{tenant_id}/batches/{batch_id}/report")
async def loader_report(batch_id: UUID, org: Organization) -> LoaderReport:
    return LoaderReport.of(await org.staging.report(org.tenant_id, batch_id))


@router.post("/organizations/{tenant_id}/batches/{batch_id}/clear")
async def loader_clear(batch_id: UUID, body: LoaderClearBody, org: Organization) -> LoaderBatch:
    """Delete the batch's staged rows. Records already loaded stay."""
    org.staff.require("loader.manage")
    batch = await org.staging.clear(org.tenant_id, batch_id, reason=body.reason)
    await _audit(org.staff, "loader.cleared", org.tenant_id, f"batch {batch.id}", body.reason)
    return _batch(org, batch)
