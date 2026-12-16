"""Pure domain models for the Universal Intelligent File Import Engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

JobStatus = Literal[
    "uploading",
    "scanning",
    "analyzing",
    "ready_for_review",
    "queued",
    "processing",
    "completed",
    "partial_success",
    "failed",
    "cancelled",
    "rolled_back",
]
AvScanStatus = Literal["pending", "clean", "infected", "skipped"]
ConflictPolicy = Literal["skip", "enrich_missing", "update_existing", "manual_review"]
RowClassification = Literal[
    "pending",
    "new",
    "duplicate",
    "enrich",
    "update",
    "potential_conflict",
    "stopped",
    "invalid",
    "skipped",
]
ApplyStatus = Literal["pending", "applied", "failed", "skipped", "rolled_back"]
ChangeOperation = Literal["insert", "update", "enrich"]
RollbackStatus = Literal["", "reverted", "skipped_conflict", "partial_conflict"]
FieldDataType = Literal[
    "text",
    "number",
    "currency",
    "date",
    "boolean",
    "email",
    "phone",
    "url",
    "enum",
]
MappingMethod = Literal["exact", "alias", "profile", "ai", "custom", "manual", "ignored"]

CONFLICT_POLICIES: frozenset[str] = frozenset(
    {"skip", "enrich_missing", "update_existing", "manual_review"}
)
FIELD_DATA_TYPES: frozenset[str] = frozenset(
    {"text", "number", "currency", "date", "boolean", "email", "phone", "url", "enum"}
)


@dataclass(frozen=True, slots=True)
class FieldDefinition:
    """Standard or custom field exposed by a target entity adapter."""

    key: str
    label: str
    data_type: FieldDataType = "text"
    required: bool = False
    is_custom: bool = False
    is_protected: bool = False
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CustomFieldProposal:
    """Tenant custom field discovered from unmapped meaningful source columns."""

    field_key: str
    display_label: str
    data_type: FieldDataType
    source_header: str
    sample_values: tuple[str, ...] = ()
    approved: bool = True
    remap_to: str = ""


@dataclass(frozen=True, slots=True)
class ColumnMappingEntry:
    """Resolved or suggested mapping for a single source column."""

    column_index: int
    source_header: str
    target_field: str
    confidence: float
    method: MappingMethod
    reason: str = ""
    proposed_custom_field: CustomFieldProposal | None = None


@dataclass(frozen=True, slots=True)
class SheetInfo:
    """Metadata describing a worksheet or sub-table inside an uploaded file."""

    name: str
    row_count: int
    column_count: int
    headers: tuple[str, ...] = ()
    selected: bool = True


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """Validation error attached to a single field or row."""

    field: str
    code: str
    message: str


@dataclass(frozen=True, slots=True)
class ExtractionUncertainty:
    """Low-confidence OCR or AI-extracted value flagged for human verification."""

    field: str
    confidence: float
    quote: str = ""
    page: int = 1
    reason: str = ""


@dataclass(frozen=True, slots=True)
class RowResolution:
    """User's explicit override or conflict decision on one staged row."""

    action: Literal["", "create_new", "merge", "skip"] = ""
    target_record_id: str = ""
    field_overrides: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ImportFileRecord:
    """Uploaded file tracked under an import job."""

    id: UUID
    tenant_id: UUID
    job_id: UUID
    original_filename: str
    mime_type: str
    file_sha256: str
    size_bytes: int
    object_key: str
    av_scan_status: AvScanStatus
    detected_encoding: str
    sheet_metadata: tuple[SheetInfo, ...]
    created_at: datetime


@dataclass(frozen=True, slots=True)
class MappingProfile:
    """Confirmed reusable mapping profile for a tenant + entity + header structure."""

    id: UUID
    tenant_id: UUID
    entity_type: str
    name: str
    header_signature: str
    headers: tuple[str, ...]
    mapping: dict[str, Any]
    approved_by: UUID | None
    usage_count: int
    last_used_at: datetime
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ImportRow:
    """Staged record extracted from an uploaded file prior to target commit."""

    id: UUID
    tenant_id: UUID
    job_id: UUID
    file_id: UUID
    sheet_name: str
    row_index: int
    row_content_hash: str
    raw_payload: dict[str, str]
    normalized_payload: dict[str, str]
    identity_keys: dict[str, str]
    classification: RowClassification
    matched_record_id: str = ""
    match_method: str = ""
    match_confidence: float | None = None
    validation_errors: tuple[ValidationIssue, ...] = ()
    extraction_uncertainties: tuple[ExtractionUncertainty, ...] = ()
    user_resolution: RowResolution = field(default_factory=RowResolution)
    apply_status: ApplyStatus = "pending"
    apply_error: str = ""


@dataclass(frozen=True, slots=True)
class RecordChange:
    """Record-level before/after snapshot recorded for audit and safe rollback."""

    id: UUID
    tenant_id: UUID
    job_id: UUID
    import_row_id: UUID
    entity_type: str
    record_id: str
    operation: ChangeOperation
    before_snapshot: dict[str, Any]
    after_snapshot: dict[str, Any]
    changed_fields: tuple[str, ...]
    rolled_back_at: datetime | None = None
    rollback_status: RollbackStatus = ""
    rollback_note: str = ""
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ImportJob:
    """Top-level import job state, configuration, and summary counts."""

    id: UUID
    tenant_id: UUID
    entity_type: str
    target_scope_id: str
    origin: str
    source_name: str
    status: JobStatus
    idempotency_key: str
    conflict_policy: ConflictPolicy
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
    started_at: datetime | None = None
    completed_at: datetime | None = None
    retention_expires_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class AuditEvent:
    """Audit trail entry attached to an import job."""

    id: UUID
    tenant_id: UUID
    job_id: UUID
    actor_id: UUID | None
    action: str
    details: dict[str, Any]
    created_at: datetime
