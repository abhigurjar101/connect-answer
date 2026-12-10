import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchInbox: vi.fn(),
  fetchFaxes: vi.fn(),
  fetchWorkers: vi.fn(),
  triageFax: vi.fn(),
  rejectFax: vi.fn(),
  restoreFax: vi.fn(),
  fetchLists: vi.fn(),
  fetchFaxVersions: vi.fn(),
  fetchFaxPages: vi.fn(),
  fetchFaxPage: vi.fn(),
  fetchDocumentKinds: vi.fn(),
  fetchCasePages: vi.fn(),
  fetchSuggestions: vi.fn(),
  approveSuggestion: vi.fn(),
}));
const rota = vi.hoisted(() => ({
  fetchRotation: vi.fn(),
  fetchRotationLog: vi.fn(),
  saveShift: vi.fn(),
  startRotation: vi.fn(),
  stopRotation: vi.fn(),
}));
const files = vi.hoisted(() => ({ apiCall: vi.fn(), saveFile: vi.fn() }));
vi.mock("../../../../features/workqueue/Rotation", async (original) => ({ ...(await original<typeof import("../../../../features/workqueue/Rotation")>()), ...rota }));
vi.mock("../../../../lib/api", async (original) => ({ ...(await original<typeof import("../../../../lib/api")>()), apiCall: files.apiCall }));
vi.mock("../../../../features/documents/api", async (original) => ({ ...(await original<typeof import("../../../../features/documents/api")>()), saveFile: files.saveFile }));

vi.mock("../../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../../features/intake/api", async (original) => ({ ...(await original<typeof import("../../../../features/intake/api")>()), ...api }));
vi.mock("../../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/api")>()),
  fetchPeople: vi.fn().mockResolvedValue({ members: [{ user_id: "u1", email: "avery@example.test", full_name: "Avery Example", role: "owner", role_label: "Owner", is_you: true }], invitations: [] }),
  fetchBranches: vi.fn().mockResolvedValue([]),
  fetchPersonAccess: vi.fn().mockRejectedValue(new Error("not allowed")),
}));

import type { Fax } from "../../../../features/intake/api";
import { showClassic } from "../shared/testing";
import { FaxProcessPage } from "./FaxProcessPage";
import { IncomingFaxPage } from "./IncomingFaxPage";
import { OcrSearchPage } from "./OcrSearchPage";

const fax: Fax = {
  id: "a1b2c3d4-0000-0000-0000-000000000001",
  source: "email",
  sender: "Example Clinic",
  received_at: "2026-12-01T15:00:00Z",
  state: "received",
  page_count: 2,
  problem: "",
  priority: "FPT001",
  tag: "",
  comment: "",
  assigned_to: null,
  reject_reason: "",
  cases: [
    {
      id: "c1",
      number: "IN-1001",
      kind: "order",
      part: 1,
      patient: "P.E.",
      stage: "review",
      stage_label: "Review",
      sub: "",
      sub_name: "",
      state: "needs_person",
      status: "open",
      reason: null,
      reason_label: "",
      detail: "",
      waiting_for: "",
      shadow: false,
      assigned_to: null,
      created_at: "2026-12-01T15:00:00Z",
      updated_at: "2026-12-01T15:00:00Z",
      confidence: "high" as Fax["cases"][number]["confidence"],
      confidence_reason: "",
    },
  ],
  status: "new",
  kind_label: "New order",
  queue_name: "",
  version: 1,
};

function ready() {
  api.fetchInbox.mockResolvedValue({ faxes: [fax], kinds: {}, statuses: { new: 1, exception: 2 }, queues: [], matched: 1 });
  api.fetchFaxes.mockResolvedValue([fax]);
  api.fetchWorkers.mockResolvedValue({ workers: [{ user_id: "u1", name: "Avery Example", you: true }], can_assign_others: true });
  api.fetchLists.mockResolvedValue({
    groups: [],
    lists: [
      { key: "fax_priority", options: [{ code: "FPT001", label: "High", active: true }, { code: "FPT003", label: "Low", active: true }] },
      { key: "fax_tag", options: [] },
    ],
  });
  api.triageFax.mockResolvedValue(fax);
  api.fetchFaxVersions.mockResolvedValue({ fax, versions: [{ number: 1, action: "received", label: "Received", detail: "", page_count: 2, made_at: fax.received_at, made_by: null, other_fax_id: null, current: true }], can_undo: false, undo_needs_admin: false });
  api.fetchFaxPages.mockResolvedValue([
    { number: 1, image: "AAAA" },
    { number: 2, image: "AAAA" },
  ]);
  api.fetchFaxPage.mockResolvedValue({ number: 1, image: "AAAA" });
  api.fetchDocumentKinds.mockResolvedValue({ rx: "Prescription" });
  api.fetchCasePages.mockResolvedValue([{ number: 1, lines: [{ text: "Patient: Pat Exampleson", box: [] }, { text: "CPAP machine", box: [] }], fax_id: fax.id }]);
  rota.fetchRotation.mockResolvedValue(rotation(false));
  rota.fetchRotationLog.mockResolvedValue([
    { id: "l1", action: "started", at: "2026-12-01T14:00:00Z", by: "u1", user_id: null, record_id: null, detail: "" },
    { id: "l2", action: "assigned", at: "2026-12-01T15:00:00Z", by: null, user_id: "u1", record_id: fax.id, detail: "" },
  ]);
}

function rotation(running: boolean) {
  return {
    rotation: { queue: "intake_fax", running, time_zone: "America/Chicago", last_user_id: null, started_at: running ? "2026-12-01T14:00:00Z" : null, started_by: null, stopped_at: null, stopped_by: null },
    shifts: [{ id: "s1", user_id: "u1", days: [1, 2, 3, 4, 5], starts: "08:00:00", ends: "17:00:00", active: true, updated_at: null, updated_by: null }],
    given: 0,
    taken_back: 0,
  };
}

afterEach(() => vi.clearAllMocks());

describe("Incoming Fax", () => {
  it("lists the new documents with their counts and saves a bulk action", async () => {
    ready();
    showClassic(<IncomingFaxPage />);
    expect(await screen.findByText("Example Clinic", undefined, { timeout: 10_000 })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "New (1)" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Exception (2)" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Document Assignment" })).toBeTruthy();

    fireEvent.click(screen.getByRole("checkbox", { name: /Select document/ }));
    fireEvent.click(screen.getByRole("button", { name: "Bulk Action" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    expect(await within(dialog).findByText("Please select at least one field")).toBeTruthy();
    fireEvent.change(within(dialog).getByLabelText("Priority"), { target: { value: "FPT003" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.triageFax).toHaveBeenCalledWith("t1", fax.id, { priority: "FPT003", tag: "", comment: "", assigned_to: null }));
  }, 30_000);

  it("shows the assignment tab with shifts and starts automatic assignment", async () => {
    ready();
    rota.startRotation.mockResolvedValue({ ...rotation(true), given: 3 });
    showClassic(<IncomingFaxPage />, { at: "/?tab=faxAssignment" });
    expect(await screen.findByText("Avery Example (you)", undefined, { timeout: 10_000 })).toBeTruthy();
    expect(await screen.findByText("Mon, Tue, Wed, Thu, Fri 08:00-17:00")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Stop Assignment" })).toHaveProperty("disabled", true);
    fireEvent.click(screen.getByRole("button", { name: "Start Assignment" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Start" }));
    await waitFor(() => expect(rota.startRotation).toHaveBeenCalledWith("t1", "intake_fax", "America/Chicago", true));
    expect(await screen.findByText(/3 document\(s\) assigned/)).toBeTruthy();
  }, 30_000);

  it("stops automatic assignment keeping or deallocating what was given", async () => {
    ready();
    rota.fetchRotation.mockResolvedValue(rotation(true));
    rota.stopRotation.mockResolvedValue({ ...rotation(false), taken_back: 2 });
    showClassic(<IncomingFaxPage />, { at: "/?tab=faxAssignment" });
    const stopButton = await screen.findByRole("button", { name: "Stop Assignment" }, { timeout: 10_000 });
    await waitFor(() => expect((stopButton as HTMLButtonElement).disabled).toBe(false), { timeout: 10_000 });
    fireEvent.click(stopButton);
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Deallocate all and stop" }));
    await waitFor(() => expect(rota.stopRotation).toHaveBeenCalledWith("t1", "intake_fax", true));
  }, 30_000);

  it("shows the assignment audit", async () => {
    ready();
    showClassic(<IncomingFaxPage />, { at: "/?tab=auditAssignment" });
    expect(await screen.findByText("A1B2C3D4", undefined, { timeout: 10_000 })).toBeTruthy();
    expect(screen.getAllByText("Started").length).toBeGreaterThan(1);
  }, 30_000);
});

describe("Process Document", () => {
  it("shows the pages, the summary and saves the details", async () => {
    ready();
    showClassic(<FaxProcessPage />, { at: `/fax/${fax.id}`, path: "/fax/:faxId" });
    expect(await screen.findByRole("button", { name: "Page 2" }, { timeout: 10_000 })).toBeTruthy();
    expect(screen.getByRole("link", { name: "IN-1001" })).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Assigned To"), { target: { value: "u1" } });
    fireEvent.click(within(screen.getByRole("region", { name: "Document Details" })).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.triageFax).toHaveBeenCalledWith("t1", fax.id, { priority: "FPT001", tag: "", comment: "", assigned_to: "u1" }));
  }, 30_000);

  it("teaches the reader from the Train Module", async () => {
    ready();
    const suggestions = {
      suggestions: [{ key: "k1", kind: "label", text: "Member ID is labelled 'Subscriber #'", field: "member_id", count: 4, case_ids: [] }],
      hints: [{ id: "h1", field: "dob", sender: "example clinic", label: "Birth date", approved_at: "2026-11-30T15:00:00Z" }],
      learn_after: 3,
    };
    api.fetchSuggestions.mockResolvedValue(suggestions);
    api.approveSuggestion.mockResolvedValue({ ...suggestions, suggestions: [] });
    showClassic(<FaxProcessPage />, { at: `/fax/${fax.id}`, path: "/fax/:faxId" });
    fireEvent.click(await screen.findByRole("button", { name: "Train Module" }, { timeout: 10_000 }));
    expect(await screen.findByText("example clinic (this document)")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Teach" }));
    await waitFor(() => expect(api.approveSuggestion).toHaveBeenCalledWith("t1", "k1"));
  }, 30_000);
});

describe("OCR Search", () => {
  it("lists read documents and searches the read text", async () => {
    ready();
    showClassic(<OcrSearchPage />);
    fireEvent.click(await screen.findByText("IN-1001", undefined, { timeout: 10_000 }));
    const box = await screen.findByRole("textbox", { name: "Search" });
    fireEvent.change(box, { target: { value: "cpap" } });
    fireEvent.submit(box.closest("form")!);
    fireEvent.click(await screen.findByRole("button", { name: /Page No: 1 \(1\)/ }));
    expect(await screen.findByText("CPAP")).toBeTruthy();
  }, 30_000);

  it("downloads a document's file from its file path", async () => {
    ready();
    const file = { file_name: "A1B2C3D4-v1.pdf", content_type: "application/pdf", version: 1, data: "JVBERi0=" };
    files.apiCall.mockResolvedValue(file);
    showClassic(<OcrSearchPage />);
    fireEvent.click(await screen.findByRole("button", { name: "A1B2C3D4-v1" }, { timeout: 10_000 }));
    await waitFor(() => expect(files.saveFile).toHaveBeenCalledWith(file));
    expect(files.apiCall).toHaveBeenCalledWith(`/tenants/t1/intake/faxes/${fax.id}/file`);
  }, 30_000);
});
