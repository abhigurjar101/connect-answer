"""Application ports and target-entity adapter registry for reusable imports (FR 25)."""

from __future__ import annotations

from collections.abc import Sequence, Set
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

from connect.integrations.ports import MalwareScanner
from connect.modules.importing.domain.analyzer import ColumnProfile, ParsedTable
from connect.modules.importing.domain.diff import MatchCandidate, TargetRecord
from connect.modules.importing.domain.models import (
    AuditEvent,
    ColumnMappingEntry,
    CustomFieldProposal,
    ExtractionUncertainty,
    FieldDefinition,
    ImportFileRecord,
    ImportJob,
    ImportRow,
    MappingProfile,
    RecordChange,
)
from connect.modules.importing.domain.summary import DocumentSummary
from connect.modules.importing.domain.target import (
    CustomFieldSpec,
    EntityMatchQuery,
    ResolvedRowOp,
    RevertOutcome,
    RowApplyOutcome,
)
from connect.platform.common.errors import ValidationError


@dataclass(frozen=True, slots=True)
class ExtractedDocumentResult:
    """Structured table extracted via OCR/AI from PDF or image files (FR 15)."""

    table: ParsedTable
    uncertainties_by_row: dict[int, tuple[ExtractionUncertainty, ...]] = field(default_factory=dict)
    raw_text: str = ""


class TargetEntityPort(Protocol):
    """Plugin interface implemented by each domain module (e.g., Sam Leads, Contacts, CRM)."""

    @property
    def entity_type(self) -> str: ...

    async def get_standard_fields(self, tenant_id: UUID) -> list[FieldDefinition]: ...

    async def get_custom_fields(self, tenant_id: UUID) -> list[FieldDefinition]: ...

    async def provision_custom_fields(
        self, tenant_id: UUID, specs: Sequence[CustomFieldSpec]
    ) -> list[FieldDefinition]: ...

    def get_protected_field_keys(self) -> frozenset[str]: ...

    async def find_candidate_matches(
        self,
        tenant_id: UUID,
        scope_id: str,
        query: EntityMatchQuery,
    ) -> list[TargetRecord]: ...

    async def apply_batch(
        self,
        tenant_id: UUID,
        scope_id: str,
        ops: Sequence[ResolvedRowOp],
        *,
        options: dict[str, Any],
    ) -> list[RowApplyOutcome]: ...

    async def revert_changes(
        self,
        tenant_id: UUID,
        changes: Sequence[RecordChange],
        *,
        dry_run: bool = False,
    ) -> list[RevertOutcome]: ...


class TargetRegistry:
    """In-process registry mapping `entity_type` keys to target adapters."""

    def __init__(self, adapters: Sequence[TargetEntityPort] = ()) -> None:
        self._adapters: dict[str, TargetEntityPort] = {
            adapter.entity_type: adapter for adapter in adapters
        }

    def register(self, adapter: TargetEntityPort) -> None:
        self._adapters[adapter.entity_type] = adapter

    def get(self, entity_type: str) -> TargetEntityPort:
        found = self._adapters.get(entity_type)
        if found is None:
            raise ValidationError(f"unsupported import target entity: {entity_type}")
        return found

    def list_types(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))

    def entity_types(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))


class ImportObjectStore(Protocol):
    """Async object storage abstraction for uploaded files."""

    async def put(self, *, key: str, data: bytes, content_type: str) -> str: ...

    async def get(self, *, key: str) -> bytes: ...

    async def delete(self, *, key: str) -> None: ...


class FileParserPort(Protocol):
    """Parses structured, tabular, or archive uploads into tables."""

    async def parse(
        self,
        *,
        filename: str,
        data: bytes,
        mime_type: str = "",
        max_rows: int = 100_000,
    ) -> list[tuple[str, bytes, list[ParsedTable]]]:
        """Returns `(filename, raw_bytes_for_child_or_self, tables)` entries.
        Archives (.zip) return one entry per valid extracted inner file."""
        ...


class DocumentExtractorPort(Protocol):
    """OCR + AI extraction for scanned PDFs, images, and unstructured documents."""

    async def extract(
        self,
        *,
        filename: str,
        data: bytes,
        mime_type: str,
        fields: Sequence[FieldDefinition],
    ) -> ExtractedDocumentResult: ...


class DocumentSummarizerPort(Protocol):
    """Reads one uploaded file in any supported format and says what it contains."""

    async def summarize(
        self,
        *,
        filename: str,
        data: bytes,
        mime_type: str,
    ) -> DocumentSummary: ...


class SemanticMapperPort(Protocol):
    """Selective AI semantic column mapper on sanitized column profiles."""

    async def map_columns(
        self,
        *,
        entity_type: str,
        profiles: Sequence[ColumnProfile],
        available_fields: Sequence[FieldDefinition],
    ) -> list[ColumnMappingEntry]: ...


class WorkDispatcherPort(Protocol):
    """Dispatches async background work (analyze, commit) inside the tenant transaction."""

    async def dispatch_analyze(self, *, tenant_id: UUID, job_id: UUID) -> None: ...

    async def dispatch_commit(
        self, *, tenant_id: UUID, job_id: UUID, retry_only: bool = False, offset: int = 0
    ) -> None: ...


class ImportRepository(Protocol):
    """Persistence contract for staged universal imports."""

    async def create_job(self, job: ImportJob) -> ImportJob: ...

    async def get_job(self, tenant_id: UUID, job_id: UUID) -> ImportJob | None: ...

    async def find_by_idempotency(
        self, tenant_id: UUID, idempotency_key: str
    ) -> ImportJob | None: ...

    async def list_jobs(
        self, tenant_id: UUID, *, entity_type: str = "", limit: int = 25, offset: int = 0
    ) -> list[ImportJob]: ...

    async def save_job(
        self, job: ImportJob, *, expected_token: UUID | None = None
    ) -> ImportJob: ...

    async def request_cancel(self, tenant_id: UUID, job_id: UUID) -> ImportJob | None:
        """Lock the job, then record the cancellation against its latest committed state."""
        ...

    async def add_files(self, files: Sequence[ImportFileRecord]) -> None: ...

    async def list_files(self, tenant_id: UUID, job_id: UUID) -> list[ImportFileRecord]: ...

    async def update_file_scan(
        self,
        tenant_id: UUID,
        file_id: UUID,
        *,
        av_scan_status: str,
        detected_encoding: str = "",
        sheet_metadata: Sequence[dict[str, Any]] = (),
    ) -> None: ...

    async def replace_rows(
        self, tenant_id: UUID, job_id: UUID, rows: Sequence[ImportRow]
    ) -> None: ...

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
    ) -> tuple[list[ImportRow], int]: ...

    async def list_all_rows(self, tenant_id: UUID, job_id: UUID) -> list[ImportRow]: ...

    async def get_row(self, tenant_id: UUID, job_id: UUID, row_id: UUID) -> ImportRow | None: ...

    async def save_row(self, row: ImportRow) -> None: ...

    async def update_rows_apply_status(
        self,
        tenant_id: UUID,
        updates: Sequence[tuple[UUID, str, str]],
    ) -> None: ...

    async def add_changes(self, changes: Sequence[RecordChange]) -> None: ...

    async def inserted_record_ids(self, tenant_id: UUID, job_id: UUID) -> set[str]: ...

    async def list_changes(
        self, tenant_id: UUID, job_id: UUID, *, only_unreverted: bool = False
    ) -> list[RecordChange]: ...

    async def mark_changes_reverted(
        self, tenant_id: UUID, outcomes: Sequence[RevertOutcome]
    ) -> None: ...

    async def list_profiles(
        self, tenant_id: UUID, *, entity_type: str = ""
    ) -> list[MappingProfile]: ...

    async def save_profile(self, profile: MappingProfile) -> MappingProfile: ...

    async def add_audit(self, event: AuditEvent) -> None: ...

    async def acquire_identity_locks(self, tenant_id: UUID, lock_keys: Sequence[str]) -> None: ...

    async def purge_expired_raw_data(self, tenant_id: UUID) -> list[str]:
        """Clear expired raw payloads and retain pending object keys until acknowledged."""
        ...

    async def mark_expired_blobs_deleted(self, tenant_id: UUID, keys: Sequence[str]) -> None:
        """Clear only the expired file keys successfully deleted from storage."""
        ...


def build_target_match_candidates(
    incoming_keys: dict[str, str],
    incoming_payload: dict[str, str],
    candidates: Sequence[TargetRecord],
    *,
    inserted_by_job: Set[str] = frozenset(),
) -> MatchCandidate | None:
    """Resolve strongest deterministic match candidate for one row."""
    from connect.modules.importing.domain.matching import (
        compute_identity_keys,
        fuzzy_record_similarity,
    )

    email = incoming_keys.get("email", "")
    phone = incoming_keys.get("phone_e164", "")
    ext_id = incoming_keys.get("external_id", "")
    comp_nc = incoming_keys.get("composite_name_company", "")
    comp_np = incoming_keys.get("composite_name_phone", "")

    best_fuzzy: MatchCandidate | None = None
    for record in candidates:
        rec_keys = compute_identity_keys({**record.fields, **record.custom_fields})
        if ext_id and rec_keys.get("external_id") == ext_id:
            return MatchCandidate(record=record, method="exact", confidence=1.0)
        if email and rec_keys.get("email") == email:
            return MatchCandidate(record=record, method="exact", confidence=1.0)
        if phone and rec_keys.get("phone_e164") == phone:
            return MatchCandidate(record=record, method="normalized", confidence=0.96)
        if comp_nc and rec_keys.get("composite_name_company") == comp_nc:
            return MatchCandidate(record=record, method="composite", confidence=0.94)
        if comp_np and rec_keys.get("composite_name_phone") == comp_np:
            return MatchCandidate(record=record, method="composite", confidence=0.94)

        # Earlier chunks were part of the same preview. They must not introduce
        # fuzzy conflicts solely because of batch size. Keep identity and stop checks.
        if record.record_id in inserted_by_job and not record.is_stopped:
            continue
        sim = fuzzy_record_similarity(incoming_payload, record.fields)
        if 0.72 <= sim < 0.92 and (best_fuzzy is None or sim > best_fuzzy.confidence):
            best_fuzzy = MatchCandidate(record=record, method="ai_fuzzy", confidence=round(sim, 3))

    return best_fuzzy


__all__ = [
    "ColumnMappingEntry",
    "CustomFieldProposal",
    "DocumentExtractorPort",
    "DocumentSummarizerPort",
    "ExtractedDocumentResult",
    "FileParserPort",
    "ImportObjectStore",
    "ImportRepository",
    "MalwareScanner",
    "SemanticMapperPort",
    "TargetEntityPort",
    "TargetRegistry",
    "WorkDispatcherPort",
    "build_target_match_candidates",
]
