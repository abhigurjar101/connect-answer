import { ToastProvider } from "@connect/ui-web";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getTargetFields: vi.fn(),
  createImportJob: vi.fn(),
  attachImportFile: vi.fn(),
  analyzeImportJob: vi.fn(),
  listImportRows: vi.fn(),
  updateImportMapping: vi.fn(),
  updateImportRow: vi.fn(),
  confirmImportJob: vi.fn(),
  rollbackImportJob: vi.fn(),
  listImportFiles: vi.fn(),
  listImportChanges: vi.fn(),
  listMappingProfiles: vi.fn(),
}));

vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...mocks };
});

vi.mock("../../app/WorkspaceContext", () => ({
  useWorkspace: () => ({ tenant: { id: "t1" }, canManage: true }),
}));

import { UniversalImportWizard } from "./UniversalImportWizard";

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("UniversalImportWizard", () => {
  it("walks cleanly through Upload -> Review & Import -> Summary and dry-run rollback", async () => {
    mocks.listMappingProfiles.mockResolvedValue({ profiles: [] });
    mocks.getTargetFields.mockResolvedValue({
      entity_type: "outreach.lead",
      standard_fields: [
        { key: "email", label: "Email", data_type: "email", required: false, is_custom: false, is_protected: false, aliases: [] },
        { key: "first_name", label: "First Name", data_type: "text", required: false, is_custom: false, is_protected: false, aliases: [] },
      ],
      custom_fields: [],
    });
    mocks.createImportJob.mockResolvedValue({
      id: "job-1",
      entity_type: "outreach.lead",
      target_scope_id: "",
      origin: "wizard",
      source_name: "Trade Show",
      status: "uploading",
      conflict_policy: "enrich_missing",
      allow_blank_overwrite: false,
      options: {},
      mapping_config: {},
      summary_counts: {},
      mapping_profile_id: null,
      cancel_requested: false,
      error_message: "",
      concurrency_token: "tok-1",
      created_by: "u1",
      created_at: "2026-12-16T12:00:00Z",
      started_at: null,
      completed_at: null,
      retention_expires_at: null,
    });
    mocks.attachImportFile.mockResolvedValue({ id: "file-1" });
    mocks.analyzeImportJob.mockResolvedValue({
      id: "job-1",
      entity_type: "outreach.lead",
      target_scope_id: "",
      origin: "wizard",
      source_name: "Trade Show",
      status: "ready_for_review",
      conflict_policy: "enrich_missing",
      allow_blank_overwrite: false,
      options: {},
      mapping_config: {
        columns: [
          { column_index: 0, source_header: "Email", target_field: "email", confidence: 1, method: "exact" },
          { column_index: 1, source_header: "EHR System", target_field: "custom.ehr_system", confidence: 0.8, method: "custom" },
        ],
        proposed_custom_fields: [
          { field_key: "ehr_system", display_label: "EHR System", data_type: "text", source_header: "EHR System", sample_values: ["Epic"], approved: true },
        ],
      },
      summary_counts: { new: 1, stopped: 1, uncertain: 1 },
      mapping_profile_id: null,
      cancel_requested: false,
      error_message: "",
      concurrency_token: "tok-2",
      created_by: "u1",
      created_at: "2026-12-16T12:00:00Z",
      started_at: null,
      completed_at: null,
      retention_expires_at: null,
    });
    mocks.listImportRows.mockResolvedValue({
      rows: [
        {
          id: "row-1",
          file_id: "file-1",
          sheet_name: "Sheet1",
          row_index: 1,
          raw_payload: { Email: "alice@clinic.example" },
          normalized_payload: { email: "alice@clinic.example", "custom.ehr_system": "Epic" },
          identity_keys: { email: "alice@clinic.example" },
          classification: "new",
          matched_record_id: "",
          match_method: "",
          match_confidence: null,
          validation_errors: [],
          extraction_uncertainties: [{ field: "email", confidence: 0.72, quote: "alice@clinic.example", page: 1, reason: "low OCR confidence" }],
          user_resolution: { action: "", target_record_id: "", field_overrides: {} },
          apply_status: "pending",
          apply_error: "",
        },
      ],
      total: 1,
    });
    mocks.updateImportMapping.mockResolvedValue(await mocks.analyzeImportJob());
    mocks.confirmImportJob.mockResolvedValue({
      id: "job-1",
      entity_type: "outreach.lead",
      target_scope_id: "",
      origin: "wizard",
      source_name: "Trade Show",
      status: "completed",
      conflict_policy: "enrich_missing",
      allow_blank_overwrite: false,
      options: {},
      mapping_config: {},
      summary_counts: { applied: 1, stopped: 1 },
      mapping_profile_id: null,
      cancel_requested: false,
      error_message: "",
      concurrency_token: "tok-3",
      created_by: "u1",
      created_at: "2026-12-16T12:00:00Z",
      started_at: null,
      completed_at: "2026-12-16T12:01:00Z",
      retention_expires_at: null,
    });
    mocks.rollbackImportJob.mockResolvedValue({
      job_id: "job-1",
      dry_run: true,
      reverted: 1,
      skipped_conflict: 0,
      partial_conflict: 0,
      outcomes: [],
    });

    render(
      <ToastProvider>
        <UniversalImportWizard onClose={() => undefined} />
      </ToastProvider>,
    );

    const fileInput = screen.getByLabelText("Choose import files") as HTMLInputElement;
    const csvFile = new File(["Email,EHR System\nalice@clinic.example,Epic\n"], "leads.csv", {
      type: "text/csv",
    });
    fireEvent.change(fileInput, { target: { files: [csvFile] } });
    fireEvent.click(screen.getByRole("button", { name: /Upload & Analyze/ }));

    expect(await screen.findByText("Proposed New Custom Fields")).toBeTruthy();
    expect(await screen.findByText(/OCR check \(72%, p.1\)/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /Confirm & Import/ }));

    expect(await screen.findByText(/Import Summary \(completed\)/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Rollback Import (Preview)" }));
    await waitFor(() => expect(mocks.rollbackImportJob).toHaveBeenCalledWith("t1", "job-1", { dry_run: true }));
    expect(await screen.findByText(/Rollback Dry-Run Preview:/)).toBeTruthy();
  });

  it("loads Saved Templates, Uploaded Files, and Change Audit diff in Summary", async () => {
    mocks.getTargetFields.mockResolvedValue({
      entity_type: "outreach.lead",
      standard_fields: [],
      custom_fields: [],
    });
    mocks.listMappingProfiles.mockResolvedValue({
      profiles: [
        {
          id: "prof-1",
          entity_type: "outreach.lead",
          name: "Clinic Roster",
          header_signature: "sig-abcdef123456",
          headers: ["Email", "First Name"],
          mapping: {},
          usage_count: 3,
          last_used_at: "2026-12-16T12:00:00Z",
        },
      ],
    });
    mocks.createImportJob.mockResolvedValue({
      id: "job-2",
      entity_type: "outreach.lead",
      target_scope_id: "",
      origin: "wizard",
      source_name: "Roster",
      status: "uploading",
      conflict_policy: "enrich_missing",
      allow_blank_overwrite: false,
      options: {},
      mapping_config: {},
      summary_counts: {},
      mapping_profile_id: null,
      cancel_requested: false,
      error_message: "",
      concurrency_token: "tok-1",
      created_by: "u1",
      created_at: "2026-12-16T12:00:00Z",
      started_at: null,
      completed_at: null,
      retention_expires_at: null,
    });
    mocks.attachImportFile.mockResolvedValue({ id: "file-2" });
    mocks.analyzeImportJob.mockResolvedValue({
      id: "job-2",
      entity_type: "outreach.lead",
      target_scope_id: "",
      origin: "wizard",
      source_name: "Roster",
      status: "ready_for_review",
      conflict_policy: "enrich_missing",
      allow_blank_overwrite: false,
      options: {},
      mapping_config: { columns: [], proposed_custom_fields: [] },
      summary_counts: { new: 1 },
      mapping_profile_id: null,
      cancel_requested: false,
      error_message: "",
      concurrency_token: "tok-2",
      created_by: "u1",
      created_at: "2026-12-16T12:00:00Z",
      started_at: null,
      completed_at: null,
      retention_expires_at: null,
    });
    mocks.listImportRows.mockResolvedValue({ rows: [], total: 0 });
    mocks.confirmImportJob.mockResolvedValue({
      id: "job-2",
      entity_type: "outreach.lead",
      target_scope_id: "",
      origin: "wizard",
      source_name: "Roster",
      status: "completed",
      conflict_policy: "enrich_missing",
      allow_blank_overwrite: false,
      options: {},
      mapping_config: {},
      summary_counts: { applied: 1 },
      mapping_profile_id: null,
      cancel_requested: false,
      error_message: "",
      concurrency_token: "tok-3",
      created_by: "u1",
      created_at: "2026-12-16T12:00:00Z",
      started_at: null,
      completed_at: "2026-12-16T12:01:00Z",
      retention_expires_at: null,
    });
    mocks.listImportFiles.mockResolvedValue({
      files: [
        {
          id: "file-2",
          original_filename: "roster.csv",
          mime_type: "text/csv",
          detected_encoding: "utf-8",
          size_bytes: 2048,
          file_sha256: "abc123def4567890",
          av_scan_status: "clean",
          sheet_metadata: [],
        },
      ],
    });
    mocks.listImportChanges.mockResolvedValue({
      changes: [
        {
          id: "chg-1",
          record_id: "rec-99",
          operation: "create",
          changed_fields: ["email"],
          rollback_status: "applied",
          rollback_note: "",
          before_snapshot: {},
          after_snapshot: { email: "bob@clinic.example" },
        },
      ],
    });

    render(
      <ToastProvider>
        <UniversalImportWizard onClose={() => undefined} />
      </ToastProvider>,
    );

    fireEvent.click(await screen.findByRole("button", { name: /Templates \(1\)/ }));
    expect(await screen.findByText("Clinic Roster")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    const fileInput = screen.getByLabelText("Choose import files") as HTMLInputElement;
    fireEvent.change(fileInput, {
      target: { files: [new File(["Email\nbob@clinic.example\n"], "roster.csv", { type: "text/csv" })] },
    });
    fireEvent.click(screen.getByRole("button", { name: /Upload & Analyze/ }));

    expect(await screen.findByText(/Staged Records Preview/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Confirm & Import/ }));
    expect(await screen.findByText(/Import Summary \(completed\)/)).toBeTruthy();

    fireEvent.click(screen.getByRole("tab", { name: /Uploaded Files/ }));
    expect(await screen.findByText("roster.csv")).toBeTruthy();
    expect(screen.getByText("clean")).toBeTruthy();

    fireEvent.click(screen.getByRole("tab", { name: /Change Audit/ }));
    expect(await screen.findByText("rec-99")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Diff/ }));
    expect(await screen.findByText("bob@clinic.example")).toBeTruthy();
  });
});
