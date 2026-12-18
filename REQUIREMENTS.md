# Connect Answer AI — Requirements Specification (Task 16981)

## 1. Work Item & Assignment Source

- **Azure DevOps Task:** [Task 16981 — Universal Intelligent File Import Engine](https://dev.azure.com/dpat1411/MyOffice%20Answer/_workitems/edit/16981)
- **Parent User Story:** [User Story 16980 — Fix Import a File Functionality In New Connect Answer For Outbound Sales · AI employee](https://dev.azure.com/dpat1411/MyOffice%20Answer/_workitems/edit/16980) (under Feature `16715`: *AI Employee Management & Automation*)
- **State / Priority / Iteration:** `New` · Priority `1` · `MyOffice Answer\Sprint 88`
- **Assigned To:** Abhi Kumar (`Abhi.kumar@myofficeanswer.com`)
- **Created By / Updated By:** Sarvesh Patel (2026-12-15) · Milan N. Kalola (2026-12-16)
- **Navigation Context:** `AI employees -> Sam -> Leads -> Import a file` (and standalone portal `/imports` plus `/app/imports`)
- **Repository Baseline:** `/Users/abhigurjar/Desktop/connect-answer-ai` (branch `abhi/task-16981-universal-import` off `main` @ `d285a2e1`)

### Objective

Enhance the existing **Import a file** feature into a reusable, AI-assisted **Universal Import Engine** capable of importing data from different file formats and dynamically adapting to different client data structures without requiring predefined templates or manual file preparation.

---

## 2. Core User Experience Flow

The Azure DevOps specification defines the 7-stage logical pipeline:

`Upload File → Analyze → Automatically Map → Detect Duplicates → Preview → Confirm → Import Summary`

In the RunPayments-inspired Connect Answer frontend (`UniversalImportWizard.tsx`), those 7 backend capabilities are surfaced through a streamlined 3-step UX so users act only on exceptions:

1. **Upload:** Drag-and-drop or multi-file attach (`ImportUploadStep`), optional source name, target group, conflict policy, and a compact business-contact compliance note (*Business contacts only — do not upload patient information.*). Clicking **Upload & Analyze** runs file upload, malware/magic-byte check, parsing/OCR, 3-tier mapping, and multi-tier deduplication.
2. **Review & Import:** Categorized staging counts (`New`, `Enrich / Update`, `Needs Decision`, `Stopped / Invalid`), virtualized/filterable inline preview & resolution grid (`ImportPreviewGrid`), custom-field creation approvals, and a collapsible mapping editor (`ImportMappingStep`) that auto-opens only when unmapped columns, low-confidence mappings, or proposed custom fields exist.
3. **Summary:** Completion counts, rejected-CSV formula-safe export, failed-row retry, `Uploaded Files` metadata view, `Change Audit` before/after snapshots, and conflict-safe `Rollback` (`ImportHistoryPanel` & `ImportAuditViews`).

---

## 3. Functional Requirements (FR 1–25) & Implementation Traceability

| ID | Requirement (from Task 16981) | Status in Repo | Implementation Reference |
| :--- | :--- | :--- | :--- |
| **FR 1** | Support common spreadsheet, CSV, document, PDF, text, structured data, contact, image, scanned document, and compressed file formats. | Implemented (note allowlist delta below) | `importing/domain/security.py` (`ALLOWED_EXTENSIONS`), `importing/infrastructure/parsers/{router,tabular,structured,documents,archive}.py` |
| **FR 2** | Automatically analyze uploaded files and identify worksheets, tables, headers, rows, columns, data types, and record boundaries. | Implemented | `importing/domain/analyzer.py`, `importing/infrastructure/ocr_extractor.py` |
| **FR 3** | Intelligently map uploaded columns to existing standard and custom fields based on names, values, context, and semantic meaning. | Implemented | `importing/application/mapping.py`, `importing/infrastructure/llm_mapper.py` |
| **FR 4** | Automatically create tenant-specific custom fields for meaningful unmapped columns and preserve all meaningful source information. | Implemented (API/worker + `t_0119`; requires `importing.custom_fields` permission) | `database/tenant/migrations/versions/20261216_t_0119_outreach_custom_fields_and_identities.py`, `composition/importing/outreach_adapter.py` |
| **FR 5** | Remember confirmed field mappings and reuse them for future imports with similar structures. | Implemented | `import_mapping_profiles`, order-invariant header hash (`matching.py`), `mapping.py` |
| **FR 6** | Detect duplicate records within uploaded files, across multiple uploaded files, and against existing tenant database records. | Implemented | `importing/application/pipeline.py`, `importing/domain/matching.py` |
| **FR 7** | Support exact, normalized, composite, and AI-assisted duplicate matching without falsely merging unrelated records. | Implemented | `importing/domain/matching.py`, `importing/domain/diff.py`, `outreach/tests` & `importing/tests` |
| **FR 8** | Support incremental imports: re-uploading with extra rows, columns, or updates processes only new records and applicable changes. | Implemented | `row_content_hash`, `matching.py`, `diff.py` |
| **FR 9** | Provide configurable conflict resolution options (`skip`, `enrich_missing`, `update_existing`, `manual_review`). | Implemented | `ConflictPolicy`, `diff.py`, `UniversalImportWizard.tsx` |
| **FR 10** | Preserve existing non-empty information by default; missing/blank imported values must not overwrite existing values unless authorized. | Implemented (`allow_blank_overwrite=False` default) | `diff.py`, `test_dedup_invariance_rollback.py` |
| **FR 11** | Never delete existing records simply because they are missing from a newly uploaded file. | Implemented | `outreach_adapter.py`, `test_dedup_invariance_rollback.py` |
| **FR 12** | Provide an intelligent import preview displaying new, duplicate, updated, invalid, potential conflict rows, and proposed custom fields. | Implemented | `ImportPreviewGrid.tsx`, `ImportMappingStep.tsx` |
| **FR 13** | Allow users to correct validation errors, modify field mappings, and resolve conflicts directly in the UI. | Implemented | `ImportPreviewGrid.tsx`, `ImportMappingStep.tsx`, `coordinator.py` |
| **FR 14** | Handle inconsistent structures, multiple sheets, missing/duplicate headers, merged cells, blank rows, multilingual headers, formulas, encodings, and international formats. | Implemented | `tabular.py`, `normalizers.py`, `analyzer.py`, `test_parsers_and_security.py` |
| **FR 15** | Support OCR and AI-assisted extraction for unstructured and scanned documents; highlight uncertain extractions for review. | Implemented (see `MODEL_REQUIREMENTS.md`) | `local_ocr.py`, `vision.py`, `ocr_extractor.py`, `OcrDocumentExtractor` `< 0.85` confidence flagging |
| **FR 16** | Validate and normalize imported data while preserving original values where necessary. | Implemented (`raw_payload` + `normalized_payload`, E.164 phone, locale dates) | `normalizers.py`, `import_rows` schema |
| **FR 17** | Support asynchronous background processing, progress tracking, cancellation, retries, batching, partial failures, and large files. | Implemented, pending sign-off: one outbox delivery commits each 250-row batch with progress and queues the next; cancel locks the job and stops later batches; cancelled jobs can be rolled back. Verified on PostgreSQL with 251 contacts. | `pipeline.py`, `work_dispatch.py`, `platform/messaging/relay.py`, `AIDocs/testing/import-release-design.md` |
| **FR 18** | Ensure idempotent operations and protection against concurrent duplicate creation. | Implemented (`idempotency_key` + `concurrency_token` 409 + advisory lock) | `models.py`, `repository.py`, `coordinator.py` |
| **FR 19** | Maintain comprehensive import history (file metadata, mapping config, results, validation errors, record-level changes). | Implemented | `import_jobs`, `import_files`, `import_rows`, `import_record_changes`, `ImportHistoryPanel.tsx` |
| **FR 20** | Download rejected records, retry failed records, and safely roll back imports without affecting subsequent unrelated edits. | Implemented | `coordinator.py`, `rollback.py`, `ImportHistoryPanel.tsx` |
| **FR 21** | Make imported standard and custom fields available for search, filtering, sorting, reporting, campaigns, AI employees, and workflows. | Implemented in Outreach leads & templates; cross-module expansion tracked via `TargetEntityPort` | `outreach/domain/template.py`, `outreach/infrastructure/repository.py`, `LeadsTab.tsx` |
| **FR 22** | Preserve lead communication history, campaign associations, ownership, notes, consent preferences, and unsubscribe statuses. | Implemented (`PROTECTED_FIELDS`, zero outbound send on import) | `diff.py`, `outreach_adapter.py`, `test_dedup_invariance_rollback.py` |
| **FR 23** | Enforce tenant isolation, RBAC, malware scanning, file validation, encryption, audit logging, retention policies, and prompt-injection defense. | Implemented (`needs()` RBAC, ClamAV `INSTREAM`, zip-bomb/magic-byte checks, CSV formula escaping, `<untrusted_document>` tags, scheduler purge) | `platform/security/catalog.py`, `importing/domain/security.py`, `clamav.py`, `hosts/scheduler/main.py` |
| **FR 24** | Use deterministic parsing, validation, and matching wherever possible; apply AI selectively for semantic mapping, OCR, and fuzzy review. | Implemented | `analyzer.py`, `mapping.py`, `ocr_extractor.py`, `test_mapping_normalization_ocr.py` |
| **FR 25** | Develop the import engine as a reusable platform capability rather than lead-specific or client-specific code. | Implemented (`connect.modules.importing` isolated via `import-linter`) | `pyproject.toml`, `importing/application/ports.py`, `composition/importing/wiring.py` |

> **Allowlist Note:** `importing/domain/security.py` accepts 28 extensions: `.csv, .tsv, .tab, .txt, .xlsx, .xlsm, .xls, .ods, .json, .jsonl, .ndjson, .xml, .vcf, .docx, .pdf, .html, .htm, .rtf, .md, .png, .jpg, .jpeg, .webp, .tiff, .tif, .bmp, .gif, .zip`. HEIC and legacy Word `.doc` are unsupported. `test_release_formats.py` derives its upload matrix from `ALLOWED_EXTENSIONS`. Support for a container does not guarantee readable content or a complete summary.

---

## 4. Acceptance Criteria (AC 1–14) & Expected Outcome

- **No manual file prep:** Supported files import without changing source headers or converting to a predefined template.
- **Dynamic custom fields:** Unmapped meaningful columns map intelligently or create tenant-specific custom fields.
- **Invariance & incremental sync:** Re-uploading an unchanged file creates `0` new records; extra rows add only new rows; extra columns enrich existing rows; row/column reordering and renaming files preserve dedup identity.
- **Safety & human-in-the-loop:** Existing data is not blank-overwritten or deleted; uncertain matches/OCR reads are flagged for review; invalid rows can be edited or retried without duplicating applied rows; concurrent imports cannot create duplicate confirmed identities.
- **Compliance & auditability:** Importing leads never initiates outbound communication; every operation is traceable and reversible; custom fields are available to authorized modules/AI employees; engine stays reusable across entity types.
- **Expected Outcome:** A universal, intelligent, self-configuring import engine across client data structures that preserves data integrity and eliminates per-client import code.

---

## 5. Architecture, Governance & Local Setup Constraints

- **Module Isolation (`pyproject.toml` / `AGENTS.md`):** `connect.modules.importing` follows hexagonal boundaries (`domain` -> `application` -> `infrastructure` -> `api`), verified by `uv run lint-imports` (`152 kept, 0 broken`).
- **Azure DevOps & Cloud Model Sourcing (verified against `https://dev.azure.com/dpat1411/Connect%20Answer%20AI/_git/Connect%20Answer%20AI`):**
  - CI/CD (`.azuredevops/pipelines/build-images.yml`, `deploy.yml`) builds and promotes `connect-intelligence` and sibling images via ACR (`acrconnectdevcaai.azurecr.io`, `acrconnectstage.azurecr.io` / `moaregistry.azurecr.io`, `acrconnectprod.azurecr.io`), using `uv sync --frozen` (no Azure Artifacts PyPI feed is used).
  - Azure Key Vault (`deploy/base/secret-provider-classes.yaml`) and `deploy/config/dev/common.env` source `CONNECT_AZURE_OPENAI_DEPLOYMENT=gpt-5` (`2025-04-01-preview`), `connect-anthropic-api-key` (`claude-opus-5-5` / `claude-sonnet-5-5`), and `connect-intelligence-api-key`.
  - Upstream Azure DevOps branch `origin/ghanshyamj/ocr-engine` adds `RoutedDocumentReader` (`routed.py`) + free local triage (`triage.py`) routing across Azure Document Intelligence `prebuilt-read` -> `prebuilt-layout` (`2024-11-30`), and `origin/intake-simple` adds `ModelFieldReader`, `PageImageReader`, `ModelSecondLook`, and `ModelPageSorter`; adopting `RoutedDocumentReader` inside `composition/importing/wiring.py` once `ocr-engine` merges to `main` lowers cloud OCR cost.
  - Note: Local `az` CLI is currently unauthenticated (`Please run 'az login'`); live Key Vault/Cognitive Services secret listings require signing in to `az`.
- **Database per Tenant:** Tenant migrations `20261216_t_0118_universal_import_engine.py` and `20261216_t_0119_outreach_custom_fields_and_identities.py` require Postgres (`CONNECT_TEST_DATABASE_URL`) for `-m migration` integration tests.
- **RBAC Permissions (`platform/security/catalog.py`):** `importing.see`, `importing.change`, `importing.custom_fields`, `importing.rollback`.
- **Dependency Installation:** See `requirements.txt` (platform + backend runtime) and `requirements-models.txt` (OCR, parsing & Vision AI models).
- **Local Verification:**
  - Backend: `uv run ruff check ...`, `uv run pyright ...`, `uv run lint-imports`, `uv run pytest backend/src/connect/modules/importing/tests -v`
  - Frontend (`ui/apps/main-web`): `vitest run`, `tsc --noEmit`, `vite build`
