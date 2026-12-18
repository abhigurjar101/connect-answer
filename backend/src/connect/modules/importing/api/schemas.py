"""Pydantic v2 HTTP request/response schemas for `/tenants/{tenant_id}/imports`."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from connect.modules.importing.application.rollback import RollbackSummary
from connect.modules.importing.domain.models import (
    FieldDefinition,
    ImportFileRecord,
    ImportJob,
    ImportRow,
    MappingProfile,
    RecordChange,
)
from connect.modules.importing.domain.summary import DocumentSummary


class CreateImportJobBody(BaseModel):
    entity_type: str = Field(default="outreach.lead", min_length=2, max_length=60)
    target_scope_id: str = Field(default="", max_length=120)
    origin: str = Field(default="wizard", min_length=1, max_length=40)
    source_name: str = Field(default="", max_length=120)
    conflict_policy: str = Field(default="enrich_missing", max_length=32)
    allow_blank_overwrite: bool = False
    options: dict[str, Any] = Field(default_factory=dict)


class AttachFileBase64Body(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=1)
    mime_type: str = Field(default="", max_length=120)


class AnalyzeImportBody(BaseModel):
    run_inline: bool = True


class CustomFieldDecisionBody(BaseModel):
    field_key: str = Field(min_length=1, max_length=64)
    display_label: str | None = Field(default=None, max_length=80)
    data_type: str | None = Field(default=None, max_length=32)
    approved: bool | None = None
    remap_to: str | None = Field(default=None, max_length=64)
    new_field_key: str | None = Field(default=None, max_length=64)


class UpdateMappingBody(BaseModel):
    column_targets: dict[str, str] = Field(default_factory=dict)
    custom_field_decisions: list[CustomFieldDecisionBody] = Field(
        default_factory=list, max_length=200
    )
    conflict_policy: str | None = Field(default=None, max_length=32)
    allow_blank_overwrite: bool | None = None
    expected_token: UUID | None = None


class UpdateRowBody(BaseModel):
    field_edits: dict[str, str] | None = None
    resolution_action: str | None = Field(default=None, max_length=24)
    target_record_id: str | None = Field(default=None, max_length=120)


class ConfirmImportBody(BaseModel):
    idempotency_key: str = Field(default="", max_length=128)
    expected_token: UUID | None = None
    run_inline: bool = True


class RollbackBody(BaseModel):
    dry_run: bool = False


class FieldDefinitionModel(BaseModel):
    key: str
    label: str
    data_type: str
    required: bool
    is_custom: bool
    is_protected: bool
    aliases: list[str]

    @classmethod
    def of(cls, f: FieldDefinition) -> FieldDefinitionModel:
        return cls(
            key=f.key,
            label=f.label,
            data_type=f.data_type,
            required=f.required,
            is_custom=f.is_custom,
            is_protected=f.is_protected,
            aliases=list(f.aliases),
        )


class TargetFieldsResponse(BaseModel):
    entity_type: str
    standard_fields: list[FieldDefinitionModel]
    custom_fields: list[FieldDefinitionModel]


class SheetInfoModel(BaseModel):
    name: str
    row_count: int
    column_count: int
    headers: list[str]
    selected: bool


class ImportFileModel(BaseModel):
    id: UUID
    original_filename: str
    mime_type: str
    file_sha256: str
    size_bytes: int
    av_scan_status: str
    detected_encoding: str
    sheet_metadata: list[SheetInfoModel]
    created_at: datetime

    @classmethod
    def of(cls, f: ImportFileRecord) -> ImportFileModel:
        return cls(
            id=f.id,
            original_filename=f.original_filename,
            mime_type=f.mime_type,
            file_sha256=f.file_sha256,
            size_bytes=f.size_bytes,
            av_scan_status=f.av_scan_status,
            detected_encoding=f.detected_encoding,
            sheet_metadata=[
                SheetInfoModel(
                    name=s.name,
                    row_count=s.row_count,
                    column_count=s.column_count,
                    headers=list(s.headers),
                    selected=s.selected,
                )
                for s in f.sheet_metadata
            ],
            created_at=f.created_at,
        )


class ValidationIssueModel(BaseModel):
    field: str
    code: str
    message: str


class ExtractionUncertaintyModel(BaseModel):
    field: str
    confidence: float
    quote: str
    page: int
    reason: str


class RowResolutionModel(BaseModel):
    action: str
    target_record_id: str
    field_overrides: dict[str, str]


class ImportRowModel(BaseModel):
    id: UUID
    file_id: UUID
    sheet_name: str
    row_index: int
    raw_payload: dict[str, str]
    normalized_payload: dict[str, str]
    identity_keys: dict[str, str]
    classification: str
    matched_record_id: str
    match_method: str
    match_confidence: float | None
    validation_errors: list[ValidationIssueModel]
    extraction_uncertainties: list[ExtractionUncertaintyModel]
    user_resolution: RowResolutionModel
    apply_status: str
    apply_error: str

    @classmethod
    def of(cls, r: ImportRow) -> ImportRowModel:
        return cls(
            id=r.id,
            file_id=r.file_id,
            sheet_name=r.sheet_name,
            row_index=r.row_index,
            raw_payload=dict(r.raw_payload),
            normalized_payload=dict(r.normalized_payload),
            identity_keys=dict(r.identity_keys),
            classification=r.classification,
            matched_record_id=r.matched_record_id,
            match_method=r.match_method,
            match_confidence=r.match_confidence,
            validation_errors=[
                ValidationIssueModel(field=e.field, code=e.code, message=e.message)
                for e in r.validation_errors
            ],
            extraction_uncertainties=[
                ExtractionUncertaintyModel(
                    field=u.field,
                    confidence=u.confidence,
                    quote=u.quote,
                    page=u.page,
                    reason=u.reason,
                )
                for u in r.extraction_uncertainties
            ],
            user_resolution=RowResolutionModel(
                action=r.user_resolution.action,
                target_record_id=r.user_resolution.target_record_id,
                field_overrides=dict(r.user_resolution.field_overrides),
            ),
            apply_status=r.apply_status,
            apply_error=r.apply_error,
        )


class ImportRowsResponse(BaseModel):
    rows: list[ImportRowModel]
    total: int


class ImportJobModel(BaseModel):
    id: UUID
    entity_type: str
    target_scope_id: str
    origin: str
    source_name: str
    status: str
    conflict_policy: str
    allow_blank_overwrite: bool
    options: dict[str, Any]
    mapping_config: dict[str, Any]
    summary_counts: dict[str, int]
    mapping_profile_id: UUID | None
    cancel_requested: bool
    error_message: str
    concurrency_token: UUID
    created_by: UUID | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    retention_expires_at: datetime | None

    @classmethod
    def of(cls, j: ImportJob) -> ImportJobModel:
        return cls(
            id=j.id,
            entity_type=j.entity_type,
            target_scope_id=j.target_scope_id,
            origin=j.origin,
            source_name=j.source_name,
            status=j.status,
            conflict_policy=j.conflict_policy,
            allow_blank_overwrite=j.allow_blank_overwrite,
            options=dict(j.options),
            mapping_config=dict(j.mapping_config),
            summary_counts=dict(j.summary_counts),
            mapping_profile_id=j.mapping_profile_id,
            cancel_requested=j.cancel_requested,
            error_message=j.error_message,
            concurrency_token=j.concurrency_token,
            created_by=j.created_by,
            created_at=j.created_at,
            started_at=j.started_at,
            completed_at=j.completed_at,
            retention_expires_at=j.retention_expires_at,
        )


class ImportJobsResponse(BaseModel):
    jobs: list[ImportJobModel]


class ImportFilesResponse(BaseModel):
    files: list[ImportFileModel]


class ImportChangeModel(BaseModel):
    id: UUID
    import_row_id: UUID
    entity_type: str
    record_id: str
    operation: str
    before_snapshot: dict[str, Any]
    after_snapshot: dict[str, Any]
    changed_fields: list[str]
    rolled_back_at: datetime | None
    rollback_status: str
    rollback_note: str
    created_at: datetime | None

    @classmethod
    def of(cls, c: RecordChange) -> ImportChangeModel:
        return cls(
            id=c.id,
            import_row_id=c.import_row_id,
            entity_type=c.entity_type,
            record_id=c.record_id,
            operation=c.operation,
            before_snapshot=dict(c.before_snapshot),
            after_snapshot=dict(c.after_snapshot),
            changed_fields=list(c.changed_fields),
            rolled_back_at=c.rolled_back_at,
            rollback_status=c.rollback_status,
            rollback_note=c.rollback_note,
            created_at=c.created_at,
        )


class ImportChangesResponse(BaseModel):
    changes: list[ImportChangeModel]


class RevertOutcomeModel(BaseModel):
    change_id: UUID
    status: str
    note: str


class RollbackResponse(BaseModel):
    job_id: UUID
    dry_run: bool
    reverted: int
    skipped_conflict: int
    partial_conflict: int
    outcomes: list[RevertOutcomeModel]

    @classmethod
    def of(cls, s: RollbackSummary) -> RollbackResponse:
        return cls(
            job_id=s.job_id,
            dry_run=s.dry_run,
            reverted=s.reverted,
            skipped_conflict=s.skipped_conflict,
            partial_conflict=s.partial_conflict,
            outcomes=[
                RevertOutcomeModel(change_id=o.change_id, status=o.status, note=o.note)
                for o in s.outcomes
            ],
        )


class MappingProfileModel(BaseModel):
    id: UUID
    entity_type: str
    name: str
    header_signature: str
    headers: list[str]
    mapping: dict[str, Any]
    usage_count: int
    last_used_at: datetime

    @classmethod
    def of(cls, p: MappingProfile) -> MappingProfileModel:
        return cls(
            id=p.id,
            entity_type=p.entity_type,
            name=p.name,
            header_signature=p.header_signature,
            headers=list(p.headers),
            mapping=dict(p.mapping),
            usage_count=p.usage_count,
            last_used_at=p.last_used_at,
        )


class MappingProfilesResponse(BaseModel):
    profiles: list[MappingProfileModel]


class TargetEntityTypesResponse(BaseModel):
    entity_types: list[str]


class SummarySectionModel(BaseModel):
    heading: str
    summary: str


class DocumentSummaryModel(BaseModel):
    """What one uploaded file says. `source` is `ai` or `extractive` (a plain extract used when
    no AI answer was available)."""

    file_id: UUID
    filename: str
    document_type: str
    title: str
    overview: str
    key_points: list[str]
    sections: list[SummarySectionModel]
    entities: dict[str, list[str]]
    action_items: list[str]
    warnings: list[str]
    source: str
    text_source: str
    model: str
    characters_read: int
    truncated: bool

    @classmethod
    def of(cls, file_id: UUID, s: DocumentSummary) -> DocumentSummaryModel:
        return cls(
            file_id=file_id,
            filename=s.filename,
            document_type=s.document_type,
            title=s.title,
            overview=s.overview,
            key_points=list(s.key_points),
            sections=[
                SummarySectionModel(heading=x.heading, summary=x.summary) for x in s.sections
            ],
            entities={key: list(values) for key, values in s.entities.items()},
            action_items=list(s.action_items),
            warnings=list(s.warnings),
            source=s.source,
            text_source=s.text_source,
            model=s.model,
            characters_read=s.characters_read,
            truncated=s.truncated,
        )
