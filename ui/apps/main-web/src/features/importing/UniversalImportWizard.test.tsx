import { ThemeProvider, ToastProvider } from "@connect/ui-web";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { StrictMode, type ReactNode } from "react";
import { Link, MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

function withProviders(node: ReactNode) {
  return (
    <ThemeProvider>
      <ToastProvider>{node}</ToastProvider>
    </ThemeProvider>
  );
}

const mocks = vi.hoisted(() => ({
  getImportJob: vi.fn(),
  listImportJobs: vi.fn(),
  summarizeImportFile: vi.fn(),
  getTargetFields: vi.fn(),
  createImportJob: vi.fn(),
  cancelImportJob: vi.fn(),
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

const tenant = vi.hoisted(() => ({ id: "t1" }));
const fetchGroups = vi.hoisted(() => vi.fn());
vi.mock("../sam/api", () => ({ fetchGroups }));
vi.mock("../../app/WorkspaceContext", () => ({
  useWorkspace: () => ({ tenant: { ...tenant }, canManage: true }),
}));

import { ImportHistoryPanel } from "./ImportHistoryPanel";
import { ImportsWorkbenchPage } from "./ImportsWorkbenchPage";
import { UniversalImportWizard } from "./UniversalImportWizard";

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  tenant.id = "t1";
});

describe("Staged record navigation", () => {
  const review = {
    id: "review",
    origin: "wizard",
    status: "ready_for_review",
    summary_counts: { total: 102, new: 101, stopped: 1 },
    mapping_config: {},
  };
  const row = (index: number) => ({
    id: `r${index}`,
    row_index: index,
    normalized_payload: { email: `item${index}@example.test` },
    classification: "new",
    apply_status: "pending",
    validation_errors: [],
    extraction_uncertainties: [],
    user_resolution: { action: "" },
  });
  const open = () => render(withProviders(<UniversalImportWizard initialJobId="review" />));

  beforeEach(() => {
    mocks.getTargetFields.mockResolvedValue({ standard_fields: [], custom_fields: [] });
    mocks.listMappingProfiles.mockResolvedValue({ profiles: [] });
    mocks.getImportJob.mockResolvedValue(review);
    mocks.listImportRows.mockImplementation(async (_tenant, _job, { offset, classification }) => ({
      rows: [row((offset ?? 0) + 1)],
      total: classification === "new" ? 101 : 102,
    }));
  });

  it("reaches row 101, resets paging on filter and returns after the last match is resolved", async () => {
    open();
    const next = await screen.findByRole("button", { name: "Next page" });
    fireEvent.click(next);
    expect(await screen.findByText("item101@example.test")).toBeTruthy();
    expect(next.hasAttribute("disabled")).toBe(true);
    fireEvent.click(screen.getByRole("tab", { name: "New (101)" }));
    expect(await screen.findByText("item1@example.test")).toBeTruthy();
    expect(screen.getByRole("tab", { name: "All rows (102)" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    const resolution = await screen.findByRole("combobox", { name: "Resolution for row 101" });
    expect(mocks.listImportRows).toHaveBeenLastCalledWith(
      "t1", "review", expect.objectContaining({ classification: "new", offset: 100, limit: 100 }),
    );
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(resolution.hasAttribute("disabled")).toBe(true);
    expect(screen.getByRole("button", { name: "Previous page" }).hasAttribute("disabled")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(resolution.hasAttribute("disabled")).toBe(false);
    mocks.getImportJob.mockResolvedValue({ ...review, summary_counts: { total: 102, new: 100 } });
    mocks.listImportRows.mockResolvedValueOnce({ rows: [], total: 100 })
      .mockResolvedValueOnce({ rows: [row(1)], total: 100 });
    fireEvent.change(resolution, { target: { value: "skip" } });
    expect(await screen.findByText("item1@example.test")).toBeTruthy();
    expect(mocks.updateImportRow).toHaveBeenCalledWith("t1", "review", "r101", { resolution_action: "skip" });
    expect(mocks.listImportRows.mock.calls.slice(-2).map((call) => call[2].offset)).toEqual([100, 0]);
    expect(screen.queryByRole("button", { name: "Next page" })).toBeNull();
    expect(screen.getByRole("tab", { name: "All rows (102)" }).hasAttribute("disabled")).toBe(false);
  });

  it("retains the current page after a request fails and allows retry", async () => {
    open();
    const next = await screen.findByRole("button", { name: "Next page" });
    mocks.listImportRows.mockRejectedValueOnce(new Error("Temporary failure"));
    fireEvent.click(next);
    expect(await screen.findByText(/Could not load staged rows/)).toBeTruthy();
    expect(screen.getByText("item1@example.test")).toBeTruthy();
    fireEvent.click(next);
    expect(await screen.findByText("item101@example.test")).toBeTruthy();
    expect(screen.queryByText(/Could not load staged rows/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Previous page" }));
    expect(await screen.findByText("item1@example.test")).toBeTruthy();
  });
});

describe("Document summaries", () => {
  const job = {
    id: "j1",
    status: "uploading",
    origin: "summary_only",
    conflict_policy: "enrich_missing",
    allow_blank_overwrite: false,
  };
  const files = [
    { id: "f1", original_filename: "sample.md" },
    { id: "f2", original_filename: "sample.md" },
  ];
  const summary = (id: string) => ({
    file_id: id,
    overview: `Summary for ${id}`,
    entities: {},
    sections: [],
    key_points: [],
    action_items: [],
    warnings: [],
    text_source: "text",
    characters_read: 3,
    source: "extractive",
  });
  const wizard = (initialJobId?: string) =>
    withProviders(<UniversalImportWizard initialJobId={initialJobId} />);
  const choose = (...selected: File[]) =>
    fireEvent.change(screen.getByLabelText("Choose import files"), { target: { files: selected } });

  beforeEach(() => {
    mocks.getTargetFields.mockResolvedValue({ standard_fields: [], custom_fields: [] });
    mocks.listMappingProfiles.mockResolvedValue({ profiles: [] });
    mocks.createImportJob.mockResolvedValue(job);
    mocks.cancelImportJob.mockResolvedValue({ ...job, status: "cancelled" });
    mocks.attachImportFile.mockResolvedValueOnce(files[0]).mockResolvedValueOnce(files[1]);
    mocks.listImportFiles.mockResolvedValue({ files });
    mocks.listImportRows.mockResolvedValue({ rows: [], total: 0 });
    mocks.summarizeImportFile.mockImplementation(async (_t, _j, id: string) => summary(id));
  });

  it("accepts the backend's document and image formats and shows the business-contact note", () => {
    render(wizard());
    const input = screen.getByLabelText("Choose import files");
    expect(input.getAttribute("accept")?.split(",").sort()).toEqual(
      ".csv,.tsv,.tab,.txt,.xlsx,.xlsm,.xls,.ods,.json,.jsonl,.ndjson,.xml,.vcf,.docx,.pdf,.html,.htm,.rtf,.md,.png,.jpg,.jpeg,.webp,.tiff,.tif,.bmp,.gif,.zip".split(",").sort(),
    );
    expect(screen.getByText(/business contacts only/i)).toBeTruthy();
    expect(screen.getByText(/do not upload patient information/i)).toBeTruthy();
  });

  it("summarizes both same-name, same-size files without staging leads or keeping the selection", async () => {
    render(wizard());
    const a = new File(["one"], "sample.md", { lastModified: 1 });
    const b = new File(["two"], "sample.md", { lastModified: 1 });
    choose(a);
    choose(b);
    expect(screen.getAllByRole("button", { name: /^sample\.md$/ })).toHaveLength(2);
    fireEvent.change(screen.getByLabelText(/Source \/ list name/), { target: { value: "List" } });
    fireEvent.change(screen.getByLabelText("Or new group name"), { target: { value: "Group" } });
    fireEvent.click(screen.getByRole("button", { name: "Summarize only" }));
    expect(await screen.findByText("Summary for f1")).toBeTruthy();
    expect(await screen.findByText("Summary for f2")).toBeTruthy();
    expect(mocks.createImportJob).toHaveBeenCalledWith("t1", {
      origin: "summary_only",
      source_name: "Document summary",
      entity_type: "outreach.lead",
    });
    expect(mocks.attachImportFile.mock.calls[0]?.[2]).toBe(a);
    expect(mocks.attachImportFile.mock.calls[1]?.[2]).toBe(b);
    expect(mocks.summarizeImportFile.mock.calls).toEqual([["t1", "j1", "f1"], ["t1", "j1", "f2"]]);
    expect(mocks.analyzeImportJob).not.toHaveBeenCalled();
    expect(mocks.cancelImportJob).not.toHaveBeenCalled();
    expect(mocks.listImportRows).not.toHaveBeenCalled();
    expect(mocks.confirmImportJob).not.toHaveBeenCalled();
    expect(screen.queryByRole("button", { name: /Confirm & Import/ })).toBeNull();
    expect(screen.queryByRole("button", { name: "Upload & Analyze" })).toBeNull();
    expect(screen.queryByText(/Business contacts only/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Clear summaries" }));
    expect(screen.queryByRole("region", { name: "Document summary" })).toBeNull();
    expect(screen.getByRole("button", { name: "Upload & Analyze" }).hasAttribute("disabled")).toBe(true);
    expect(screen.queryByDisplayValue("Group")).toBeNull();
    expect(screen.queryByDisplayValue("List")).toBeNull();
    choose(new File(["new"], "next.rtf"));
    expect(screen.queryByRole("region", { name: "Document summary" })).toBeNull();
  });

  it.each([
    ["uploading", "summary_only"],
    ["uploading", "wizard"],
    ["completed", "wizard"],
    ["ready_for_review", "summary_only"],
  ])("requires an explicit summary for %s history (%s)", async (status, origin) => {
    mocks.getImportJob.mockResolvedValue({ ...job, status, origin });
    render(wizard("j1"));
    const button = await screen.findByRole("button", { name: "Summarize uploaded files" });
    expect(mocks.summarizeImportFile).not.toHaveBeenCalled();
    expect(mocks.listImportFiles).not.toHaveBeenCalled();
    if (origin === "summary_only") {
      expect(mocks.listImportRows).not.toHaveBeenCalled();
      expect(screen.queryByRole("button", { name: /Confirm & Import/ })).toBeNull();
    }
    fireEvent.click(button);
    expect(await screen.findByText("Summary for f2")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Clear summaries" }));
    expect(screen.queryByText("Summary for f2")).toBeNull();
    expect(mocks.analyzeImportJob).not.toHaveBeenCalled();
  });

  it("discards late summaries on selection change and clears the queue on tenant change", async () => {
    let finish!: (value: ReturnType<typeof summary>) => void;
    mocks.summarizeImportFile.mockReturnValueOnce(new Promise((resolve) => {
      finish = resolve;
    }));
    mocks.getImportJob.mockResolvedValue(job);
    const view = render(wizard("j1"));
    fireEvent.click(await screen.findByRole("button", { name: "Summarize uploaded files" }));
    await waitFor(() => expect(mocks.summarizeImportFile).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole("button", { name: "Clear summaries" }));
    choose(new File(["new"], "next.rtf"));
    await act(async () => finish(summary("f1")));
    expect(screen.queryByText("Summary for f1")).toBeNull();
    expect(mocks.summarizeImportFile).toHaveBeenCalledTimes(1);
    expect(screen.getAllByText("next.rtf").length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByLabelText("Preview of next.rtf")).toBeNull();
    tenant.id = "t2";
    view.rerender(wizard("j1"));
    expect(screen.queryByText("next.rtf")).toBeNull();
    await waitFor(() => expect(mocks.getImportJob).toHaveBeenCalledWith("t2", "j1"));
  });

  it("drops displayed summaries on job and organization changes without requesting new ones", async () => {
    mocks.getImportJob.mockImplementation(async (_t, id: string) => ({ ...job, id }));
    const view = render(wizard("j1"));
    for (const id of ["j1", "j2"]) {
      fireEvent.click(await screen.findByRole("button", { name: "Summarize uploaded files" }));
      expect(await screen.findByText("Summary for f2")).toBeTruthy();
      if (id === "j2") tenant.id = "t2";
      view.rerender(wizard("j2"));
      expect(screen.queryByText("Summary for f2")).toBeNull();
    }
    await screen.findByRole("button", { name: "Summarize uploaded files" });
    expect(mocks.summarizeImportFile).toHaveBeenCalledTimes(4);
  });

  it("does not continue uploading after an organization switch", async () => {
    let finish!: (value: typeof job) => void;
    mocks.createImportJob.mockReturnValueOnce(new Promise((resolve) => {
      finish = resolve;
    }));
    const view = render(wizard());
    choose(new File(["one"], "sample.md"));
    fireEvent.click(screen.getByRole("button", { name: "Summarize only" }));
    tenant.id = "t2";
    view.rerender(wizard());
    await act(async () => finish(job));
    expect(mocks.attachImportFile).not.toHaveBeenCalled();
    expect(mocks.summarizeImportFile).not.toHaveBeenCalled();
    expect(mocks.cancelImportJob).toHaveBeenCalledWith("t1", "j1");
  });

  it("cancels a partial summary upload when the wizard closes during attachment", async () => {
    let finish!: () => void;
    mocks.attachImportFile.mockReset().mockImplementationOnce(() => new Promise<void>((resolve) => {
      finish = resolve;
    }));
    const view = render(wizard());
    choose(new File(["one"], "a.txt"), new File(["two"], "b.txt"));
    fireEvent.click(screen.getByRole("button", { name: "Summarize only" }));
    await waitFor(() => expect(mocks.attachImportFile).toHaveBeenCalledTimes(1));
    view.unmount();
    await act(async () => finish());
    expect(mocks.attachImportFile).toHaveBeenCalledTimes(1);
    expect(mocks.cancelImportJob.mock.calls).toEqual([["t1", "j1"]]);
    expect(mocks.summarizeImportFile).not.toHaveBeenCalled();
  });

  it("does not replace the current history with a late response from another organization", async () => {
    let finish!: (value: { jobs: unknown[] }) => void;
    mocks.listImportJobs
      .mockReturnValueOnce(new Promise((resolve) => {
        finish = resolve;
      }))
      .mockResolvedValueOnce({ jobs: [{ ...job, id: "current", source_name: "Current batch" }] });
    mocks.listImportFiles.mockResolvedValue({ files: [] });
    const history = () => withProviders(<ImportHistoryPanel onOpenJob={() => undefined} />);
    const view = render(history());
    tenant.id = "t2";
    view.rerender(history());
    expect(await screen.findByText("Current batch")).toBeTruthy();
    await act(async () => finish({ jobs: [{ ...job, id: "old", source_name: "Old batch" }] }));
    expect(screen.queryByText("Old batch")).toBeNull();
    expect(screen.getByText("Current batch")).toBeTruthy();
  });

  it("resets the active history job and group options when the workbench tenant changes", async () => {
    mocks.listImportJobs.mockResolvedValueOnce({ jobs: [job] }).mockResolvedValue({ jobs: [] });
    mocks.getImportJob.mockResolvedValue(job);
    fetchGroups.mockResolvedValueOnce([{ id: "g1", name: "Old group" }]).mockResolvedValue([]);
    const workbench = () => (
      <MemoryRouter>{withProviders(<ImportsWorkbenchPage />)}</MemoryRouter>
    );
    const view = render(workbench());
    expect(await screen.findByRole("option", { name: "Old group" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Analyzed files" })).toBeNull();
    tenant.id = "t2";
    view.rerender(workbench());
    expect(screen.queryByRole("option", { name: "Old group" })).toBeNull();
    await waitFor(() => expect(fetchGroups).toHaveBeenCalledWith("t2"));
    expect(mocks.getImportJob).not.toHaveBeenCalled();
  });

  it("reopens the wizard when re-navigating to /app/imports after closing it", async () => {
    fetchGroups.mockResolvedValue([]);
    mocks.getTargetFields.mockResolvedValue({
      entity_type: "outreach.lead",
      standard_fields: [],
      custom_fields: [],
    });
    mocks.listMappingProfiles.mockResolvedValue({ profiles: [] });
    render(
      <MemoryRouter initialEntries={["/app/imports"]}>
        <Link to="/app/imports">Document Imports</Link>
        {withProviders(<ImportsWorkbenchPage />)}
      </MemoryRouter>,
    );
    expect(await screen.findByText("Intelligent Document Upload")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByText("Intelligent Document Upload")).toBeNull();
    fireEvent.click(screen.getByRole("link", { name: "Document Imports" }));
    expect(await screen.findByText("Intelligent Document Upload")).toBeTruthy();
  });

  it("shows only an image preview when an image file is active under StrictMode", async () => {
    let seq = 0;
    const revoked = new Set<string>();
    const createUrl = vi.fn(() => `blob:http://localhost/mock-image-${++seq}`);
    const revokeUrl = vi.fn((url: string) => {
      revoked.add(url);
    });
    const origCreate = URL.createObjectURL;
    const origRevoke = URL.revokeObjectURL;
    URL.createObjectURL = createUrl;
    URL.revokeObjectURL = revokeUrl;
    try {
      render(<StrictMode>{wizard()}</StrictMode>);
      const csv = new File(["Email,Name\nada@alpine.example,Ada\n"], "leads.csv", {
        type: "text/csv",
      });
      const png = new File([new Uint8Array([137, 80, 78, 71])], "scan.png", {
        type: "image/png",
      });
      choose(csv);
      expect(screen.queryByLabelText("Preview of leads.csv")).toBeNull();
      expect(screen.queryByText(/ada@alpine\.example/)).toBeNull();
      choose(png);
      const preview = await screen.findByLabelText("Preview of scan.png");
      expect(preview).toBeTruthy();
      const src = screen.getByRole("img", { name: "Preview of scan.png" }).getAttribute("src") ?? "";
      expect(src).toMatch(/^blob:http:\/\/localhost\/mock-image-/);
      expect(revoked.has(src)).toBe(false);
      expect(preview.textContent).toBe("");
      fireEvent.click(screen.getByRole("button", { name: "leads.csv" }));
      expect(screen.queryByLabelText("Preview of scan.png")).toBeNull();
      expect(screen.queryByLabelText("Preview of leads.csv")).toBeNull();
      expect(revoked.has(src)).toBe(true);
      fireEvent.click(screen.getByRole("button", { name: "scan.png" }));
      expect(await screen.findByRole("img", { name: "Preview of scan.png" })).toBeTruthy();
    } finally {
      URL.createObjectURL = origCreate;
      URL.revokeObjectURL = origRevoke;
    }
  });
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
      summary_counts: { new: 1, potential_conflict: 1, stopped: 1, uncertain_ocr: 1 },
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
      summary_counts: { applied: 1, stopped: 1, skipped: 1 },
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

    render(withProviders(<UniversalImportWizard onClose={() => undefined} />));

    const fileInput = screen.getByLabelText("Choose import files") as HTMLInputElement;
    const csvFile = new File(["Email,EHR System\nalice@clinic.example,Epic\n"], "leads.csv", {
      type: "text/csv",
    });
    fireEvent.change(fileInput, { target: { files: [csvFile] } });
    fireEvent.click(screen.getByRole("button", { name: /Upload & Analyze/ }));

    expect(await screen.findByText(/OCR check \(72%, p.1\)/)).toBeTruthy();
    expect(screen.queryByText("Proposed New Custom Fields")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: /Fields & Mapping/ }));
    expect(await screen.findByText("Proposed New Custom Fields")).toBeTruthy();
    expect(screen.queryByText(/Staged Records Preview/)).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: /Review \(1\)/ }));
    expect(await screen.findByText(/OCR check \(72%, p.1\)/)).toBeTruthy();
    const decisions = screen.getByRole("tab", { name: "Needs decision (1)" });
    const uncertain = screen.getByRole("tab", { name: "Low-confidence OCR (1)" });
    const confirm = screen.getByRole("button", { name: /Confirm & Import/ });
    const selectTab = async (tab: HTMLElement) => {
      fireEvent.click(tab);
      await waitFor(() => expect(confirm.hasAttribute("disabled")).toBe(false));
    };
    await selectTab(decisions);
    await selectTab(uncertain);
    expect(mocks.listImportRows).toHaveBeenLastCalledWith(
      "t1",
      "job-1",
      expect.objectContaining({ classification: "", uncertain_only: true }),
    );
    await selectTab(uncertain);
    expect(mocks.listImportRows).toHaveBeenLastCalledWith(
      "t1",
      "job-1",
      expect.objectContaining({ classification: "potential_conflict", uncertain_only: false }),
    );
    expect(decisions.getAttribute("aria-selected")).toBe("true");
    // Step rail allows jumping back to Upload and returning to Review & Import.
    fireEvent.click(screen.getByRole("button", { name: /1\s*Upload/ }));
    expect(await screen.findByRole("button", { name: "Upload & Analyze" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /2\s*Review & Import/ }));
    expect(await screen.findByRole("button", { name: /Confirm & Import/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Confirm & Import/ }));

    expect(await screen.findByText(/Import Summary \(completed\)/)).toBeTruthy();
    expect(screen.getByText(/Other rows skipped: 1/)).toBeTruthy();
    // Completed jobs still allow stepping back to Review & Import, Upload, and back to Summary.
    fireEvent.click(screen.getByRole("button", { name: /2\s*Review & Import/ }));
    expect(await screen.findByText(/Staged Records Preview/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Confirm & Import/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /1\s*Upload/ }));
    expect(await screen.findByRole("button", { name: "Upload & Analyze" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /3\s*Summary/ }));
    expect(await screen.findByText(/Import Summary \(completed\)/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Rollback Import (Preview)" }));
    await waitFor(() => expect(mocks.rollbackImportJob).toHaveBeenCalledWith("t1", "job-1", { dry_run: true }));
    expect(await screen.findByText(/Rollback Dry-Run Preview:/)).toBeTruthy();
  });

  it("loads Uploaded Files and Change Audit diff in Summary", async () => {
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

    render(withProviders(<UniversalImportWizard onClose={() => undefined} />));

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
    expect(mocks.summarizeImportFile).not.toHaveBeenCalled();
    expect(mocks.listImportFiles).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("tab", { name: /Change Audit/ }));
    expect(await screen.findByText("rec-99")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Diff/ }));
    expect(await screen.findByText("bob@clinic.example")).toBeTruthy();

    fireEvent.click(screen.getByRole("tab", { name: "Results" }));
    mocks.summarizeImportFile.mockResolvedValueOnce({
      file_id: "file-2",
      document_type: "contact list",
      title: "Roster summary",
      overview: "One contact row.",
      entities: {},
      sections: [],
      key_points: [],
      action_items: [],
      warnings: [],
      text_source: "spreadsheet",
      characters_read: 25,
      source: "extractive",
      model: "",
      truncated: false,
    });
    fireEvent.click(screen.getByRole("button", { name: "Summarize uploaded files" }));
    expect(await screen.findByText("One contact row.")).toBeTruthy();
    expect(mocks.summarizeImportFile).toHaveBeenCalledWith("t1", "job-2", "file-2");
  });

  it("guides users to Summarize only when clicking 3 Summary with selected but un-uploaded files", () => {
    mocks.getTargetFields.mockResolvedValue({ standard_fields: [], custom_fields: [] });
    mocks.listMappingProfiles.mockResolvedValue({ profiles: [] });

    render(withProviders(<UniversalImportWizard />));
    fireEvent.click(screen.getByRole("button", { name: /3\s*Summary/ }));
    expect(screen.getByText("Upload a file before opening Summary.")).toBeTruthy();

    const fileInput = screen.getByLabelText("Choose import files") as HTMLInputElement;
    fireEvent.change(fileInput, {
      target: { files: [new File(["hello"], "note.txt", { type: "text/plain" })] },
    });
    fireEvent.click(screen.getByRole("button", { name: /3\s*Summary/ }));
    expect(screen.getByText(/Click "Summarize only" to summarize your selected files/)).toBeTruthy();
  });
});
