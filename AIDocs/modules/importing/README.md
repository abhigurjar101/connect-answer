# Universal Intelligent File Import Engine (`connect.modules.importing`)

Reusable, hexagonal multi-format data ingestion module implementing **Task 16981**.

## Architecture

- **Domain (`connect/modules/importing/domain/`)**: Framework-free parsing cleaners, formula/filename/prompt sanitization (`security.py`), deterministic type & locale normalization (`normalizers.py`), spreadsheet header detection (`analyzer.py`), order-invariant hashing & multi-tier identity matching (`matching.py`), conflict-policy classification & safe patch diffing (`diff.py`), and adapter DTOs (`target.py`).
- **Application (`connect/modules/importing/application/`)**:
  - `TargetEntityPort` & `TargetRegistry` (`ports.py`): plugin contract implemented by domain modules via `connect/composition/importing/`.
  - `resolve_3_tier_mapping` (`mapping.py`): deterministic multilingual alias dictionary -> saved structure profile -> selective AI semantic mapping -> automatic custom field proposals.
  - `ImportPipeline` (`pipeline.py`): AV malware scan -> format parsing / OCR extraction -> staged `import_rows` -> advisory-locked batches of 250 rows with `import_record_changes` snapshots. With the worker dispatcher each delivery commits one batch with progress and queues the next, so cancellation stops later batches and applied rows can be rolled back (FR 17).
  - `RollbackService` (`rollback.py`): per-field conflict-checked undo that never overwrites post-import user edits or reverts opt-out status changes.
  - `ImportCoordinator` (`coordinator.py`): interactive wizard facade (create, attach, analyze, filter/page rows, edit mappings, resolve rows, confirm, cancel, retry failed, export formula-safe rejected CSV, rollback).
- **Infrastructure (`connect/modules/importing/infrastructure/`)**:
  - Multi-format parsers (`parsers/`): CSV/TSV/PSV (encoding detection, BOM stripping, multi-line cells, trailing junk), XLSX/XLSM (merged-cell forward-fill, `data_only=True`), XLS (`xlrd`), ODS (`odfpy`), JSON/JSONL, XML, VCF vCards, HTML tables/plain text, DOCX, PDF text layer (`pypdf`), and ZIP archives (zip-bomb compression-ratio/size limits, path-traversal blocking, executable blocking).
  - `OcrDocumentExtractor` (`ocr_extractor.py`): delegates scanned PDFs & PNG/JPG/WEBP/TIFF images to `DocumentReader` + grounded `MeteredLanguageModel`, flagging fields `< 0.85` confidence as `ExtractionUncertainty` with verbatim quotes/page citations.
  - `LlmSemanticMapper` (`llm_mapper.py`): prompt-injection hardened mapper wrapped in `outreach_model` (`MeteredLanguageModel`).
  - `SqlImportRepository` (`repository.py`) & `OutboxWorkDispatcher` (`work_dispatch.py`).

## Security & Compliance

- Permissions in `connect/platform/security/catalog.py`:
  - `importing.see` (READ)
  - `importing.change` (WRITE)
  - `importing.custom_fields` (WRITE — denied by default for `member`, granted to `owner`/`admin`)
  - `importing.rollback` (WRITE — denied by default for `member`, granted to `owner`/`admin`)
- `SALES_AGENT_LEADS` carries `importing.see` and `importing.change` grants.
- Malware scanning (`ClamAvScanner` when `CONNECT_CLAMAV_HOST` is set, else `NoopMalwareScanner`), ZIP bomb protection, CSV formula-cell escaping, protected field allowlists, and 30-day raw blob/payload purge (`purge-expired-imports` daily scheduler job).

## Adding Another Target Entity (FR 25)

1. Implement `TargetEntityPort` in `connect/composition/importing/<entity>_adapter.py` (never directly inside `connect/modules/`).
2. Register it in `targets_factory` inside `connect/composition/importing/wiring.py`.
3. Add any custom field support on the target entity table. Zero changes to `connect/modules/importing` are required.
