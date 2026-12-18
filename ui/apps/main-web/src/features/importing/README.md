# Universal Import Feature — UI Code Map

Start here to understand the frontend code for **Intelligent Document Upload** (`/imports`).

## Where to start (MAIN file)

| Label | File | Role |
|---|---|---|
| **MAIN (UI Wizard)** | `UniversalImportWizard.tsx` | Orchestrates the entire 3-step workflow: Upload → Review & Import → Results / Document Summary. |
| **Route Entry** | `ImportsPortalPage.tsx` | Standalone `/imports` page shell hosting the wizard and analyzed-files list. |
| **API Client** | `api.ts` | Typed HTTP client calls for every `/api/v1/tenants/{id}/imports/*` endpoint. |

## Full file directory

### Pages & main orchestrator
- `UniversalImportWizard.tsx` — **[MAIN UI]** Complete state machine for upload, analyze, mapping, review, confirm, rollback, and summaries.
- `ImportsPortalPage.tsx` — Standalone `/imports` route page.
- `ImportsWorkbenchPage.tsx` — Embedded workbench view (`/app/imports`).

### Workflow step & view components
- `ImportUploadStep.tsx` — Step 1: drag-and-drop file chooser, image preview, options, **Summarize only**, and **Upload & Analyze**.
- `ImportMappingStep.tsx` — Step 2 (fields view): column-to-field mapping and custom-field proposals.
- `ImportPreviewGrid.tsx` — Step 2 (review view): paginated staged rows, filters, inline edits, and duplicate resolution.
- `ImportDocumentSummary.tsx` — AI **Document Summary** panel (calls `/summary` per file, renders spinner, overview, key points, sections, and retry).
- `ImportAuditViews.tsx` — Step 3 **Uploaded Files** and **Change Audit** diff tabs.
- `ImportHistoryPanel.tsx` — Analyzed/past jobs list shown beside the wizard.
- `ImportBackdrop.tsx` — Decorative background visual.

### Helpers & styles
- `api.ts` — API types, supported file `accept` list, and fetch functions.
- `importFormatters.ts` — File size/extension formatting, status badge tones, and supported format chips.
- `importing.css` — All styles for the import wizard, stepper, summary cards, and loading spinner.

### Tests
- `UniversalImportWizard.test.tsx` — End-to-end wizard tests (upload, paging, review, confirm, rollback, summaries, Step 3 `Results` tab).
- `ImportDocumentSummary.test.tsx` — Document summary race-condition, retry, multi-file, and fallback tests.
- `ImportBackdrop.test.tsx` — Backdrop render test.

> **Backend companion map**: See `backend/src/connect/modules/importing/README.md`.
