"""[MAIN PIPELINE] Async analyze and chunked idempotent commit execution pipeline.

See `modules/importing/README.md` for the full backend code map.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from uuid import UUID

from connect.integrations.ports import MalwareScanner
from connect.modules.importing.application.mapping import resolve_3_tier_mapping
from connect.modules.importing.application.ports import (
    DocumentExtractorPort,
    FileParserPort,
    ImportObjectStore,
    ImportRepository,
    SemanticMapperPort,
    TargetEntityPort,
    TargetRegistry,
    WorkDispatcherPort,
    build_target_match_candidates,
)
from connect.modules.importing.domain.diff import classify_row, compute_safe_patch, summarize_rows
from connect.modules.importing.domain.matching import (
    canonical_row_hash,
    compute_identity_keys,
    header_signature,
    normalize_header_token,
)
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
from connect.modules.importing.domain.normalizers import infer_date_order, normalize_row
from connect.modules.importing.domain.summary import (
    guess_document_type,
    is_clinical_document_type,
)
from connect.modules.importing.domain.target import (
    CustomFieldSpec,
    EntityMatchQuery,
    ResolvedRowOp,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

COMMIT_CHUNK_SIZE = 250
_TablePayload = tuple[
    str,
    tuple[str, ...],
    tuple[tuple[str, ...], ...],
    dict[int, tuple[ExtractionUncertainty, ...]],
]


def _serialize_mapping_config(
    *,
    headers: Sequence[str],
    entries: Sequence[ColumnMappingEntry],
    proposals: Sequence[CustomFieldProposal],
    date_order: str,
) -> dict[str, Any]:
    return {
        "headers": list(headers),
        "date_order": date_order,
        "columns": [
            {
                "column_index": e.column_index,
                "source_header": e.source_header,
                "target_field": e.target_field,
                "confidence": e.confidence,
                "method": e.method,
                "reason": e.reason,
            }
            for e in entries
        ],
        "proposed_custom_fields": [
            {
                "field_key": p.field_key,
                "display_label": p.display_label,
                "data_type": p.data_type,
                "source_header": p.source_header,
                "sample_values": list(p.sample_values),
                "approved": p.approved,
                "remap_to": p.remap_to,
            }
            for p in proposals
        ],
    }


def parse_proposals(mapping_config: dict[str, Any]) -> list[CustomFieldProposal]:
    raw = mapping_config.get("proposed_custom_fields", [])
    proposals: list[CustomFieldProposal] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        proposals.append(
            CustomFieldProposal(
                field_key=str(item.get("field_key", "")),
                display_label=str(item.get("display_label", "")),
                data_type=item.get("data_type", "text"),
                source_header=str(item.get("source_header", "")),
                sample_values=tuple(str(v) for v in item.get("sample_values", [])),
                approved=bool(item.get("approved", True)),
                remap_to=str(item.get("remap_to", "")),
            )
        )
    return proposals


def build_target_catalog(
    standard_fields: Sequence[FieldDefinition],
    custom_fields: Sequence[FieldDefinition],
    proposals: Sequence[CustomFieldProposal],
) -> dict[str, FieldDefinition]:
    catalog: dict[str, FieldDefinition] = {f.key: f for f in (*standard_fields, *custom_fields)}
    for prop in proposals:
        if prop.approved and not prop.remap_to and prop.field_key:
            key = f"custom.{prop.field_key}"
            catalog[key] = FieldDefinition(
                key=key,
                label=prop.display_label,
                data_type=prop.data_type,
                is_custom=True,
            )
    return catalog


def build_match_query(rows: Sequence[ImportRow]) -> EntityMatchQuery:
    emails = sorted({r.identity_keys["email"] for r in rows if "email" in r.identity_keys})
    phones = sorted(
        {r.identity_keys["phone_e164"] for r in rows if "phone_e164" in r.identity_keys}
    )
    ext_ids = sorted(
        {r.identity_keys["external_id"] for r in rows if "external_id" in r.identity_keys}
    )
    comp_nc = sorted(
        {
            r.identity_keys["composite_name_company"]
            for r in rows
            if "composite_name_company" in r.identity_keys
        }
    )
    comp_np = sorted(
        {
            r.identity_keys["composite_name_phone"]
            for r in rows
            if "composite_name_phone" in r.identity_keys
        }
    )
    return EntityMatchQuery(
        emails=tuple(emails),
        phones_e164=tuple(phones),
        external_ids=tuple(ext_ids),
        composite_name_companies=tuple(comp_nc),
        composite_name_phones=tuple(comp_np),
    )


class ImportPipeline:
    """Executes background analyze and idempotent commit phases."""

    def __init__(
        self,
        *,
        repo: ImportRepository,
        store: ImportObjectStore,
        scanner: MalwareScanner,
        parsers: FileParserPort,
        targets: TargetRegistry,
        semantic_mapper: SemanticMapperPort | None = None,
        ocr_extractor: DocumentExtractorPort | None = None,
        max_rows: int = 100_000,
        dispatcher: WorkDispatcherPort | None = None,
    ) -> None:
        self._repo = repo
        self._store = store
        self._scanner = scanner
        self._parsers = parsers
        self._targets = targets
        self._semantic_mapper = semantic_mapper
        self._ocr_extractor = ocr_extractor
        self._max_rows = max_rows
        # With a dispatcher the worker applies one batch per delivery, so every batch commits
        # on its own, progress becomes visible and cancellation takes effect between batches.
        self._dispatcher = dispatcher

    async def run_analyze(self, tenant_id: UUID, job_id: UUID) -> ImportJob:
        job = await self._repo.get_job(tenant_id, job_id)
        if job is None:
            raise ValueError(f"import job {job_id} not found")
        now = utcnow()
        if job.origin == "summary_only" or (
            job.retention_expires_at and job.retention_expires_at <= now
        ):
            return job
        if job.cancel_requested or job.status == "cancelled":
            return await self._repo.save_job(replace(job, status="cancelled"))
        job = await self._repo.save_job(replace(job, status="scanning", started_at=now))
        files = await self._repo.list_files(tenant_id, job_id)
        if not files:
            return await self._fail_job(job, "no uploaded files found for this job")

        adapter = self._targets.get(job.entity_type)
        std_fields = await adapter.get_standard_fields(tenant_id)
        custom_fields = await adapter.get_custom_fields(tenant_id)
        available_fields = [*std_fields, *custom_fields]

        parsed_batches: list[tuple[ImportFileRecord, str, list[_TablePayload]]] = []
        clinical_texts: list[str] = []
        row_count = 0

        for file_rec in files:
            raw_bytes = await self._store.get(key=file_rec.object_key)
            scan = await self._scanner.scan(data=raw_bytes, filename=file_rec.original_filename)
            if not scan.clean:
                await self._store.delete(key=file_rec.object_key)
                await self._repo.update_file_scan(tenant_id, file_rec.id, av_scan_status="infected")
                return await self._fail_job(
                    job, f"malware detected in {file_rec.original_filename}: {scan.signature}"
                )
            await self._repo.update_file_scan(tenant_id, file_rec.id, av_scan_status="clean")

            parsed_entries = await self._parsers.parse(
                filename=file_rec.original_filename,
                data=raw_bytes,
                mime_type=file_rec.mime_type,
                max_rows=self._max_rows,
            )
            file_sheets: list[dict[str, Any]] = []
            batch_tables: list[_TablePayload] = []
            for entry_name, entry_bytes, tables in parsed_entries:
                if not tables:
                    if self._ocr_extractor is None:
                        return await self._fail_job(
                            job, "A scanned section requires OCR. No rows were staged."
                        )
                    extracted = await self._ocr_extractor.extract(
                        filename=entry_name,
                        data=entry_bytes,
                        mime_type=file_rec.mime_type
                        if entry_name == file_rec.original_filename
                        else "",
                        fields=available_fields,
                    )
                    tables = [extracted.table]
                    uncertainties = extracted.uncertainties_by_row
                    if job.entity_type == "outreach.lead" and extracted.raw_text.strip():
                        clinical_texts.append(extracted.raw_text)
                else:
                    uncertainties = {}

                for tbl in tables:
                    row_count += len(tbl.rows)
                    if row_count > self._max_rows:
                        return await self._fail_job(
                            job, f"An import can hold at most {self._max_rows} rows. Split it."
                        )
                    file_sheets.append(
                        {
                            "name": tbl.sheet_name or entry_name,
                            "row_count": len(tbl.rows),
                            "column_count": len(tbl.headers),
                            "headers": list(tbl.headers),
                        }
                    )
                    batch_tables.append(
                        (tbl.sheet_name or entry_name, tbl.headers, tbl.rows, uncertainties)
                    )

            await self._repo.update_file_scan(
                tenant_id,
                file_rec.id,
                av_scan_status="clean",
                sheet_metadata=file_sheets,
            )
            if batch_tables:
                parsed_batches.append((file_rec, file_rec.original_filename, batch_tables))
                if job.entity_type == "outreach.lead" and any(
                    name == "Extracted" for name, _, _, _ in batch_tables
                ):
                    read_text = getattr(self._parsers, "extract_plain_text", None)
                    if callable(read_text):
                        plain = read_text(
                            filename=file_rec.original_filename,
                            data=raw_bytes,
                        )
                        if isinstance(plain, str) and plain.strip():
                            clinical_texts.append(plain)

        if not parsed_batches:
            return await self._fail_job(job, "no readable rows found in uploaded files")

        if (
            job.entity_type == "outreach.lead"
            and clinical_texts
            and is_clinical_document_type(guess_document_type("\n".join(clinical_texts)))
        ):
            return await self._fail_job(
                job,
                "This looks like a clinical document. "
                "Use Summarize only — it cannot be imported as sales leads.",
            )

        job = await self._repo.save_job(replace(job, status="analyzing"))

        # Resolve each distinct sheet layout independently: aliases on a later sheet
        # can legitimately map to a field already used on the first one.
        from connect.modules.importing.domain.analyzer import ParsedTable

        saved_profiles = await self._repo.list_profiles(tenant_id, entity_type=job.entity_type)
        columns: dict[str, ColumnMappingEntry] = {}
        profile_ids: set[UUID | None] = set()
        date_samples: list[str] = []
        for _, _, tables in parsed_batches:
            for name, headers, cells, _ in tables:
                if all(
                    (prior := columns.get(normalize_header_token(h))) and prior.target_field
                    for h in headers
                ):
                    continue
                resolution = await resolve_3_tier_mapping(
                    entity_type=job.entity_type,
                    table=ParsedTable(
                        sheet_name=name, headers=headers, rows=cells, made_up_headers=False
                    ),
                    available_fields=available_fields,
                    saved_profiles=saved_profiles,
                    source_name=job.source_name,
                    semantic_mapper=self._semantic_mapper,
                    auto_propose_custom_fields=bool(job.options.get("auto_custom_fields", True)),
                )
                profile_ids.add(resolution.matched_profile_id)
                for entry in resolution.entries:
                    key = normalize_header_token(entry.source_header)
                    existing = columns.get(key)
                    if existing and existing.target_field:
                        continue
                    index = existing.column_index if existing else len(columns)
                    columns[key] = replace(entry, column_index=index)
                    if (
                        entry.proposed_custom_field
                        and entry.proposed_custom_field.data_type == "date"
                    ):
                        idx = entry.column_index
                        date_samples.extend(
                            r[idx] for r in cells[:40] if idx < len(r) and r[idx].strip()
                        )
        date_order = infer_date_order(date_samples)

        entries = list(columns.values())
        proposals = [e.proposed_custom_field for e in entries if e.proposed_custom_field]
        if len({p.field_key for p in proposals}) != len(proposals):
            return await self._fail_job(
                job, "Distinct columns share a custom field key. Rename one."
            )
        catalog = build_target_catalog(std_fields, custom_fields, proposals)
        header_to_target = {key: e.target_field for key, e in columns.items() if e.target_field}

        staged_rows: list[ImportRow] = []
        for file_rec, _, tables in parsed_batches:
            for sheet_name, tbl_headers, tbl_rows, uncertainties in tables:
                col_targets = [
                    header_to_target.get(normalize_header_token(h), "") for h in tbl_headers
                ]
                for row_idx, raw_cells in enumerate(tbl_rows, start=1):
                    raw_payload: dict[str, str] = {}
                    for col_i, header_name in enumerate(tbl_headers):
                        raw_payload[header_name] = (
                            raw_cells[col_i] if col_i < len(raw_cells) else ""
                        )
                    mapped_raw: dict[str, str] = {}
                    for col_i, target_key in enumerate(col_targets):
                        if not target_key or col_i >= len(raw_cells):
                            continue
                        val = raw_cells[col_i].strip()
                        if not val:
                            continue
                        if target_key in mapped_raw and target_key == "notes":
                            mapped_raw[target_key] = f"{mapped_raw[target_key]} | {val}"
                        elif target_key not in mapped_raw:
                            mapped_raw[target_key] = val

                    normalized, val_errors = normalize_row(
                        mapped_raw, catalog, date_order=date_order
                    )
                    identity_keys = compute_identity_keys(normalized)
                    row_hash = canonical_row_hash(normalized)
                    staged_rows.append(
                        ImportRow(
                            id=new_id(),
                            tenant_id=tenant_id,
                            job_id=job_id,
                            file_id=file_rec.id,
                            sheet_name=sheet_name,
                            row_index=row_idx,
                            row_content_hash=row_hash,
                            raw_payload=raw_payload,
                            normalized_payload=normalized,
                            identity_keys=identity_keys,
                            classification="pending",
                            validation_errors=tuple(val_errors),
                            extraction_uncertainties=uncertainties.get(row_idx, ()),
                        )
                    )

        classified = await self._classify_staged_rows(
            tenant_id=tenant_id,
            job=job,
            adapter=adapter,
            rows=staged_rows,
        )
        if job.entity_type == "outreach.lead" and classified:
            # Any clinical document type blocks lead import — a referring clinician's
            # email must not bypass this (see release QA review).
            blob = "\n".join(
                " ".join(
                    [
                        str(row.normalized_payload.get("notes", "")),
                        *row.raw_payload.values(),
                    ]
                )
                for row in classified
            )
            if is_clinical_document_type(guess_document_type(blob)):
                return await self._fail_job(
                    job,
                    "This looks like a clinical document. "
                    "Use Summarize only — it cannot be imported as sales leads.",
                )
        await self._repo.replace_rows(tenant_id, job_id, classified)

        mapping_config = _serialize_mapping_config(
            headers=[e.source_header for e in entries],
            entries=entries,
            proposals=proposals,
            date_order=date_order,
        )
        summary = summarize_rows(classified, proposals)
        updated_job = await self._repo.save_job(
            replace(
                job,
                status="ready_for_review",
                mapping_config=mapping_config,
                summary_counts=summary,
                mapping_profile_id=next(iter(profile_ids)) if len(profile_ids) == 1 else None,
            )
        )
        await self._repo.add_audit(
            AuditEvent(
                id=new_id(),
                tenant_id=tenant_id,
                job_id=job_id,
                actor_id=job.created_by,
                action="import.analyzed",
                details={"summary": summary, "file_count": len(files)},
                created_at=utcnow(),
            )
        )
        return updated_job

    async def reclassify_existing_rows(self, job: ImportJob) -> ImportJob:
        """Re-map and re-classify already-parsed rows when the user changes column mappings."""
        adapter = self._targets.get(job.entity_type)
        std_fields = await adapter.get_standard_fields(job.tenant_id)
        custom_fields = await adapter.get_custom_fields(job.tenant_id)
        proposals = parse_proposals(job.mapping_config)
        catalog = build_target_catalog(std_fields, custom_fields, proposals)
        date_order = str(job.mapping_config.get("date_order", "MDY"))

        col_map: dict[str, str] = {}
        for col in job.mapping_config.get("columns", []):
            if isinstance(col, dict):
                hdr = str(col.get("source_header", ""))
                tgt = str(col.get("target_field", ""))
                if hdr and tgt:
                    col_map[normalize_header_token(hdr)] = tgt

        rows = await self._repo.list_all_rows(job.tenant_id, job.id)
        rebuilt: list[ImportRow] = []
        for row in rows:
            mapped_raw: dict[str, str] = {}
            for hdr, raw_val in row.raw_payload.items():
                tgt = col_map.get(normalize_header_token(hdr), "")
                val = raw_val.strip()
                if tgt and val:
                    if tgt in mapped_raw and tgt == "notes":
                        mapped_raw[tgt] = f"{mapped_raw[tgt]} | {val}"
                    elif tgt not in mapped_raw:
                        mapped_raw[tgt] = val
            normalized, val_errors = normalize_row(mapped_raw, catalog, date_order=date_order)
            rebuilt.append(
                replace(
                    row,
                    normalized_payload=normalized,
                    identity_keys=compute_identity_keys(normalized),
                    row_content_hash=canonical_row_hash(normalized),
                    validation_errors=tuple(val_errors),
                )
            )

        classified = await self._classify_staged_rows(
            tenant_id=job.tenant_id, job=job, adapter=adapter, rows=rebuilt
        )
        await self._repo.replace_rows(job.tenant_id, job.id, classified)
        summary = summarize_rows(classified, proposals)
        return await self._repo.save_job(replace(job, summary_counts=summary))

    async def _classify_staged_rows(
        self,
        *,
        tenant_id: UUID,
        job: ImportJob,
        adapter: TargetEntityPort,
        rows: Sequence[ImportRow],
    ) -> list[ImportRow]:
        candidates = await adapter.find_candidate_matches(
            tenant_id, job.target_scope_id, build_match_query(rows)
        )
        protected = adapter.get_protected_field_keys()
        seen_intra_keys: set[str] = set()
        classified: list[ImportRow] = []

        for row in rows:
            if row.user_resolution.action == "skip":
                classified.append(replace(row, classification="skipped"))
                continue

            # Track intra-file / cross-file duplicate keys across the job.
            intra_dup = False
            row_id_tokens = [
                f"{k}:{v}"
                for k, v in row.identity_keys.items()
                if k
                in (
                    "email",
                    "phone_e164",
                    "external_id",
                    "composite_name_company",
                    "composite_name_phone",
                )
                and v
            ]
            if any(tok in seen_intra_keys for tok in row_id_tokens):
                intra_dup = True
            else:
                seen_intra_keys.update(row_id_tokens)

            matched = build_target_match_candidates(
                row.identity_keys, row.normalized_payload, candidates
            )
            outcome = classify_row(
                normalized_payload=row.normalized_payload,
                validation_errors=row.validation_errors,
                uncertainties=row.extraction_uncertainties,
                intra_batch_duplicate=intra_dup,
                candidate=matched,
                policy=job.conflict_policy,
                allow_blank_overwrite=job.allow_blank_overwrite,
                protected_fields=protected,
            )
            classified.append(
                replace(
                    row,
                    classification=outcome.classification,
                    matched_record_id=outcome.matched_record_id,
                    match_method=outcome.match_method,
                    match_confidence=outcome.match_confidence,
                )
            )
        return classified

    async def run_commit(
        self, tenant_id: UUID, job_id: UUID, *, retry_only: bool = False, offset: int = 0
    ) -> ImportJob:
        job = await self._repo.get_job(tenant_id, job_id)
        if job is None:
            raise ValueError(f"import job {job_id} not found")
        if job.origin == "summary_only" or (
            job.retention_expires_at and job.retention_expires_at <= utcnow()
        ):
            return job
        if job.cancel_requested or job.status == "cancelled":
            return await self._repo.save_job(replace(job, status="cancelled"))
        if job.status in ("completed", "partial_success", "rolled_back", "failed"):
            return job  # A late duplicate delivery after the work finished.

        first_delivery = job.status != "processing"
        if first_delivery:
            job = await self._repo.save_job(replace(job, status="processing", started_at=utcnow()))
        adapter = self._targets.get(job.entity_type)
        proposals = parse_proposals(job.mapping_config)
        if first_delivery:
            # Provision approved custom fields atomically before writing rows.
            specs = [
                CustomFieldSpec(
                    field_key=p.field_key,
                    display_label=p.display_label,
                    data_type=p.data_type,
                    created_by_job_id=job.id,
                )
                for p in proposals
                if p.approved and not p.remap_to
            ]
            if specs:
                await adapter.provision_custom_fields(tenant_id, specs)

            # Save confirmed mapping profile for future structure reuse (FR 5).
            await self._persist_confirmed_profile(job)

        all_rows = await self._repo.list_all_rows(tenant_id, job_id)
        target_status = "failed" if retry_only else "pending"
        actionable = [
            r
            for r in all_rows
            if r.apply_status == target_status
            and r.classification in ("new", "enrich", "update", "potential_conflict")
            and r.user_resolution.action != "skip"
        ]

        protected = adapter.get_protected_field_keys()
        # Earlier batches of this job are already committed; they must not match later rows.
        inserted_by_job = await self._repo.inserted_record_ids(tenant_id, job_id)
        start = offset
        while start < len(actionable):
            latest = await self._repo.get_job(tenant_id, job_id)
            if latest is not None and latest.cancel_requested:
                job = await self._repo.save_job(replace(latest, status="cancelled"))
                return job

            chunk = actionable[start : start + COMMIT_CHUNK_SIZE]
            lock_tokens = sorted(
                {
                    f"{k}:{v}"
                    for row in chunk
                    for k, v in row.identity_keys.items()
                    if k in ("email", "phone_e164", "external_id") and v
                }
            )
            if lock_tokens:
                await self._repo.acquire_identity_locks(tenant_id, lock_tokens)

            # Re-check DB under advisory lock to defeat concurrent duplicate creation (FR 18).
            fresh_candidates = await adapter.find_candidate_matches(
                tenant_id, job.target_scope_id, build_match_query(chunk)
            )
            ops: list[ResolvedRowOp] = []
            skipped_updates: list[tuple[UUID, str, str]] = []

            for row in chunk:
                op = self._build_row_op(
                    row=row,
                    job=job,
                    candidates=fresh_candidates,
                    protected=protected,
                    inserted_by_job=inserted_by_job,
                )
                if op is None:
                    skipped_updates.append((row.id, "skipped", ""))
                else:
                    ops.append(op)

            if skipped_updates:
                await self._repo.update_rows_apply_status(tenant_id, skipped_updates)
            if not ops:
                if self._dispatcher is not None:
                    return await self._checkpoint(
                        job, proposals, retry_only, start, len(actionable) > len(chunk)
                    )
                start += COMMIT_CHUNK_SIZE
                continue

            outcomes = await adapter.apply_batch(
                tenant_id, job.target_scope_id, ops, options=job.options
            )
            now = utcnow()
            status_updates: list[tuple[UUID, str, str]] = []
            change_records: list[RecordChange] = []
            for outcome in outcomes:
                if outcome.ok:
                    if outcome.operation == "insert":
                        inserted_by_job.add(outcome.record_id)
                    status_updates.append((outcome.import_row_id, "applied", ""))
                    change_records.append(
                        RecordChange(
                            id=new_id(),
                            tenant_id=tenant_id,
                            job_id=job_id,
                            import_row_id=outcome.import_row_id,
                            entity_type=job.entity_type,
                            record_id=outcome.record_id,
                            operation=outcome.operation,
                            before_snapshot=outcome.before_snapshot,
                            after_snapshot=outcome.after_snapshot,
                            changed_fields=outcome.changed_fields,
                            created_at=now,
                        )
                    )
                else:
                    status_updates.append((outcome.import_row_id, "failed", outcome.error[:500]))

            await self._repo.update_rows_apply_status(tenant_id, status_updates)
            if change_records:
                await self._repo.add_changes(change_records)
            if self._dispatcher is not None:
                # A failed retry stays in the same state, so the next delivery must skip it.
                repeated = sum(1 for _, status, _ in status_updates if status == target_status)
                return await self._checkpoint(
                    job,
                    proposals,
                    retry_only,
                    start + repeated,
                    start + len(chunk) < len(actionable),
                )
            start += COMMIT_CHUNK_SIZE

        return await self._finish(job, proposals, retry_only)

    async def _checkpoint(
        self,
        job: ImportJob,
        proposals: Sequence[CustomFieldProposal],
        retry_only: bool,
        next_offset: int,
        more: bool,
    ) -> ImportJob:
        """Commit this batch with its progress and either queue the next one or finish."""
        if not more or self._dispatcher is None:
            return await self._finish(job, proposals, retry_only)
        rows = await self._repo.list_all_rows(job.tenant_id, job.id)
        saved = await self._repo.save_job(
            replace(job, summary_counts=summarize_rows(rows, proposals))
        )
        await self._dispatcher.dispatch_commit(
            tenant_id=job.tenant_id, job_id=job.id, retry_only=retry_only, offset=next_offset
        )
        return saved

    async def _finish(
        self, job: ImportJob, proposals: Sequence[CustomFieldProposal], retry_only: bool
    ) -> ImportJob:
        tenant_id, job_id = job.tenant_id, job.id
        refreshed_rows = await self._repo.list_all_rows(tenant_id, job_id)
        summary = summarize_rows(refreshed_rows, proposals)
        final_status = "partial_success" if summary.get("failed", 0) > 0 else "completed"
        finished = await self._repo.save_job(
            replace(
                job,
                status=final_status,
                summary_counts=summary,
                completed_at=utcnow(),
            )
        )
        await self._repo.add_audit(
            AuditEvent(
                id=new_id(),
                tenant_id=tenant_id,
                job_id=job_id,
                actor_id=job.created_by,
                action="import.committed",
                details={"status": final_status, "summary": summary, "retry_only": retry_only},
                created_at=utcnow(),
            )
        )
        return finished

    def _build_row_op(
        self,
        *,
        row: ImportRow,
        job: ImportJob,
        candidates: Sequence[Any],
        protected: frozenset[str],
        inserted_by_job: set[str],
    ) -> ResolvedRowOp | None:
        merged_payload = {**row.normalized_payload, **row.user_resolution.field_overrides}
        matched = build_target_match_candidates(
            row.identity_keys, merged_payload, candidates, inserted_by_job=inserted_by_job
        )

        action = row.user_resolution.action
        if matched is not None and matched.record.is_stopped:
            return None

        # A reviewed update must not turn into an insert or follow a different match.
        if action == "merge" or (not action and row.matched_record_id):
            target_id = row.user_resolution.target_record_id or row.matched_record_id
            if matched is None or matched.record.record_id != target_id:
                return None

        classification = row.classification
        if not action:
            if row.classification == "potential_conflict":
                return None
            # A new match can appear between preview and the locked read. Apply the
            # same skip, manual-review and uncertainty rules as during preview.
            decision = classify_row(
                normalized_payload=merged_payload,
                validation_errors=row.validation_errors,
                uncertainties=row.extraction_uncertainties,
                intra_batch_duplicate=False,
                candidate=matched,
                policy=job.conflict_policy,
                allow_blank_overwrite=job.allow_blank_overwrite,
                protected_fields=protected,
            )
            classification = decision.classification
            if classification not in ("new", "enrich", "update"):
                return None

        if matched is not None and action != "create_new":
            patch, _ = compute_safe_patch(
                merged_payload,
                matched.record,
                policy="update_existing" if action == "merge" else job.conflict_policy,
                allow_blank_overwrite=job.allow_blank_overwrite,
                protected_fields=protected,
            )
            if not patch:
                return None
            std_patch, custom_patch = _split_custom_fields(patch)
            op_kind = "update" if classification == "update" or action == "merge" else "enrich"
            return ResolvedRowOp(
                import_row_id=row.id,
                operation=op_kind,
                target_record_id=matched.record.record_id,
                payload=std_patch,
                custom_fields=custom_patch,
                raw_payload=row.raw_payload,
                options=job.options,
            )

        std_fields, custom_fields = _split_custom_fields(merged_payload)
        return ResolvedRowOp(
            import_row_id=row.id,
            operation="insert",
            target_record_id="",
            payload=std_fields,
            custom_fields=custom_fields,
            raw_payload=row.raw_payload,
            options=job.options,
        )

    async def _persist_confirmed_profile(self, job: ImportJob) -> None:
        headers = [str(h) for h in job.mapping_config.get("headers", [])]
        if not headers:
            return
        mapping: dict[str, str] = {}
        for col in job.mapping_config.get("columns", []):
            if isinstance(col, dict) and col.get("source_header") and col.get("target_field"):
                mapping[str(col["source_header"])] = str(col["target_field"])
        if not mapping:
            return
        now = utcnow()
        await self._repo.save_profile(
            MappingProfile(
                id=new_id(),
                tenant_id=job.tenant_id,
                entity_type=job.entity_type,
                name=job.source_name or "Default mapping",
                header_signature=header_signature(headers),
                headers=tuple(headers),
                mapping=mapping,
                approved_by=job.created_by,
                usage_count=1,
                last_used_at=now,
                created_at=now,
                updated_at=now,
            )
        )

    async def _fail_job(self, job: ImportJob, reason: str) -> ImportJob:
        failed = await self._repo.save_job(
            replace(job, status="failed", error_message=reason[:500], completed_at=utcnow())
        )
        await self._repo.add_audit(
            AuditEvent(
                id=new_id(),
                tenant_id=job.tenant_id,
                job_id=job.id,
                actor_id=job.created_by,
                action="import.failed",
                details={"reason": reason[:200]},
                created_at=utcnow(),
            )
        )
        return failed


def _split_custom_fields(payload: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
    std: dict[str, str] = {}
    custom: dict[str, str] = {}
    for key, val in payload.items():
        if key.startswith("custom."):
            custom[key.removeprefix("custom.")] = val
        elif key != "full_name":
            std[key] = val
    return std, custom
