"""Target entity adapter pure domain DTOs (FR 25 platform reusability)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from connect.modules.importing.domain.models import ChangeOperation, FieldDataType


@dataclass(frozen=True, slots=True)
class CustomFieldSpec:
    field_key: str
    display_label: str
    data_type: FieldDataType
    created_by_job_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class EntityMatchQuery:
    emails: tuple[str, ...] = ()
    phones_e164: tuple[str, ...] = ()
    external_ids: tuple[str, ...] = ()
    composite_name_companies: tuple[str, ...] = ()
    composite_name_phones: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ResolvedRowOp:
    import_row_id: UUID
    operation: ChangeOperation
    target_record_id: str
    payload: dict[str, str]
    custom_fields: dict[str, str] = field(default_factory=dict)
    raw_payload: dict[str, str] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RowApplyOutcome:
    import_row_id: UUID
    ok: bool
    record_id: str = ""
    operation: ChangeOperation = "insert"
    before_snapshot: dict[str, Any] = field(default_factory=dict)
    after_snapshot: dict[str, Any] = field(default_factory=dict)
    changed_fields: tuple[str, ...] = ()
    error: str = ""


@dataclass(frozen=True, slots=True)
class RevertOutcome:
    change_id: UUID
    status: str  # "reverted" | "skipped_conflict" | "partial_conflict"
    note: str = ""
