"""Duplicate classification, conflict-policy evaluation, and safe non-empty preservation."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from connect.modules.importing.domain.models import (
    ConflictPolicy,
    CustomFieldProposal,
    ExtractionUncertainty,
    ImportRow,
    RowClassification,
    ValidationIssue,
)


@dataclass(frozen=True, slots=True)
class TargetRecord:
    """Snapshot of an existing target entity record returned by TargetEntityPort."""

    record_id: str
    status: str
    is_stopped: bool
    stop_reason: str
    fields: dict[str, str]
    custom_fields: dict[str, str]
    protected_fields: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class MatchCandidate:
    """Candidate match against an existing tenant DB record."""

    record: TargetRecord
    method: str  # "exact" | "normalized" | "composite" | "ai_fuzzy"
    confidence: float


@dataclass(frozen=True, slots=True)
class ClassificationResult:
    classification: RowClassification
    matched_record_id: str = ""
    match_method: str = ""
    match_confidence: float | None = None
    reason: str = ""
    pending_field_changes: tuple[str, ...] = ()


def _same_value(a: str, b: str) -> bool:
    return " ".join(a.split()).lower() == " ".join(b.split()).lower()


def compute_safe_patch(
    incoming: Mapping[str, str],
    existing: TargetRecord,
    *,
    policy: ConflictPolicy,
    allow_blank_overwrite: bool,
    protected_fields: frozenset[str],
) -> tuple[dict[str, str], list[str]]:
    """Compute fields that would change on `existing`, enforcing FR 10 (no blank overwrites)
    and FR 22 (protected operational/consent/comms fields never mutated)."""
    patch: dict[str, str] = {}
    conflicts: list[str] = []
    combined_existing = {**existing.fields, **existing.custom_fields}
    all_protected = protected_fields | existing.protected_fields

    for key, raw_value in incoming.items():
        if key in all_protected or key == "full_name":
            continue
        new_val = raw_value.strip()
        old_val = combined_existing.get(key, "").strip()
        if not new_val:
            if allow_blank_overwrite and old_val and policy == "update_existing":
                patch[key] = ""
            continue
        if _same_value(old_val, new_val):
            continue
        if not old_val or policy == "update_existing":
            patch[key] = new_val
        elif policy in ("enrich_missing", "manual_review"):
            conflicts.append(key)
    return patch, conflicts


def classify_row(
    *,
    normalized_payload: Mapping[str, str],
    validation_errors: Sequence[ValidationIssue],
    uncertainties: Sequence[ExtractionUncertainty],
    intra_batch_duplicate: bool,
    candidate: MatchCandidate | None,
    policy: ConflictPolicy,
    allow_blank_overwrite: bool,
    protected_fields: frozenset[str],
) -> ClassificationResult:
    """Classify one staged row deterministically per FR 6-12 and FR 15."""
    if validation_errors:
        return ClassificationResult(classification="invalid", reason="validation errors")
    if intra_batch_duplicate:
        return ClassificationResult(
            classification="duplicate",
            match_method="intra_batch",
            match_confidence=1.0,
            reason="duplicate identity within uploaded batch",
        )
    if uncertainties:
        return ClassificationResult(
            classification="potential_conflict",
            matched_record_id=candidate.record.record_id if candidate else "",
            match_method=candidate.method if candidate else "ocr_uncertain",
            match_confidence=candidate.confidence if candidate else None,
            reason="uncertain OCR/AI extraction requires confirmation",
        )
    if candidate is None:
        return ClassificationResult(classification="new")

    existing = candidate.record
    if existing.is_stopped:
        return ClassificationResult(
            classification="stopped",
            matched_record_id=existing.record_id,
            match_method=candidate.method,
            match_confidence=candidate.confidence,
            reason=existing.stop_reason or "record is stopped / do not contact",
        )

    # Uncertain/fuzzy candidate match always goes to human review (never silent merge).
    if candidate.method == "ai_fuzzy" or candidate.confidence < 0.92:
        return ClassificationResult(
            classification="potential_conflict",
            matched_record_id=existing.record_id,
            match_method=candidate.method,
            match_confidence=candidate.confidence,
            reason="uncertain duplicate match requires review",
        )

    if policy == "skip":
        return ClassificationResult(
            classification="duplicate",
            matched_record_id=existing.record_id,
            match_method=candidate.method,
            match_confidence=candidate.confidence,
            reason="existing record skipped by policy",
        )

    patch, conflicts = compute_safe_patch(
        normalized_payload,
        existing,
        policy=policy,
        allow_blank_overwrite=allow_blank_overwrite,
        protected_fields=protected_fields,
    )

    if policy == "manual_review" and (patch or conflicts):
        return ClassificationResult(
            classification="potential_conflict",
            matched_record_id=existing.record_id,
            match_method=candidate.method,
            match_confidence=candidate.confidence,
            pending_field_changes=tuple(sorted(set(patch) | set(conflicts))),
            reason="manual conflict review selected",
        )

    if not patch:
        return ClassificationResult(
            classification="duplicate",
            matched_record_id=existing.record_id,
            match_method=candidate.method,
            match_confidence=candidate.confidence,
            reason="unchanged relative to existing record",
        )

    combined_existing = {**existing.fields, **existing.custom_fields}
    only_missing = all(not combined_existing.get(k, "").strip() for k in patch)
    kind: RowClassification = "enrich" if only_missing else "update"
    return ClassificationResult(
        classification=kind,
        matched_record_id=existing.record_id,
        match_method=candidate.method,
        match_confidence=candidate.confidence,
        pending_field_changes=tuple(sorted(patch)),
    )


def summarize_rows(
    rows: Sequence[ImportRow],
    proposed_custom_fields: Sequence[CustomFieldProposal] = (),
) -> dict[str, int]:
    counts: dict[str, int] = {
        "total": len(rows),
        "new": 0,
        "duplicate": 0,
        "enrich": 0,
        "update": 0,
        "potential_conflict": 0,
        "stopped": 0,
        "invalid": 0,
        "skipped": 0,
        "uncertain_ocr": 0,
        "applied": 0,
        "failed": 0,
        "proposed_custom_fields": sum(1 for cf in proposed_custom_fields if not cf.remap_to),
    }
    for row in rows:
        if row.classification in counts:
            counts[row.classification] += 1
        if row.extraction_uncertainties:
            counts["uncertain_ocr"] += 1
        if row.apply_status == "applied":
            counts["applied"] += 1
        elif row.apply_status == "failed":
            counts["failed"] += 1
        elif row.apply_status == "skipped" and row.classification != "skipped":
            counts["skipped"] += 1
    return counts
