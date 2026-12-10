import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({
  fetchContacts: vi.fn(),
  fetchOrders: vi.fn(),
  fetchDocuments: vi.fn(),
  fetchDocument: vi.fn(),
  fetchVersions: vi.fn(),
  fetchDocumentLinks: vi.fn(),
  downloadDocument: vi.fn(),
  saveDocument: vi.fn(),
  setDocumentActive: vi.fn(),
  linkDocument: vi.fn(),
  uploadDocument: vi.fn(),
  fetchLists: vi.fn(),
  fetchInsurance: vi.fn(),
  fetchPolicies: vi.fn(),
  moveDocument: vi.fn(),
  emailDocument: vi.fn(),
}));
vi.mock("../../../../features/coverage/api", async (original) => ({ ...(await original<typeof import("../../../../features/coverage/api")>()), fetchPolicies: api.fetchPolicies }));
vi.mock("../../../../features/documents/manage", async (original) => ({
  ...(await original<typeof import("../../../../features/documents/manage")>()),
  moveDocument: api.moveDocument,
  emailDocument: api.emailDocument,
}));

vi.mock("../../../../app/session", () => ({
  useSession: () => ({
    session: {
      user: { id: "u1", email: "avery@example.test", full_name: "Avery Example" },
      tenants: [{ id: "t1", name: "Example Medical", role: "owner", lifecycle_status: "active" }],
    },
    signOut: vi.fn(),
  }),
}));
vi.mock("../../../../features/contacts/api", async (original) => ({ ...(await original<typeof import("../../../../features/contacts/api")>()), fetchContacts: api.fetchContacts }));
vi.mock("../../../../features/orders/api", async (original) => ({
  ...(await original<typeof import("../../../../features/orders/api")>()),
  fetchOrders: api.fetchOrders,
  fetchInsurance: api.fetchInsurance,
}));
vi.mock("../../../../features/documents/api", async (original) => ({
  ...(await original<typeof import("../../../../features/documents/api")>()),
  fetchDocuments: api.fetchDocuments,
  fetchDocument: api.fetchDocument,
  fetchVersions: api.fetchVersions,
  fetchDocumentLinks: api.fetchDocumentLinks,
  downloadDocument: api.downloadDocument,
  saveDocument: api.saveDocument,
  setDocumentActive: api.setDocumentActive,
  linkDocument: api.linkDocument,
  uploadDocument: api.uploadDocument,
}));
vi.mock("../../../../features/intake/api", async (original) => ({ ...(await original<typeof import("../../../../features/intake/api")>()), fetchLists: api.fetchLists }));
vi.mock("../../../../features/workspace/api", async (original) => ({
  ...(await original<typeof import("../../../../features/workspace/api")>()),
  fetchPeople: vi.fn().mockResolvedValue({ members: [], invitations: [] }),
  fetchBranches: vi.fn().mockResolvedValue([]),
  fetchPersonAccess: vi.fn().mockRejectedValue(new Error("not allowed")),
}));

import { showClassic } from "../shared/testing";
import { DocumentManagementPage } from "./DocumentManagementPage";
import { DocumentPage } from "./DocumentPage";

const contact = { id: "p1", first_name: "Pat", last_name: "Exampleson", dob: "1950-02-03", mobile: "5550100142", phone: "", email: "" };
const order = { id: "o1", number: "1001", order_type: "CPAP", status: "open", branch_id: null, contact_id: "p1" };
const document = {
  id: "d1",
  kind: "CN",
  title: "chart-notes.pdf",
  owner_type: "order",
  owner_id: "o1",
  content_type: "application/pdf",
  size_bytes: 2048,
  page_count: 1,
  sha256: "",
  version: 1,
  received_at: "2026-12-01T15:00:00Z",
  updated_at: "2026-12-01T15:00:00Z",
  created_by: null,
  active: true,
  source: "upload",
};

function ready() {
  api.fetchContacts.mockResolvedValue({ rows: [contact], total: 1 });
  api.fetchOrders.mockResolvedValue({ rows: [order], total: 1 });
  api.fetchDocuments.mockImplementation(async (_t: string, search: { owner_type: string }) => (search.owner_type === "order" ? { rows: [document], total: 1 } : { rows: [], total: 0 }));
  api.fetchDocument.mockResolvedValue(document);
  api.fetchVersions.mockResolvedValue([]);
  api.fetchDocumentLinks.mockResolvedValue([]);
  api.downloadDocument.mockResolvedValue({ file_name: "chart-notes.pdf", content_type: "application/pdf", data: "AAAA" });
  api.saveDocument.mockResolvedValue({ ...document, kind: "IC" });
  api.fetchInsurance.mockResolvedValue({ self_pay: false, policies: [{ rank: 1, rank_label: "Primary", payer_name: "Example Health" }], options: [], completions: [] });
  api.fetchPolicies.mockResolvedValue({ rows: [{ id: "pol1", payer_name: "Example Health", level: "P", in_force: true, active: true }], total: 1 });
  api.fetchLists.mockResolvedValue({
    groups: [],
    lists: [{ key: "document_type", options: [{ code: "CN", label: "Chart Notes", active: true }, { code: "IC", label: "Insurance Card", active: true }] }],
  });
}

afterEach(() => vi.clearAllMocks());

describe("Document Management", () => {
  it("searches a patient's documents and changes a document's type", async () => {
    ready();
    showClassic(<DocumentManagementPage />);
    fireEvent.change(screen.getByLabelText("Patient"), { target: { value: "Exam" } });
    await waitFor(() => expect(api.fetchContacts).toHaveBeenCalled());
    fireEvent.click(await screen.findByRole("option", { name: /Exampleson, Pat/ }, { timeout: 10_000 }));
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("chart-notes.pdf", undefined, { timeout: 10_000 })).toBeTruthy();
    expect(screen.getByText("1001")).toBeTruthy();
    expect(screen.getByRole("cell", { name: "Chart Notes" })).toBeTruthy();

    fireEvent.click(screen.getByRole("checkbox", { name: "Select chart-notes.pdf" }));
    fireEvent.click(screen.getByRole("button", { name: "Change Document Type" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/Document Type/), { target: { value: "IC" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save" }));
    await waitFor(() => expect(api.saveDocument).toHaveBeenCalledWith("t1", "d1", "IC", "chart-notes.pdf"));
  }, 30_000);

  it("shows each document's insurance, moves it and mails it", async () => {
    ready();
    api.moveDocument.mockResolvedValue({ ...document, owner_type: "contact", owner_id: "p1" });
    api.emailDocument.mockResolvedValue({ id: "h1", action: "emailed" });
    showClassic(<DocumentManagementPage />);
    fireEvent.change(screen.getByLabelText("Patient"), { target: { value: "Exam" } });
    fireEvent.click(await screen.findByRole("option", { name: /Exampleson, Pat/ }, { timeout: 10_000 }));
    await screen.findByRole("option", { name: "Example Health" });
    fireEvent.change(screen.getByLabelText("Insurance"), { target: { value: "Example Health" } });
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByRole("cell", { name: "Example Health" }, { timeout: 10_000 })).toBeTruthy();
    fireEvent.click(screen.getByRole("checkbox", { name: "Select chart-notes.pdf" }));

    fireEvent.click(screen.getByRole("button", { name: "Mail" }));
    let dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/To/), { target: { value: "not-an-address" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Send" }));
    expect(await within(dialog).findByText("Enter a valid email address.")).toBeTruthy();
    fireEvent.change(within(dialog).getByLabelText(/To/), { target: { value: "records@example.test" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Send" }));
    await waitFor(() => expect(api.emailDocument).toHaveBeenCalledWith("t1", "d1", "records@example.test", "chart-notes.pdf", ""));

    fireEvent.click(screen.getByRole("button", { name: "Copy/Move" }));
    dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText(/Patient/), { target: { value: "Exam" } });
    fireEvent.click(await within(dialog).findByRole("option", { name: /Exampleson, Pat/ }));
    fireEvent.change(within(dialog).getByLabelText(/Note/), { target: { value: "Filed on the wrong order" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Move" }));
    await waitFor(() => expect(api.moveDocument).toHaveBeenCalledWith("t1", "d1", "contact", "p1", "Filed on the wrong order"));
  }, 30_000);

  it("says why a search cannot run without a patient", async () => {
    ready();
    showClassic(<DocumentManagementPage />);
    fireEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("Select a patient to search documents.")).toBeTruthy();
    expect(api.fetchDocuments).not.toHaveBeenCalled();
  }, 30_000);
});

describe("Document", () => {
  it("shows a document's details", async () => {
    ready();
    showClassic(<DocumentPage />, { at: "/docs/d1", path: "/docs/:documentId" });
    expect(await screen.findByText("File Details", undefined, { timeout: 10_000 })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Order Document" }).getAttribute("href")).toBe("/classic/dashboard/user/orders/o1");
  }, 30_000);
});
