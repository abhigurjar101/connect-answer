import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  listImportFiles: vi.fn(),
  summarizeImportFile: vi.fn(),
}));

vi.mock("./api", async (original) => {
  const actual = await original<typeof import("./api")>();
  return { ...actual, ...mocks };
});

import { ImportDocumentSummary } from "./ImportDocumentSummary";

const file = (id: string, name: string) => ({
  id,
  original_filename: name,
  mime_type: "application/pdf",
  file_sha256: "a".repeat(64),
  size_bytes: 2048,
  av_scan_status: "clean",
  detected_encoding: "",
  sheet_metadata: [],
  created_at: "2026-12-17T00:00:00Z",
});

const summary = (overrides: Record<string, unknown> = {}) => ({
  file_id: "f1",
  filename: "referral.pdf",
  document_type: "referral",
  title: "Sleep study referral",
  overview: "Dr. Nair refers Jane Sample for CPAP therapy.",
  key_points: ["Diagnosis: obstructive sleep apnea"],
  sections: [{ heading: "Order", summary: "CPAP with a 60 day review." }],
  entities: { patients: ["Jane Q. Sample"], providers: [], dates: ["03/14/2026"] },
  action_items: ["Schedule 60 day compliance review"],
  warnings: [],
  source: "ai",
  text_source: "scanned_pdf:vision",
  model: "openai/gpt-oss-120b",
  characters_read: 1234,
  truncated: false,
  ...overrides,
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("ImportDocumentSummary", () => {
  it("never replaces a new job's summary with a pending response for the same file ID", async () => {
    let finish!: (value: ReturnType<typeof summary>) => void;
    mocks.listImportFiles.mockResolvedValue({ files: [file("f1", "example.pdf")] });
    mocks.summarizeImportFile
      .mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }))
      .mockResolvedValueOnce(summary({ overview: "Current", truncated: true, warnings: ["Page 3 unread"] }));
    const view = render(<ImportDocumentSummary tenantId="t1" jobId="j1" />);
    await waitFor(() => expect(mocks.summarizeImportFile).toHaveBeenCalledTimes(1));
    view.rerender(<ImportDocumentSummary tenantId="t2" jobId="j2" />);
    expect(await screen.findByText("Current")).toBeTruthy();
    await act(async () => finish(summary({ overview: "Old" })));
    expect(screen.queryByText("Old")).toBeNull();
    expect(screen.getByText("Page 3 unread")).toBeTruthy();
    expect(screen.getByText(/Incomplete preview: some content is missing/)).toBeTruthy();
  });

  it("shows what each uploaded document says, without needing an import table", async () => {
    mocks.listImportFiles.mockResolvedValue({ files: [file("f1", "referral.pdf")] });
    mocks.summarizeImportFile.mockResolvedValue(summary());

    render(<ImportDocumentSummary tenantId="t1" jobId="j1" />);

    expect(await screen.findByText(/Dr\. Nair refers Jane Sample/)).toBeTruthy();
    expect(mocks.summarizeImportFile).toHaveBeenCalledWith("t1", "j1", "f1");
    expect(screen.getByText("Diagnosis: obstructive sleep apnea")).toBeTruthy();
    expect(screen.getByText("Jane Q. Sample")).toBeTruthy();
    expect(screen.getByText("Schedule 60 day compliance review")).toBeTruthy();
    expect(screen.getByText(/Scan read by AI vision/)).toBeTruthy();
    expect(screen.queryByText("Providers")).toBeNull();
  });

  it("says so when only a plain extract is available", async () => {
    mocks.listImportFiles.mockResolvedValue({ files: [file("f1", "note.txt")] });
    mocks.summarizeImportFile.mockResolvedValue(
      summary({ source: "extractive", model: "", warnings: ["AI summary was not available."] }),
    );

    render(<ImportDocumentSummary tenantId="t1" jobId="j1" />);

    expect(await screen.findByText("Plain extract (AI unavailable)")).toBeTruthy();
    expect(screen.getByText("AI summary was not available.")).toBeTruthy();
  });

  it("shows the reason a file could not be read and lets the user try again", async () => {
    mocks.listImportFiles.mockResolvedValue({ files: [file("f1", "fax.png")] });
    mocks.summarizeImportFile
      .mockRejectedValueOnce(new Error("fax.png could not be read right now. Try again in a moment"))
      .mockResolvedValueOnce(summary({ filename: "fax.png" }));

    render(<ImportDocumentSummary tenantId="t1" jobId="j1" />);

    expect(await screen.findByRole("alert")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /try again/i }));

    await waitFor(() => expect(screen.getByText(/Dr\. Nair refers Jane Sample/)).toBeTruthy());
    expect(mocks.summarizeImportFile).toHaveBeenCalledTimes(2);
  });

  it("summarizes every file in the upload, one after another", async () => {
    mocks.listImportFiles.mockResolvedValue({
      files: [file("f1", "a.pdf"), file("f2", "b.docx")],
    });
    mocks.summarizeImportFile.mockImplementation(async (_t: string, _j: string, id: string) =>
      summary({ file_id: id, overview: `Overview for ${id}` }),
    );

    render(<ImportDocumentSummary tenantId="t1" jobId="j1" />);

    expect(await screen.findByText("Overview for f1")).toBeTruthy();
    expect(await screen.findByText("Overview for f2")).toBeTruthy();
    expect(mocks.summarizeImportFile.mock.calls.map((c) => c[2])).toEqual(["f1", "f2"]);
  });

  it("explains why an explicit request for a job without files has no summary", async () => {
    mocks.listImportFiles.mockResolvedValue({ files: [] });
    render(<ImportDocumentSummary tenantId="t1" jobId="j1" />);
    expect(await screen.findByText(/no uploaded files/i)).toBeTruthy();
    expect(mocks.summarizeImportFile).not.toHaveBeenCalled();
  });
});
