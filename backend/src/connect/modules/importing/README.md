# Universal Import Engine — Backend Code Map

Start here to understand the backend code for **Universal Intelligent File Import**.

> **Why isn't everything in one `main.py`?**
> Connect Answer enforces strict module layer boundaries via `lint-imports`
> (`domain` → `application` → `infrastructure` / `api`, wired only in `composition`).
> Merging everything into one file would break those contracts and CI. Use the table below to
> jump directly to the **MAIN** files and each supporting file.

## Where to start (MAIN files)

| Label | File | Role |
|---|---|---|
| **MAIN (Pipeline)** | `application/pipeline.py` | End-to-end analyze & commit workflow (parse → OCR → clinical guard → map → normalize → dedup → stage → commit). |
| **MAIN (API)** | `api/routes.py` | Every HTTP endpoint for jobs, uploads, analyze, rows, mapping, confirm, rollback, cancel, and `/summary`. |
| **MAIN (Wiring)** | `../../composition/importing/wiring.py` | Chooses storage (Azure Blob / local disk), malware scanner, OCR reader, Groq/Azure LLM models, and summarizer. |
| **MAIN (Local Dev Server)** | `../../../../../scripts/dev/run_importing_api.py` | Standalone FastAPI server for running the import engine locally (PostgreSQL or in-memory fallback). |

## Request flow

```mermaid
flowchart LR
  UI["UI: UniversalImportWizard.tsx"] --> API["api/routes.py"]
  API --> COORD["application/coordinator.py"]
  API --> SUM["application/summaries.py"]
  COORD --> PIPE["application/pipeline.py (MAIN)"]
  COORD --> RB["application/rollback.py"]
  PIPE --> PARSE["infrastructure/parsers/router.py"]
  PIPE --> OCR["infrastructure/ocr_extractor.py"]
  PIPE --> MAP["infrastructure/llm_mapper.py"]
  PIPE --> DOM["domain/* (pure rules)"]
  SUM --> DOCSUM["infrastructure/document_summarizer.py"]
  DOCSUM --> DOMSUM["domain/summary.py"]
  WIRING["composition/importing/wiring.py"] -.-> API
```

## Full file directory

### `api/` — HTTP layer
- `api/routes.py` — **[MAIN API]** FastAPI endpoints for the import workflow and document summaries.
- `api/dependencies.py` — Builds the per-request `ImportingClient` context (tenant, user, services).
- `api/permissions.py` — Role/permission checks for import routes.
- `api/schemas.py` — Pydantic request/response models returned by the API.

### `application/` — Use-case orchestration (no FastAPI / SQLAlchemy)
- `application/pipeline.py` — **[MAIN PIPELINE]** Analyze, stage, clinical lead-import guards, and chunked commit.
- `application/coordinator.py` — Job lifecycle coordinator (create, upload, analyze, confirm, retry, cancel).
- `application/summaries.py` — Document summary service (blocks clinical docs on `outreach.lead` imports, audits summary runs).
- `application/mapping.py` — Column mapping resolution and custom-field proposal logic.
- `application/rollback.py` — Safe rollback preview and execution (preserves post-import edits).
- `application/ports.py` — Protocol interfaces and shared dataclasses (`ExtractedDocumentResult`, repositories, parsers, scanners).

### `domain/` — Pure business rules (no frameworks, no I/O)
- `domain/models.py` — Core domain entities (`ImportJob`, `ImportFileRecord`, `ImportRow`, `MappingProfile`, `RecordChange`).
- `domain/summary.py` — Summary data model, tolerant LLM JSON parser, extractive fallback, and clinical document detection (`is_clinical_document_type`).
- `domain/analyzer.py` — `ParsedTable` and tabular analysis helpers.
- `domain/matching.py` — Deduplication and existing-record matching rules.
- `domain/normalizers.py` — Date order inference, email/phone/text normalization, and row validation.
- `domain/diff.py` — Before/after field diff calculation for updates and rollback.
- `domain/security.py` — Filename, extension, archive, and CSV formula-injection safety checks.
- `domain/target.py` — Target entity metadata (`FieldSpec`, `CustomFieldSpec`, `EntityMatchQuery`).

### `infrastructure/` — Parsers, AI/OCR adapters, and persistence
- `infrastructure/document_summarizer.py` — Calls Groq/Azure text or vision model for summaries, with extractive fallback.
- `infrastructure/document_text.py` — Plain-text extraction for PDF, DOCX, RTF, HTML/XML, spreadsheets, and text files.
- `infrastructure/ocr_extractor.py` — OCR + multimodal vision extraction for scanned PDFs and images.
- `infrastructure/llm_mapper.py` — AI-assisted semantic column mapper.
- `infrastructure/models.py` — SQLAlchemy ORM table definitions.
- `infrastructure/repository.py` — PostgreSQL implementation of `ImportRepository`.
- `infrastructure/work_dispatch.py` — Outbox work-item dispatcher for async jobs.
- `infrastructure/parsers/router.py` — **[PARSER ROUTER]** Dispatches each uploaded file to the right parser in worker threads.
- `infrastructure/parsers/tabular.py` — CSV, TSV, XLSX, XLSM, XLS, and ODS parser.
- `infrastructure/parsers/documents.py` — PDF, DOCX, HTML/XML, RTF, and text document parser.
- `infrastructure/parsers/structured.py` — JSON, JSONL/NDJSON, XML, and VCF parser.
- `infrastructure/parsers/archive.py` — Safe ZIP extraction with zip-bomb and traversal guards.

### `composition/importing/` — Dependency wiring (outside module)
- `wiring.py` — **[MAIN WIRING]** Builds object store, malware scanner, OCR reader, Groq/Azure LLM models, and summarizer.
- `outreach_adapter.py` — `LeadTargetAdapter` connecting imports to `outreach.lead` records.

### `tests/` — Module unit tests and fakes
- `tests/fakes.py` — In-memory repository/adapter fakes used by tests and `run_importing_api.py`.
- `tests/test_document_summary.py` — Summary parsing, extractive fallback, and clinical guard tests.
- `tests/test_release_formats.py` — Supported upload formats and release boundary tests.
- `tests/test_dedup_invariance_rollback.py` — Deduplication and rollback safety tests.
- `tests/test_mapping_normalization_ocr.py` — Mapping, normalization, and OCR tests.
- `tests/test_parsers_and_security.py` — Parser and security/zip-bomb tests.
- `tests/test_vision_and_local_ocr.py` — Vision LLM and local OCR reader tests.
